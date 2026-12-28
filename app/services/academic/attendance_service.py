"""Powerful Student & Teacher Attendance service (period-wise, QR anti-proxy, audit IST, reports, substitute finder)."""
import base64
import calendar
import io
import math
import secrets
from datetime import date, datetime, timedelta

from app.core.runtime.extensions import db
from app.models import (
    AttendanceAuditLog,
    AttendanceHoliday,
    AttendanceQRSession,
    AttendanceStaff,
    AttendanceStudent,
    LeaveRequest,
    PeriodAttendance,
    Section,
    Staff,
    Student,
    Subject,
    TimetableSlot,
    User,
)

IST_OFFSET = timedelta(hours=5, minutes=30)


def utc_to_ist(dt: datetime) -> datetime:
    return (dt or datetime.utcnow()) + IST_OFFSET


def fmt_ist(dt: datetime) -> str:
    if not dt:
        return "-"
    return utc_to_ist(dt).strftime("%d %b %Y, %I:%M %p IST")


def log_attendance_audit(
    school_id: int,
    target_type: str,
    target_id: int,
    target_name: str,
    att_date: date,
    old_status: str,
    new_status: str,
    reason: str = "",
    user=None,
    period_no: int = 0,
):
    db.session.add(
        AttendanceAuditLog(
            school_id=school_id,
            target_type=target_type,
            target_id=target_id,
            target_name=target_name or "",
            attendance_date=att_date,
            period_no=period_no or 0,
            old_status=old_status or "Unmarked",
            new_status=new_status,
            reason=(reason or "").strip()[:255],
            changed_by_id=getattr(user, "id", None),
            changed_by_name=getattr(user, "full_name", "Admin") if user else "System",
        )
    )


def sync_daily_from_period(school_id: int, student: Student, att_date: date, marked_by=None, subject_id=None, source="Manual"):
    """Keep AttendanceStudent daily summary synced whenever period-wise attendance is recorded."""
    p_recs = PeriodAttendance.query.filter_by(
        school_id=school_id, student_id=student.id, attendance_date=att_date
    ).all()
    if not p_recs:
        return
    statuses = [r.status for r in p_recs]
    if "Present" in statuses:
        daily_st = "Present"
    elif "Late" in statuses:
        daily_st = "Late"
    elif "Leave" in statuses:
        daily_st = "Leave"
    else:
        daily_st = "Absent"

    daily = AttendanceStudent.query.filter_by(student_id=student.id, attendance_date=att_date).first()
    if daily:
        daily.status = daily_st
        daily.marked_by = marked_by
        daily.source = source
        if subject_id:
            daily.subject_id = subject_id
    else:
        db.session.add(
            AttendanceStudent(
                school_id=school_id,
                student_id=student.id,
                class_id=student.class_id,
                section_id=student.section_id,
                subject_id=subject_id,
                attendance_date=att_date,
                status=daily_st,
                marked_by=marked_by,
                source=source,
            )
        )


def is_holiday_date(school_id: int, check_date: date, section_id=None):
    q = AttendanceHoliday.query.filter_by(school_id=school_id, holiday_date=check_date)
    for h in q.all():
        if h.section_id is None or (section_id and h.section_id == section_id):
            return h
    return None


def make_qr_data_uri(payload: str) -> str:
    """Generate a base64 PNG QR data URI using qrcode if available, else crisp SVG placeholder."""
    try:
        import qrcode
        qr = qrcode.QRCode(box_size=6, border=2)
        qr.add_data(payload)
        qr.make(fit=True)
        img = qr.make_image(fill_color="#0D3B26", back_color="white")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="180" height="180" viewBox="0 0 180 180">'
            f'<rect width="180" height="180" fill="#ffffff" stroke="#0D3B26" stroke-width="6" rx="12"/>'
            f'<text x="90" y="84" text-anchor="middle" font-size="13" font-weight="bold" fill="#0D3B26">QR TOKEN</text>'
            f'<text x="90" y="106" text-anchor="middle" font-size="11" font-family="monospace" fill="#059669">{payload[-10:]}</text>'
            f'</svg>'
        )
        return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")


def create_qr_session(
    school_id: int,
    session_type: str = "student",
    section_id=None,
    subject_id=None,
    period_no: int = 0,
    ttl_minutes: int = 10,
    require_location: bool = False,
    created_by=None,
):
    """Create a fresh rotating QR session and deactivate stale ones for the same slot."""
    today = date.today()
    AttendanceQRSession.query.filter_by(
        school_id=school_id,
        session_type=session_type,
        section_id=section_id,
        period_no=period_no,
        session_date=today,
        is_active=True,
    ).update({"is_active": False}, synchronize_session=False)

    token = f"VSQ-{secrets.token_hex(4).upper()}"
    sess = AttendanceQRSession(
        school_id=school_id,
        session_type=session_type,
        section_id=section_id,
        subject_id=subject_id,
        period_no=period_no,
        session_date=today,
        token=token,
        expires_at=datetime.utcnow() + timedelta(minutes=max(2, min(60, ttl_minutes))),
        require_location=bool(require_location),
        is_active=True,
        created_by=created_by,
    )
    db.session.add(sess)
    db.session.commit()
    return sess


def get_attendance_dashboard_widgets(school_id: int, target_date: date = None) -> dict:
    """Dashboard widgets: today present %, class-wise bar chart, 30-day trend, defaulters count."""
    target_date = target_date or date.today()
    today_recs = AttendanceStudent.query.filter_by(school_id=school_id, attendance_date=target_date).all()
    today_present = sum(1 for r in today_recs if r.status in ("Present", "Late"))
    today_pct = round(today_present / len(today_recs) * 100, 1) if today_recs else 0.0

    # Class-wise attendance % (last 30 days)
    since = target_date - timedelta(days=29)
    recent_recs = AttendanceStudent.query.filter(
        AttendanceStudent.school_id == school_id,
        AttendanceStudent.attendance_date >= since,
        AttendanceStudent.attendance_date <= target_date,
    ).all()

    sec_map = {s.id: s.full_name for s in Section.query.filter_by(school_id=school_id, is_archived=False).all()}
    cls_agg = {}
    day_agg = {}
    for r in recent_recs:
        if r.section_id in sec_map:
            c = cls_agg.setdefault(r.section_id, {"label": sec_map[r.section_id], "present": 0, "total": 0})
            c["total"] += 1
            if r.status in ("Present", "Late"):
                c["present"] += 1
        d = day_agg.setdefault(r.attendance_date, {"present": 0, "total": 0})
        d["total"] += 1
        if r.status in ("Present", "Late"):
            d["present"] += 1

    class_bars = [
        {
            "label": v["label"],
            "pct": round(v["present"] / v["total"] * 100, 1) if v["total"] else 0.0,
            "total": v["total"],
        }
        for v in cls_agg.values()
    ]
    trend_30d = [
        {
            "date": dt.strftime("%d %b"),
            "pct": round(v["present"] / v["total"] * 100, 1) if v["total"] else 0.0,
        }
        for dt, v in sorted(day_agg.items())
    ]

    # Defaulters < 75%
    all_stu = Student.query.filter_by(school_id=school_id, status="Active").all()
    all_att = AttendanceStudent.query.filter_by(school_id=school_id).all()
    stu_att_map = {}
    for a in all_att:
        stu_att_map.setdefault(a.student_id, []).append(a)

    defaulters = []
    for st in all_stu:
        recs = stu_att_map.get(st.id, [])
        if recs:
            att_cnt = sum(1 for r in recs if r.status in ("Present", "Late"))
            pct = round(att_cnt / len(recs) * 100, 1)
            if pct < 75.0:
                needed = max(0, math.ceil(3 * len(recs) - 4 * att_cnt))
                defaulters.append({"student": st, "pct": pct, "attended": att_cnt, "total": len(recs), "needed": needed})
    defaulters.sort(key=lambda x: x["pct"])

    return {
        "today_pct": today_pct,
        "today_present": today_present,
        "today_total": len(today_recs),
        "class_bars": class_bars[:8],
        "trend_30d": trend_30d,
        "defaulters": defaulters,
        "defaulters_count": len(defaulters),
    }


def build_attendance_report(
    school_id: int,
    report_type: str = "class",
    section_id=None,
    subject_id=None,
    student_id=None,
    from_date: date = None,
    to_date: date = None,
):
    """Unified Class / Subject / Student / Date-Range report builder returning (title, headers, rows)."""
    to_date = to_date or date.today()
    from_date = from_date or (to_date - timedelta(days=30))

    if report_type == "subject":
        q = PeriodAttendance.query.filter(
            PeriodAttendance.school_id == school_id,
            PeriodAttendance.attendance_date >= from_date,
            PeriodAttendance.attendance_date <= to_date,
        )
        if section_id:
            q = q.filter(PeriodAttendance.section_id == section_id)
        if subject_id:
            q = q.filter(PeriodAttendance.subject_id == subject_id)
        recs = q.all()
        agg = {}
        for r in recs:
            key = (r.student_id, r.subject_id or 0)
            b = agg.setdefault(key, {"student": r.student, "subject": r.subject.name if r.subject else "General", "p": 0, "a": 0, "l": 0, "t": 0})
            b["t"] += 1
            if r.status == "Present":
                b["p"] += 1
            elif r.status == "Late":
                b["l"] += 1
            else:
                b["a"] += 1
        headers = ["Roll No", "Student", "Class", "Subject", "Present", "Late", "Absent", "Total", "Attendance %"]
        rows = []
        for b in agg.values():
            pct = round((b["p"] + b["l"]) / b["t"] * 100, 1) if b["t"] else 0.0
            rows.append([
                b["student"].roll_number if b["student"] else "-",
                b["student"].full_name if b["student"] else "-",
                b["student"].class_section if b["student"] else "-",
                b["subject"],
                b["p"],
                b["l"],
                b["a"],
                b["t"],
                f"{pct}%",
            ])
        return f"Subject-Wise Attendance ({from_date} to {to_date})", headers, rows

    if report_type == "student" and student_id:
        st = Student.query.filter_by(id=student_id, school_id=school_id).first()
        recs = (
            AttendanceStudent.query.filter(
                AttendanceStudent.school_id == school_id,
                AttendanceStudent.student_id == student_id,
                AttendanceStudent.attendance_date >= from_date,
                AttendanceStudent.attendance_date <= to_date,
            )
            .order_by(AttendanceStudent.attendance_date.desc())
            .all()
        )
        headers = ["Date", "Status", "Subject", "Source", "Remarks"]
        rows = [
            [
                r.attendance_date.isoformat(),
                r.status,
                r.subject.name if r.subject else "Daily Roll Call",
                r.source or "Manual",
                r.remarks or r.edit_reason or "-",
            ]
            for r in recs
        ]
        name = st.full_name if st else f"Student #{student_id}"
        return f"Student Attendance Report — {name}", headers, rows

    # Default: Class or Date-Range summary
    q = AttendanceStudent.query.filter(
        AttendanceStudent.school_id == school_id,
        AttendanceStudent.attendance_date >= from_date,
        AttendanceStudent.attendance_date <= to_date,
    )
    if section_id:
        q = q.filter(AttendanceStudent.section_id == section_id)
    recs = q.all()
    if report_type == "date_range":
        headers = ["Date", "Roll No", "Student", "Class", "Status", "Source", "Edit Reason"]
        rows = [
            [
                r.attendance_date.isoformat(),
                r.student.roll_number if r.student else "-",
                r.student.full_name if r.student else "-",
                r.student.class_section if r.student else "-",
                r.status,
                r.source or "Manual",
                r.edit_reason or "-",
            ]
            for r in sorted(recs, key=lambda x: (x.attendance_date, x.student.roll_number if x.student else ""), reverse=True)
        ]
        return f"Attendance Date-Range Register ({from_date} to {to_date})", headers, rows

    # Class aggregate summary
    agg = {}
    for r in recs:
        b = agg.setdefault(r.student_id, {"student": r.student, "p": 0, "l": 0, "a": 0, "t": 0})
        b["t"] += 1
        if r.status == "Present":
            b["p"] += 1
        elif r.status == "Late":
            b["l"] += 1
        else:
            b["a"] += 1
    headers = ["Roll No", "Student", "Class", "Present", "Late", "Absent", "Total Days", "Attendance %", "Standing"]
    rows = []
    for b in sorted(agg.values(), key=lambda x: x["student"].roll_number if x["student"] else ""):
        pct = round((b["p"] + b["l"]) / b["t"] * 100, 1) if b["t"] else 0.0
        rows.append([
            b["student"].roll_number if b["student"] else "-",
            b["student"].full_name if b["student"] else "-",
            b["student"].class_section if b["student"] else "-",
            b["p"],
            b["l"],
            b["a"],
            b["t"],
            f"{pct}%",
            "Regular" if pct >= 75.0 else "Defaulter (<75%)",
        ])
    return f"Class Attendance Summary ({from_date} to {to_date})", headers, rows


def get_teacher_attendance_dashboard(
    school_id: int,
    target_date: date,
    year: int,
    month: int,
    dept_filter: str = "",
    status_filter: str = "",
    search_q: str = "",
):
    """Build complete Admin Teacher Attendance view + affected timetable periods & substitute suggestions."""
    staff_all = Staff.query.filter_by(school_id=school_id, status="Active").order_by(Staff.full_name).all()
    departments = sorted({(s.department or "General") for s in staff_all})

    today_rows = {
        r.staff_id: r
        for r in AttendanceStaff.query.filter_by(school_id=school_id, attendance_date=target_date).all()
    }

    # Month range
    days_in_month = calendar.monthrange(year, month)[1]
    m_start = date(year, month, 1)
    m_end = date(year, month, days_in_month)
    month_rows = AttendanceStaff.query.filter(
        AttendanceStaff.school_id == school_id,
        AttendanceStaff.attendance_date >= m_start,
        AttendanceStaff.attendance_date <= m_end,
    ).all()
    by_staff_month = {}
    for r in month_rows:
        by_staff_month.setdefault(r.staff_id, []).append(r)

    # Approved leaves in current year for leave balance (annual quota = 12)
    yr_start = date(year, 1, 1)
    approved_leaves = LeaveRequest.query.filter(
        LeaveRequest.school_id == school_id,
        LeaveRequest.applicant_type == "staff",
        LeaveRequest.status == "Approved",
        LeaveRequest.from_date >= yr_start,
    ).all()
    leave_days_used = {}
    for lv in approved_leaves:
        if lv.staff_id:
            days = max(1, (lv.to_date - lv.from_date).days + 1)
            leave_days_used[lv.staff_id] = leave_days_used.get(lv.staff_id, 0) + days

    summary_counts = {"Present": 0, "Absent": 0, "Late": 0, "Leave": 0, "Unmarked": 0}
    dept_agg = {}
    teacher_rows = []
    absent_user_ids = {}

    for st in staff_all:
        rec = today_rows.get(st.id)
        st_today = rec.status if rec else "Unmarked"
        summary_counts[st_today] = summary_counts.get(st_today, 0) + 1

        m_recs = by_staff_month.get(st.id, [])
        m_present = sum(1 for r in m_recs if r.status in ("Present", "Late"))
        m_late = sum(1 for r in m_recs if r.status == "Late")
        m_absent = sum(1 for r in m_recs if r.status == "Absent")
        m_leave = sum(1 for r in m_recs if r.status == "Leave")
        m_total = len(m_recs)
        m_pct = round(m_present / m_total * 100, 1) if m_total else 100.0
        balance = max(0, 12 - leave_days_used.get(st.id, 0))

        dept = st.department or "General"
        da = dept_agg.setdefault(dept, {"department": dept, "total_staff": 0, "present_today": 0, "late_month": 0, "pct_sum": 0.0})
        da["total_staff"] += 1
        if st_today in ("Present", "Late"):
            da["present_today"] += 1
        da["late_month"] += m_late
        da["pct_sum"] += m_pct

        if st_today in ("Absent", "Leave") and st.user_id:
            absent_user_ids[st.user_id] = st

        # Apply UI filters
        if dept_filter and dept.lower() != dept_filter.lower():
            continue
        if status_filter and st_today.lower() != status_filter.lower():
            continue
        if search_q and search_q.lower() not in (st.full_name + " " + (st.employee_code or "") + " " + dept).lower():
            continue

        teacher_rows.append({
            "staff": st,
            "today": rec,
            "today_status": st_today,
            "month_pct": m_pct,
            "month_present": m_present,
            "month_late": m_late,
            "month_absent": m_absent,
            "month_leave": m_leave,
            "month_total": m_total,
            "leave_balance": balance,
        })

    dept_summary = [
        {
            "department": d["department"],
            "total_staff": d["total_staff"],
            "present_today": d["present_today"],
            "late_month": d["late_month"],
            "avg_pct": round(d["pct_sum"] / d["total_staff"], 1) if d["total_staff"] else 0.0,
        }
        for d in sorted(dept_agg.values(), key=lambda x: x["department"])
    ]

    # Timetable Link: affected periods today for absent/on-leave teachers + free substitute suggestion
    weekday_name = target_date.strftime("%A")  # e.g., Monday
    today_slots = TimetableSlot.query.filter_by(school_id=school_id, day_of_week=weekday_name).order_by(TimetableSlot.period_no).all()
    busy_by_period = {}
    for sl in today_slots:
        if sl.teacher_id:
            busy_by_period.setdefault(sl.period_no, set()).add(sl.teacher_id)

    all_teachers_users = [s for s in staff_all if s.user_id and s.user_id not in absent_user_ids]
    # Also know which subjects each teacher teaches in TimetableSlot
    teacher_subjects = {}
    for sl in TimetableSlot.query.filter_by(school_id=school_id).all():
        if sl.teacher_id and sl.subject_id:
            teacher_subjects.setdefault(sl.teacher_id, set()).add(sl.subject_id)

    affected_periods = []
    for sl in today_slots:
        if sl.teacher_id in absent_user_ids:
            busy = busy_by_period.get(sl.period_no, set())
            same_subj = [
                t.full_name for t in all_teachers_users
                if t.user_id not in busy and sl.subject_id in teacher_subjects.get(t.user_id, set())
            ]
            other_free = [
                t.full_name for t in all_teachers_users
                if t.user_id not in busy and t.full_name not in same_subj
            ]
            affected_periods.append({
                "slot": sl,
                "absent_teacher": absent_user_ids[sl.teacher_id].full_name,
                "same_subject_subs": same_subj[:3],
                "other_free_subs": other_free[:3],
            })

    defaulters_late = [r for r in teacher_rows if (r["month_total"] > 0 and r["month_pct"] < 80.0) or r["month_late"] >= 2]

    return {
        "departments": departments,
        "summary_counts": summary_counts,
        "teacher_rows": teacher_rows,
        "dept_summary": dept_summary,
        "affected_periods": affected_periods,
        "defaulters_late": defaulters_late,
        "weekday_name": weekday_name,
    }
