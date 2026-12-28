"""Single-source Class & Section management service (Add, Edit, Archive, Restore, Safe Delete, Bulk, Promote)."""
from app.core.runtime.extensions import db
from app.models import (
    AttendanceStudent,
    ClassSubject,
    Homework,
    PeriodAttendance,
    ResultSession,
    SchoolClass,
    Section,
    Student,
    TimetableSlot,
)


def get_active_classes(school_id: int):
    return (
        SchoolClass.query.filter_by(school_id=school_id, is_archived=False)
        .order_by(SchoolClass.numeric_order, SchoolClass.name)
        .all()
    )


def get_active_sections(school_id: int):
    return (
        Section.query.join(SchoolClass, Section.class_id == SchoolClass.id)
        .filter(
            Section.school_id == school_id,
            Section.is_archived == False,  # noqa: E712
            SchoolClass.is_archived == False,  # noqa: E712
        )
        .order_by(SchoolClass.numeric_order, SchoolClass.name, Section.name)
        .all()
    )


def _safe_count(fn) -> int:
    try:
        return int(fn() or 0)
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass
        return 0


def _safe_group_counts(model, school_id: int, extra_filters=()):
    """Return {section_id: count} in a single GROUP BY query, degrading safely to {} on schema errors."""
    try:
        q = db.session.query(model.section_id, db.func.count(model.id)).filter(
            model.school_id == school_id,
            model.section_id.isnot(None),
            *extra_filters,
        ).group_by(model.section_id)
        return {int(sec_id): int(cnt) for sec_id, cnt in q.all() if sec_id is not None}
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass
        return {}


def get_all_section_impacts(school_id: int, section_ids=None) -> dict:
    """Batch-fetch linked counts for all sections in 8 grouped queries instead of 8*N N+1 queries."""
    stu_all = _safe_group_counts(Student, school_id)
    stu_act = _safe_group_counts(Student, school_id, (Student.status == "Active",))
    tt_map = _safe_group_counts(TimetableSlot, school_id)
    hw_map = _safe_group_counts(Homework, school_id)
    res_map = _safe_group_counts(ResultSession, school_id)
    att_map = _safe_group_counts(AttendanceStudent, school_id)
    patt_map = _safe_group_counts(PeriodAttendance, school_id)
    subj_map = _safe_group_counts(ClassSubject, school_id)

    keys = set(section_ids) if section_ids is not None else (
        set(stu_all) | set(tt_map) | set(hw_map) | set(res_map) | set(att_map) | set(patt_map) | set(subj_map)
    )
    out = {}
    for sid in keys:
        s_cnt = stu_all.get(sid, 0)
        tt_cnt = tt_map.get(sid, 0)
        hw_cnt = hw_map.get(sid, 0)
        r_cnt = res_map.get(sid, 0)
        a_cnt = att_map.get(sid, 0) + patt_map.get(sid, 0)
        total_linked = s_cnt + tt_cnt + hw_cnt + r_cnt + a_cnt
        out[sid] = {
            "students": s_cnt,
            "active_students": stu_act.get(sid, 0),
            "timetable": tt_cnt,
            "assignments": hw_cnt,
            "results": r_cnt,
            "attendance": a_cnt,
            "subjects": subj_map.get(sid, 0),
            "total_linked": total_linked,
            "can_hard_delete": (total_linked == 0),
        }
    return out


def get_section_impact(school_id: int, section_id: int) -> dict:
    """Return exact linked counts before archiving or deleting a class section."""
    students_cnt = _safe_count(lambda: Student.query.filter_by(school_id=school_id, section_id=section_id).count())
    active_students_cnt = _safe_count(lambda: Student.query.filter_by(school_id=school_id, section_id=section_id, status="Active").count())
    timetable_cnt = _safe_count(lambda: TimetableSlot.query.filter_by(school_id=school_id, section_id=section_id).count())
    homework_cnt = _safe_count(lambda: Homework.query.filter_by(school_id=school_id, section_id=section_id).count())
    results_cnt = _safe_count(lambda: ResultSession.query.filter_by(school_id=school_id, section_id=section_id).count())
    att_cnt = (
        _safe_count(lambda: AttendanceStudent.query.filter_by(school_id=school_id, section_id=section_id).count())
        + _safe_count(lambda: PeriodAttendance.query.filter_by(school_id=school_id, section_id=section_id).count())
    )
    subjects_cnt = _safe_count(lambda: ClassSubject.query.filter_by(school_id=school_id, section_id=section_id).count())
    total_linked = students_cnt + timetable_cnt + homework_cnt + results_cnt + att_cnt
    return {
        "students": students_cnt,
        "active_students": active_students_cnt,
        "timetable": timetable_cnt,
        "assignments": homework_cnt,
        "results": results_cnt,
        "attendance": att_cnt,
        "subjects": subjects_cnt,
        "total_linked": total_linked,
        "can_hard_delete": (total_linked == 0),
    }


def add_class_sections(
    school_id: int,
    class_name: str,
    sections_csv: str,
    academic_year: str = "2026-27",
    class_teacher_id=None,
    capacity: int = 60,
    room_no: str = "",
):
    """Create a class + one or multiple sections with duplicate (name+section+year) validation."""
    cname = (class_name or "").strip()
    ay = (academic_year or "2026-27").strip() or "2026-27"
    sec_names = [s.strip().upper() for s in (sections_csv or "A").split(",") if s.strip()]
    if not cname:
        return [], "Class name is required."
    if not sec_names:
        sec_names = ["A"]

    sc = SchoolClass.query.filter(
        SchoolClass.school_id == school_id,
        db.func.lower(SchoolClass.name) == cname.lower(),
        SchoolClass.academic_year == ay,
    ).first()

    if not sc:
        max_ord = db.session.query(db.func.max(SchoolClass.numeric_order)).filter_by(school_id=school_id).scalar() or 0
        sc = SchoolClass(
            school_id=school_id,
            name=cname,
            numeric_order=max_ord + 1,
            seat_capacity=max(1, capacity),
            academic_year=ay,
            is_archived=False,
        )
        db.session.add(sc)
        db.session.flush()
    elif sc.is_archived:
        sc.is_archived = False

    created = []
    duplicates = []
    for sname in sec_names:
        existing = Section.query.filter(
            Section.school_id == school_id,
            Section.class_id == sc.id,
            db.func.lower(Section.name) == sname.lower(),
            Section.academic_year == ay,
        ).first()
        if existing:
            duplicates.append(f"{cname}-{sname} ({ay})")
            continue
        sec = Section(
            school_id=school_id,
            class_id=sc.id,
            name=sname,
            room_no=room_no.strip(),
            class_teacher_id=class_teacher_id or None,
            capacity=max(1, capacity),
            academic_year=ay,
            is_archived=False,
        )
        db.session.add(sec)
        created.append(sec)

    db.session.commit()
    if not created and duplicates:
        return [], f"Duplicate class already exists: {', '.join(duplicates)}."
    warn = f" Skipped duplicates: {', '.join(duplicates)}." if duplicates else ""
    return created, warn


def move_students_between_sections(school_id: int, source_section_id: int, target_section_id: int) -> int:
    """Move all students from source section to target section while preserving historical records."""
    if source_section_id == target_section_id:
        return 0
    target = Section.query.filter_by(id=target_section_id, school_id=school_id, is_archived=False).first()
    if not target:
        return 0
    students = Student.query.filter_by(school_id=school_id, section_id=source_section_id).all()
    for st in students:
        st.class_id = target.class_id
        st.section_id = target.id
    db.session.commit()
    return len(students)


def hard_delete_empty_section(school_id: int, section_id: int):
    """Hard delete a section ONLY if zero students, timetable, assignments, results, or attendance exist."""
    sec = Section.query.filter_by(id=section_id, school_id=school_id).first()
    if not sec:
        return False, "Class section not found."
    impact = get_section_impact(school_id, section_id)
    if not impact["can_hard_delete"]:
        return False, (
            f"Cannot hard-delete {sec.full_name}: {impact['students']} students, "
            f"{impact['timetable']} timetable periods, {impact['assignments']} assignments, "
            f"{impact['results']} result sessions, and {impact['attendance']} attendance records are linked."
        )
    ClassSubject.query.filter_by(school_id=school_id, section_id=section_id).delete(synchronize_session=False)
    parent_cls = sec.school_class
    full_label = sec.full_name
    db.session.delete(sec)
    db.session.flush()
    if parent_cls and Section.query.filter_by(school_id=school_id, class_id=parent_cls.id).count() == 0:
        db.session.delete(parent_cls)
    db.session.commit()
    return True, f"Empty class {full_label} permanently deleted."
