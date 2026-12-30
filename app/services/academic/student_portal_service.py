import calendar
import math
from collections import defaultdict
from datetime import date
from sqlalchemy.orm import joinedload
from app.core.runtime.toggles import get_library_fine_rate
from app.models import (
    AttendanceHoliday,
    AttendanceStudent,
    Book,
    BookIssue,
    BookReservation,
    Invoice,
    Payment,
    PeriodAttendance,
    Receipt,
    Student,
)


_HOLIDAY_CACHE = {}
_HOLIDAY_TTL = 60.0


def _get_school_holidays(school_id):
    import time as _t
    now = _t.monotonic()
    hit = _HOLIDAY_CACHE.get(school_id)
    if hit and (now - hit[0]) < _HOLIDAY_TTL:
        return hit[1]
    rows = AttendanceHoliday.query.filter_by(school_id=school_id).all()
    data = [(h.holiday_date, h.section_id) for h in rows]
    _HOLIDAY_CACHE[school_id] = (now, data)
    return data


def build_student_attendance(school_id, student_id, year=None, month=None, student=None):
    today = date.today()
    yr = year or today.year
    mo = month or today.month
    stu = student if student is not None else Student.query.filter_by(id=student_id, school_id=school_id).first()
    sec_id = stu.section_id if stu else None

    # Holiday dates (not counted in denominator)
    holidays = _get_school_holidays(school_id)
    holiday_dates = {
        h_date for h_date, h_sec in holidays
        if h_sec is None or (sec_id and h_sec == sec_id)
    }

    daily_rows = (
        AttendanceStudent.query.options(joinedload(AttendanceStudent.subject))
        .filter_by(school_id=school_id, student_id=student_id)
        .order_by(AttendanceStudent.attendance_date.desc())
        .all()
    )
    period_rows = (
        PeriodAttendance.query.options(joinedload(PeriodAttendance.subject))
        .filter_by(school_id=school_id, student_id=student_id)
        .order_by(PeriodAttendance.attendance_date.desc(), PeriodAttendance.period_no.desc())
        .all()
    )

    # Filter out holiday dates from countable rows
    daily_valid = [r for r in daily_rows if r.attendance_date not in holiday_dates]
    period_valid = [r for r in period_rows if r.attendance_date not in holiday_dates]

    # Use period-level records when available for lecture-accurate %; fall back to daily records
    primary_rows = period_valid if period_valid else daily_valid
    total = len(primary_rows)
    present = sum(1 for r in primary_rows if r.status == "Present")
    late = sum(1 for r in primary_rows if r.status == "Late")
    absent = sum(1 for r in primary_rows if r.status == "Absent")
    attended = present + late
    overall_pct = round((attended / total) * 100, 1) if total else None

    # Lectures needed to reach 75%: (attended + x) / (total + x) >= 0.75 => x >= 3*total - 4*attended
    lectures_needed = max(0, math.ceil(3 * total - 4 * attended)) if (total and overall_pct < 75.0) else 0
    can_miss_safely = max(0, math.floor((attended / 0.75) - total)) if (total and overall_pct >= 75.0) else 0

    # Subject-wise breakdown combines period rows + daily rows with subject_id
    subj_source = period_valid if period_valid else daily_valid
    by_subj = defaultdict(lambda: {"name": "General / Daily", "present": 0, "late": 0, "absent": 0, "total": 0})
    for r in subj_source:
        key = r.subject_id or 0
        if r.subject:
            by_subj[key]["name"] = r.subject.name
        by_subj[key]["total"] += 1
        if r.status == "Present":
            by_subj[key]["present"] += 1
        elif r.status == "Late":
            by_subj[key]["late"] += 1
        elif r.status == "Absent":
            by_subj[key]["absent"] += 1

    subject_rows = []
    for v in by_subj.values():
        s_att = v["present"] + v["late"]
        pct = round((s_att / v["total"]) * 100, 1) if v["total"] else 0.0
        s_need = max(0, math.ceil(3 * v["total"] - 4 * s_att)) if (v["total"] and pct < 75.0) else 0
        subject_rows.append({**v, "pct": pct, "needed": s_need})
    subject_rows.sort(key=lambda x: x["name"])

    status_by_day = {}
    for h_dt in holiday_dates:
        if h_dt.year == yr and h_dt.month == mo:
            status_by_day[h_dt.day] = "Holiday"
    for r in daily_rows:
        if r.attendance_date and r.attendance_date.year == yr and r.attendance_date.month == mo:
            if r.attendance_date not in holiday_dates:
                status_by_day[r.attendance_date.day] = r.status

    cal = calendar.Calendar(firstweekday=0)
    weeks = []
    for week in cal.monthdayscalendar(yr, mo):
        w_cells = []
        for d_num in week:
            w_cells.append({
                "day": d_num,
                "status": status_by_day.get(d_num, ""),
                "is_today": (d_num == today.day and mo == today.month and yr == today.year),
            })
        weeks.append(w_cells)

    return {
        "total": total,
        "present": present,
        "late": late,
        "absent": absent,
        "overall_pct": overall_pct,
        "below_75": (overall_pct is not None and overall_pct < 75.0),
        "lectures_needed_for_75": lectures_needed,
        "can_miss_safely": can_miss_safely,
        "subject_rows": subject_rows,
        "month_label": date(yr, mo, 1).strftime("%B %Y"),
        "weeks": weeks,
        "recent": primary_rows[:15],
        "has_period_data": bool(period_valid),
    }


def build_student_fees(school_id, student_id):
    invoices = (
        Invoice.query.filter_by(school_id=school_id, student_id=student_id)
        .order_by(Invoice.due_date.asc(), Invoice.id.desc())
        .all()
    )
    receipts = (
        Receipt.query.filter_by(school_id=school_id, student_id=student_id)
        .order_by(Receipt.created_at.desc())
        .all()
    )
    payments = (
        Payment.query.filter_by(school_id=school_id, student_id=student_id)
        .order_by(Payment.created_at.desc())
        .all()
    )
    today = date.today()
    total_fee = round(sum(float(i.total_amount or 0) - float(i.discount_amount or 0) + float(i.late_fee or 0) for i in invoices), 2)
    total_paid = round(sum(float(i.paid_amount or 0) for i in invoices), 2)
    total_due = round(max(0.0, total_fee - total_paid), 2)
    unpaid_invoices = [i for i in invoices if float(i.balance_due or 0) > 0]
    due_dates = [i.due_date for i in unpaid_invoices if i.due_date]
    next_due_date = min(due_dates) if due_dates else None
    overdue_count = sum(1 for i in unpaid_invoices if i.due_date and i.due_date < today)
    next_payable_invoice = unpaid_invoices[0] if unpaid_invoices else None
    return {
        "invoices": invoices,
        "receipts": receipts,
        "payments": payments,
        "total_fee": total_fee,
        "total_paid": total_paid,
        "total_due": total_due,
        "next_due_date": next_due_date,
        "overdue_count": overdue_count,
        "next_payable_invoice": next_payable_invoice,
        "today": today,
    }


def build_student_library(school_id, student_id, issues=None):
    fine_rate = get_library_fine_rate(school_id)
    today = date.today()
    if issues is None:
        issues = (
            BookIssue.query.options(joinedload(BookIssue.book))
            .filter_by(school_id=school_id, student_id=student_id)
            .order_by(BookIssue.issue_date.desc())
            .all()
        )
    active_issues = []
    history_issues = []
    total_live_fine = 0.0
    for iss in issues:
        if iss.status == "Issued":
            od_days = max(0, (today - iss.due_date).days) if iss.due_date else 0
            live_fine = round(od_days * fine_rate, 2)
            total_live_fine += live_fine
            active_issues.append({"issue": iss, "overdue_days": od_days, "live_fine": live_fine})
        else:
            history_issues.append(iss)

    reservable_books = (
        Book.query.filter(Book.school_id == school_id, Book.available_copies <= 0)
        .order_by(Book.title.asc())
        .all()
    )
    my_reservations = (
        BookReservation.query.options(joinedload(BookReservation.book))
        .filter_by(school_id=school_id, student_id=student_id, status="Active")
        .all()
    )
    reserved_book_ids = {r.book_id for r in my_reservations}
    return {
        "active_issues": active_issues,
        "history_issues": history_issues,
        "total_live_fine": round(total_live_fine, 2),
        "fine_rate": fine_rate,
        "reservable_books": reservable_books,
        "my_reservations": my_reservations,
        "reserved_book_ids": reserved_book_ids,
    }


def build_student_progress_points(official_result_records, published_quiz_results, report_cards):
    points = []
    for rec in reversed(official_result_records or []):
        if not rec:
            continue
        sess = getattr(rec, "session", None)
        label = (sess.name[:18] if (sess and getattr(sess, "name", None)) else f"Result #{getattr(rec, 'id', '')}")
        points.append({"label": label, "pct": round(float(getattr(rec, "percentage", 0) or 0), 1), "kind": "Official"})
    for item in reversed(published_quiz_results or []):
        if isinstance(item, dict):
            q, att = item.get("quiz"), item.get("attempt")
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            q, att = item[0], item[1]
        else:
            continue
        if not q or not att:
            continue
        points.append({"label": (getattr(q, "title", None) or "Quiz")[:18], "pct": round(float(getattr(att, "percentage", 0) or 0), 1), "kind": "MCQ"})
    for rc in reversed(report_cards or []):
        if not rc:
            continue
        ex = getattr(rc, "exam", None)
        label = (ex.name[:18] if (ex and getattr(ex, "name", None)) else f"Exam #{getattr(rc, 'id', '')}")
        points.append({"label": label, "pct": round(float(getattr(rc, "percentage", 0) or 0), 1), "kind": "Exam"})
    return points[-10:]
