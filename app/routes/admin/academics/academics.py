from datetime import datetime
from flask import current_app, Blueprint, flash, g, redirect, render_template, request, send_file, url_for
from app.core.runtime.extensions import db
from app.models import ClassSubject, Homework, Role, SchoolClass, Section, Subject, TimetableSlot, User
from app.services.system.audit_service import log_audit
from app.services.documents.pdf_service import generate_generic_table_pdf
from app.core.security.decorators import current_school_id, roles_required

academics_bp = Blueprint("academics", __name__, url_prefix="/admin/academics")


@academics_bp.route("/")
@roles_required("school_admin", "vice_principal", "teacher")
def index():
    sid = current_school_id()
    classes = SchoolClass.query.filter_by(school_id=sid, is_archived=False).order_by(SchoolClass.numeric_order).all()
    subjects = Subject.query.filter_by(school_id=sid).all()
    teacher_role = Role.query.filter_by(slug="teacher").first()
    teachers = User.query.filter_by(school_id=sid, role_id=teacher_role.id).all() if teacher_role else []
    homeworks = Homework.query.filter_by(school_id=sid).order_by(Homework.due_date.desc()).limit(25).all()
    return render_template(
        "admin/academics.html",
        classes=classes,
        subjects=subjects,
        teachers=teachers,
        homeworks=homeworks,
    )


@academics_bp.route("/class/add", methods=["POST"])
@roles_required("school_admin", "vice_principal")
def add_class():
    sid = current_school_id()
    name = request.form.get("name", "").strip()
    cap = request.form.get("seat_capacity", 80, type=int)
    sec_name = request.form.get("section_name", "A").strip()
    if name:
        c = SchoolClass(school_id=sid, name=name, numeric_order=SchoolClass.query.filter_by(school_id=sid).count() + 1, seat_capacity=cap)
        db.session.add(c)
        db.session.flush()
        db.session.add(Section(school_id=sid, class_id=c.id, name=sec_name, room_no=f"R-{c.numeric_order}01"))
        db.session.commit()
        log_audit("CREATE", "SchoolClass", c.id, f"Created {name}-{sec_name}")
        flash(f"Class {name} (Section {sec_name}) created.", "success")
    return redirect(url_for("academics.index"))


@academics_bp.route("/subject/add", methods=["POST"])
@roles_required("school_admin", "vice_principal")
def add_subject():
    sid = current_school_id()
    name = request.form.get("name", "").strip()
    if name:
        sub = Subject(school_id=sid, name=name, code=request.form.get("code", "").strip().upper())
        db.session.add(sub)
        db.session.commit()
        flash(f"Subject '{name}' added.", "success")
    return redirect(url_for("academics.index"))


@academics_bp.route("/homework/add", methods=["POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def add_homework():
    from flask_login import current_user
    from app.services.documents.upload_helper import save_verified_upload
    from app.services.messaging.notification_service import notify_class_students

    sid = current_school_id()
    due_str = request.form.get("due_date", "").strip()
    due_dt = datetime.strptime(due_str, "%Y-%m-%d").date() if due_str else datetime.utcnow().date()
    max_marks = request.form.get("max_marks", 100.0, type=float) or 100.0
    att_file = request.files.get("attachment_file")
    _, rel_path, err = save_verified_upload(att_file, current_app.config["UPLOAD_FOLDER"], "homework", prefix="hw")
    if err:
        flash(err, "danger")
        return redirect(request.referrer or url_for("academics.index"))

    hw = Homework(
        school_id=sid,
        class_id=request.form.get("class_id", type=int),
        subject_id=request.form.get("subject_id", type=int),
        teacher_id=current_user.id,
        title=request.form.get("title", "").strip(),
        description=request.form.get("description", "").strip(),
        due_date=due_dt,
        max_marks=max(1.0, max_marks),
        kind=request.form.get("kind", "Assignment"),
        attachment_url=request.form.get("attachment_url", "").strip(),
        attachment_path=rel_path,
    )
    db.session.add(hw)
    db.session.commit()
    notify_class_students(
        sid,
        hw.class_id,
        category="assignment_created",
        title=f"New {hw.kind}: {hw.title}",
        body=f"Due on {hw.due_date.strftime('%d %b %Y')} • Max Marks: {hw.max_marks:g}",
        link_url="/student/#assignments",
    )
    log_audit("CREATE", "Homework", hw.id, f"Posted {hw.kind}: {hw.title}")
    flash(f"{hw.kind} '{hw.title}' published and students notified.", "success")
    return redirect(request.referrer or url_for("academics.index"))


@academics_bp.route("/timetable", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def timetable():
    sid = current_school_id()
    from app.services.academic.class_service import get_active_sections; sections = get_active_sections(sid)
    subjects = Subject.query.filter_by(school_id=sid).all()
    teacher_role = Role.query.filter_by(slug="teacher").first()
    teachers = User.query.filter_by(school_id=sid, role_id=teacher_role.id).all() if teacher_role else []
    selected_section_id = request.values.get("section_id", type=int) or (sections[0].id if sections else None)

    if request.method == "POST":
        sec = Section.query.filter_by(id=selected_section_id, school_id=sid).first()
        day = request.form.get("day_of_week", "Monday")
        period = request.form.get("period_no", 1, type=int)
        teacher_id = request.form.get("teacher_id", type=int)
        # Clash detection for teacher
        clash = None
        if teacher_id:
            clash = TimetableSlot.query.filter_by(
                school_id=sid, day_of_week=day, period_no=period, teacher_id=teacher_id
            ).first()
        if clash and clash.section_id != sec.id:
            flash(
                f"Timetable clash detected! Selected teacher is already assigned to {clash.section.full_name} on {day} Period {period}.",
                "danger",
            )
        else:
            slot = TimetableSlot(
                school_id=sid,
                class_id=sec.class_id,
                section_id=sec.id,
                day_of_week=day,
                period_no=period,
                start_time=request.form.get("start_time", "08:30"),
                end_time=request.form.get("end_time", "09:15"),
                subject_id=request.form.get("subject_id", type=int),
                teacher_id=teacher_id,
                room_no=request.form.get("room_no", sec.room_no),
                online_meeting_link=request.form.get("online_meeting_link", "").strip(),
            )
            db.session.add(slot)
            db.session.commit()
            flash("Timetable period added without clashes.", "success")
        return redirect(url_for("academics.timetable", section_id=selected_section_id))

    view_mode = request.args.get("view", "class")
    selected_teacher_id = request.args.get("teacher_id", type=int) or (teachers[0].id if teachers else None)
    if view_mode == "teacher" and selected_teacher_id:
        slots = (
            TimetableSlot.query.filter_by(school_id=sid, teacher_id=selected_teacher_id)
            .order_by(TimetableSlot.day_of_week, TimetableSlot.period_no)
            .all()
        )
    else:
        slots = (
            TimetableSlot.query.filter_by(school_id=sid, section_id=selected_section_id)
            .order_by(TimetableSlot.day_of_week, TimetableSlot.period_no)
            .all()
            if selected_section_id
            else []
        )
    return render_template(
        "admin/timetable.html",
        sections=sections,
        subjects=subjects,
        teachers=teachers,
        selected_section_id=selected_section_id,
        selected_teacher_id=selected_teacher_id,
        view_mode=view_mode,
        slots=slots,
    )


@academics_bp.route("/timetable/<int:slot_id>/edit", methods=["POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def edit_timetable_slot(slot_id):
    sid = current_school_id()
    slot = TimetableSlot.query.filter_by(id=slot_id, school_id=sid).first_or_404()
    day = request.form.get("day_of_week", slot.day_of_week)
    period = request.form.get("period_no", slot.period_no, type=int)
    teacher_id = request.form.get("teacher_id", type=int)
    subject_id = request.form.get("subject_id", type=int) or slot.subject_id

    if teacher_id:
        clash = TimetableSlot.query.filter(
            TimetableSlot.school_id == sid,
            TimetableSlot.day_of_week == day,
            TimetableSlot.period_no == period,
            TimetableSlot.teacher_id == teacher_id,
            TimetableSlot.id != slot.id,
        ).first()
        if clash:
            flash(f"Timetable clash! Teacher is already booked on {day} Period {period} ({clash.section.full_name}).", "danger")
            return redirect(url_for("academics.timetable", section_id=slot.section_id))

    sec_clash = TimetableSlot.query.filter(
        TimetableSlot.school_id == sid,
        TimetableSlot.section_id == slot.section_id,
        TimetableSlot.day_of_week == day,
        TimetableSlot.period_no == period,
        TimetableSlot.id != slot.id,
    ).first()
    if sec_clash:
        flash(f"Section clash! Period {period} on {day} is already assigned for this class.", "danger")
        return redirect(url_for("academics.timetable", section_id=slot.section_id))

    slot.day_of_week = day
    slot.period_no = period
    slot.start_time = request.form.get("start_time", slot.start_time).strip()
    slot.end_time = request.form.get("end_time", slot.end_time).strip()
    slot.subject_id = subject_id
    slot.teacher_id = teacher_id
    slot.room_no = request.form.get("room_no", slot.room_no).strip()
    db.session.commit()
    flash("Timetable period updated.", "success")
    return redirect(url_for("academics.timetable", section_id=slot.section_id))


@academics_bp.route("/timetable/<int:slot_id>/delete", methods=["POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def delete_timetable_slot(slot_id):
    sid = current_school_id()
    slot = TimetableSlot.query.filter_by(id=slot_id, school_id=sid).first_or_404()
    sec_id = slot.section_id
    db.session.delete(slot)
    db.session.commit()
    flash("Timetable period deleted.", "info")
    return redirect(url_for("academics.timetable", section_id=sec_id))


@academics_bp.route("/timetable/pdf/<int:section_id>")
@roles_required("school_admin", "vice_principal", "teacher")
def timetable_pdf(section_id):
    sid = current_school_id()
    sec = Section.query.filter_by(id=section_id, school_id=sid).first_or_404()
    slots = TimetableSlot.query.filter_by(school_id=sid, section_id=sec.id).order_by(TimetableSlot.day_of_week, TimetableSlot.period_no).all()
    headers = ["Day", "Period", "Time", "Subject", "Teacher", "Room"]
    rows = [[s.day_of_week, s.period_no, f"{s.start_time}-{s.end_time}", s.subject.name, s.teacher.full_name if s.teacher else "-", s.room_no] for s in slots]
    buf = generate_generic_table_pdf(g.school, f"Class Timetable - {sec.full_name}", headers, rows)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=f"Timetable_{sec.full_name}.pdf")


# ===================== PART C: FULL CLASS MANAGEMENT =====================

@academics_bp.route("/classes")
@roles_required("school_admin", "vice_principal")
def classes_manager():
    from sqlalchemy.orm import joinedload
    from app.services.academic.class_service import get_active_sections, get_all_section_impacts
    sid = current_school_id()
    show_archived = request.args.get("show_archived") == "1"
    q = (request.args.get("q") or "").strip().lower()

    sec_query = (
        Section.query.options(joinedload(Section.school_class), joinedload(Section.class_teacher))
        .join(SchoolClass, Section.class_id == SchoolClass.id)
        .filter(Section.school_id == sid)
    )
    if not show_archived:
        sec_query = sec_query.filter(
            db.or_(Section.is_archived.is_(False), Section.is_archived.is_(None)),
            db.or_(SchoolClass.is_archived.is_(False), SchoolClass.is_archived.is_(None)),
        )
    sections = sec_query.order_by(SchoolClass.numeric_order, SchoolClass.name, Section.name).all()

    teacher_role = Role.query.filter_by(slug="teacher").first()
    teachers = User.query.filter_by(school_id=sid, role_id=teacher_role.id, is_active=True).order_by(User.full_name).all() if teacher_role else []
    active_sections = get_active_sections(sid)
    impacts_map = get_all_section_impacts(sid, [s.id for s in sections])
    empty_impact = {"students": 0, "active_students": 0, "timetable": 0, "assignments": 0, "results": 0, "attendance": 0, "subjects": 0, "total_linked": 0, "can_hard_delete": True}

    rows = []
    for sec in sections:
        teacher_name = sec.class_teacher.full_name if sec.class_teacher else ""
        if q and q not in (sec.full_name + " " + (sec.academic_year or "") + " " + teacher_name).lower():
            continue
        impact = impacts_map.get(sec.id, empty_impact)
        rows.append({
            "section": sec,
            "school_class": sec.school_class,
            "impact": impact,
            "is_archived": bool(sec.is_archived or (sec.school_class and sec.school_class.is_archived)),
        })

    return render_template(
        "admin/classes.html",
        rows=rows,
        teachers=teachers,
        active_sections=active_sections,
        show_archived=show_archived,
        search_q=request.args.get("q", ""),
    )


@academics_bp.route("/classes/add", methods=["POST"])
@roles_required("school_admin", "vice_principal")
def classes_add():
    from app.services.academic.class_service import add_class_sections
    sid = current_school_id()
    name = request.form.get("name", "").strip()
    sections_csv = request.form.get("sections", "A").strip() or "A"
    ay = request.form.get("academic_year", "2026-27").strip() or "2026-27"
    ct_id = request.form.get("class_teacher_id", type=int) or None
    cap = request.form.get("capacity", 60, type=int) or 60
    room_no = request.form.get("room_no", "").strip()

    created, msg = add_class_sections(sid, name, sections_csv, academic_year=ay, class_teacher_id=ct_id, capacity=cap, room_no=room_no)
    if not created:
        flash(msg or "Could not create class.", "danger")
    else:
        labels = ", ".join(s.full_name for s in created)
        log_audit("CREATE_CLASS", "Section", created[0].id, f"Created class sections: {labels} ({ay})")
        flash(f"Created class: {labels} ({ay}).{msg}", "success")
    return redirect(url_for("academics.classes_manager"))


@academics_bp.route("/classes/<int:section_id>/edit", methods=["POST"])
@roles_required("school_admin", "vice_principal")
def classes_edit(section_id):
    sid = current_school_id()
    sec = Section.query.filter_by(id=section_id, school_id=sid).first_or_404()
    new_cls_name = (request.form.get("name") or sec.school_class.name).strip()
    new_sec_name = (request.form.get("section_name") or sec.name).strip().upper()
    new_ay = (request.form.get("academic_year") or sec.academic_year or "2026-27").strip()
    new_cap = request.form.get("capacity", sec.capacity or 60, type=int) or 60
    new_ct = request.form.get("class_teacher_id", type=int) or None
    new_room = (request.form.get("room_no") or "").strip()

    # Duplicate check excluding self
    dup = (
        Section.query.join(SchoolClass, Section.class_id == SchoolClass.id)
        .filter(
            Section.school_id == sid,
            Section.id != sec.id,
            db.func.lower(SchoolClass.name) == new_cls_name.lower(),
            db.func.lower(Section.name) == new_sec_name.lower(),
            Section.academic_year == new_ay,
        )
        .first()
    )
    if dup:
        flash(f"Duplicate class {new_cls_name}-{new_sec_name} ({new_ay}) already exists.", "danger")
        return redirect(url_for("academics.classes_manager"))

    old_label = sec.full_name
    sec.school_class.name = new_cls_name
    sec.school_class.academic_year = new_ay
    sec.name = new_sec_name
    sec.academic_year = new_ay
    sec.capacity = max(1, new_cap)
    sec.class_teacher_id = new_ct
    sec.room_no = new_room
    db.session.commit()
    log_audit("EDIT_CLASS", "Section", sec.id, f"Edited class {old_label} -> {sec.full_name} ({new_ay})")
    flash(f"Updated class {sec.full_name}.", "success")
    return redirect(url_for("academics.classes_manager"))


@academics_bp.route("/classes/<int:section_id>/archive", methods=["POST"])
@roles_required("school_admin", "vice_principal")
def classes_archive(section_id):
    sid = current_school_id()
    sec = Section.query.filter_by(id=section_id, school_id=sid).first_or_404()
    sec.is_archived = True
    # If all sibling sections of parent SchoolClass are archived, archive parent SchoolClass too
    if sec.school_class and not Section.query.filter_by(school_id=sid, class_id=sec.class_id, is_archived=False).filter(Section.id != sec.id).first():
        sec.school_class.is_archived = True
    db.session.commit()
    log_audit("ARCHIVE_CLASS", "Section", sec.id, f"Archived class {sec.full_name} (data preserved)")
    flash(f"Class {sec.full_name} archived. Hidden across portals; all historical records preserved and restorable.", "success")
    return redirect(url_for("academics.classes_manager"))


@academics_bp.route("/classes/<int:section_id>/restore", methods=["POST"])
@roles_required("school_admin", "vice_principal")
def classes_restore(section_id):
    sid = current_school_id()
    sec = Section.query.filter_by(id=section_id, school_id=sid).first_or_404()
    sec.is_archived = False
    if sec.school_class:
        sec.school_class.is_archived = False
    db.session.commit()
    log_audit("RESTORE_CLASS", "Section", sec.id, f"Restored archived class {sec.full_name}")
    flash(f"Class {sec.full_name} restored and active again.", "success")
    return redirect(url_for("academics.classes_manager", show_archived=1))


@academics_bp.route("/classes/<int:section_id>/delete", methods=["POST"])
@roles_required("school_admin", "vice_principal")
def classes_delete(section_id):
    from app.services.academic.class_service import (
        get_section_impact,
        hard_delete_empty_section,
        move_students_between_sections,
    )
    sid = current_school_id()
    sec = Section.query.filter_by(id=section_id, school_id=sid).first_or_404()
    mode = request.form.get("delete_mode", "archive")  # archive | move_delete | hard_delete
    confirm_name = (request.form.get("confirm_name") or "").strip()

    if confirm_name.lower() != sec.full_name.lower():
        flash(f"Confirmation mismatch: type '{sec.full_name}' exactly to confirm.", "danger")
        return redirect(url_for("academics.classes_manager"))

    if mode == "archive":
        sec.is_archived = True
        if sec.school_class and not Section.query.filter_by(school_id=sid, class_id=sec.class_id, is_archived=False).filter(Section.id != sec.id).first():
            sec.school_class.is_archived = True
        db.session.commit()
        log_audit("ARCHIVE_CLASS", "Section", sec.id, f"Archived {sec.full_name} via safe delete modal")
        flash(f"Class {sec.full_name} archived safely (all data preserved).", "success")
        return redirect(url_for("academics.classes_manager"))

    if mode == "move_delete":
        target_id = request.form.get("target_section_id", type=int)
        if not target_id or target_id == sec.id:
            flash("Select a different active destination class to move students first.", "danger")
            return redirect(url_for("academics.classes_manager"))
        moved = move_students_between_sections(sid, sec.id, target_id)
        impact = get_section_impact(sid, sec.id)
        label = sec.full_name
        if impact["can_hard_delete"]:
            ok, msg = hard_delete_empty_section(sid, sec.id)
            log_audit("MOVE_AND_DELETE_CLASS", "Section", section_id, f"Moved {moved} students from {label} to section #{target_id} and deleted class")
            flash(f"Moved {moved} students and deleted {label}.", "success")
        else:
            sec.is_archived = True
            db.session.commit()
            log_audit("MOVE_AND_ARCHIVE_CLASS", "Section", sec.id, f"Moved {moved} students from {label} to section #{target_id} and archived class (historical records kept)")
            flash(f"Moved {moved} students to destination class and archived {label} (historical records preserved).", "success")
        return redirect(url_for("academics.classes_manager"))

    # mode == "hard_delete"
    ok, msg = hard_delete_empty_section(sid, sec.id)
    if ok:
        log_audit("HARD_DELETE_CLASS", "Section", section_id, msg)
        flash(msg, "success")
    else:
        flash(msg, "danger")
    return redirect(url_for("academics.classes_manager"))


@academics_bp.route("/classes/promote", methods=["POST"])
@roles_required("school_admin", "vice_principal")
def classes_promote():
    from app.services.academic.class_service import move_students_between_sections
    sid = current_school_id()
    src_id = request.form.get("source_section_id", type=int)
    dst_id = request.form.get("target_section_id", type=int)
    if not src_id or not dst_id or src_id == dst_id:
        flash("Select two different active classes to promote students.", "warning")
        return redirect(url_for("academics.classes_manager"))
    src = Section.query.filter_by(id=src_id, school_id=sid).first_or_404()
    dst = Section.query.filter_by(id=dst_id, school_id=sid, is_archived=False).first_or_404()
    moved = move_students_between_sections(sid, src.id, dst.id)
    log_audit("PROMOTE_CLASS", "Section", dst.id, f"Promoted {moved} students from {src.full_name} to {dst.full_name}")
    flash(f"Promoted {moved} students from {src.full_name} to {dst.full_name}. All historical attendance & results preserved.", "success")
    return redirect(url_for("academics.classes_manager"))
