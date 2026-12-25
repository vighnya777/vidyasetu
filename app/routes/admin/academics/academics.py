from datetime import datetime
from flask import Blueprint, flash, g, redirect, render_template, request, send_file, url_for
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
    classes = SchoolClass.query.filter_by(school_id=sid).order_by(SchoolClass.numeric_order).all()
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
    sid = current_school_id()
    due_str = request.form.get("due_date", "").strip()
    due_dt = datetime.strptime(due_str, "%Y-%m-%d").date() if due_str else datetime.utcnow().date()
    hw = Homework(
        school_id=sid,
        class_id=request.form.get("class_id", type=int),
        subject_id=request.form.get("subject_id", type=int),
        title=request.form.get("title", "").strip(),
        description=request.form.get("description", "").strip(),
        due_date=due_dt,
        kind=request.form.get("kind", "Homework"),
        attachment_url=request.form.get("attachment_url", "").strip(),
    )
    db.session.add(hw)
    db.session.commit()
    log_audit("CREATE", "Homework", hw.id, f"Posted {hw.kind}: {hw.title}")
    flash(f"{hw.kind} '{hw.title}' published.", "success")
    return redirect(url_for("academics.index"))


@academics_bp.route("/timetable", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def timetable():
    sid = current_school_id()
    sections = Section.query.filter_by(school_id=sid).all()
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
        slots=slots,
    )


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
