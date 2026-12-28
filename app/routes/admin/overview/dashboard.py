from datetime import date, datetime
from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from sqlalchemy import func
from app.core.runtime.extensions import db
from app.models import (
    Admission,
    AttendanceStudent,
    Enquiry,
    Invoice,
    MessageLog,
    OnlineQuiz,
    Payment,
    Receipt,
    SchoolClass,
    Staff,
    Student,
)
from app.core.security.decorators import admin_access_required, current_school_id, roles_required

dashboard_bp = Blueprint("dashboard", __name__, url_prefix="/admin")


def _safe_widget(name, fn, default, errors_dict):
    """Run a dashboard widget query in isolation; log full traceback and record a clean warning instead of 500."""
    try:
        return fn()
    except Exception as exc:
        current_app.logger.exception("Admin dashboard widget '%s' failed: %s", name, exc)
        try:
            db.session.rollback()
        except Exception:
            pass
        errors_dict[name] = "Temporarily unavailable — logged for admin review."
        return default


@dashboard_bp.route("")
@dashboard_bp.route("/")
@admin_access_required
def index():
    sid = current_school_id()
    today = date.today()
    widget_errors = {}

    total_students = _safe_widget(
        "Student Count",
        lambda: Student.query.filter_by(school_id=sid, status="Active").count(),
        0,
        widget_errors,
    )
    total_staff = _safe_widget(
        "Faculty Count",
        lambda: Staff.query.filter_by(school_id=sid, status="Active").count(),
        0,
        widget_errors,
    )
    new_admissions = _safe_widget(
        "Admissions Count",
        lambda: Admission.query.filter_by(school_id=sid).count(),
        0,
        widget_errors,
    )
    pending_enquiries = _safe_widget(
        "Pending Enquiries",
        lambda: Enquiry.query.filter(
            Enquiry.school_id == sid, Enquiry.status.in_(["New", "Contacted", "Visit"])
        ).count(),
        0,
        widget_errors,
    )

    # Attendance today
    today_att = _safe_widget(
        "Today Attendance",
        lambda: AttendanceStudent.query.filter_by(school_id=sid, attendance_date=today).all(),
        [],
        widget_errors,
    )
    present_today = sum(1 for a in today_att if a.status in ("Present", "Late"))
    att_total = len(today_att) or total_students or 1
    attendance_pct = round((present_today / att_total) * 100, 1) if today_att else 0.0

    # Fees collected & due
    fees_collected = _safe_widget(
        "Fees Collected",
        lambda: float(
            db.session.query(func.coalesce(func.sum(Payment.amount), 0.0))
            .filter_by(school_id=sid, status="Success")
            .scalar()
            or 0.0
        ),
        0.0,
        widget_errors,
    )
    def _load_due_summary():
        row = (
            db.session.query(
                func.coalesce(func.sum(Invoice.total_amount - Invoice.paid_amount), 0.0),
                func.count(Invoice.id),
            )
            .filter(
                Invoice.school_id == sid,
                Invoice.status.in_(["Due", "Partial"]),
                (Invoice.total_amount - Invoice.paid_amount) > 0,
            )
            .first()
        )
        return (float(row[0] or 0.0), int(row[1] or 0)) if row else (0.0, 0)

    fees_due, pending_invoices_count = _safe_widget(
        "Pending Invoices", _load_due_summary, (0.0, 0), widget_errors
    )

    # Birthdays today
    birthdays_today = _safe_widget(
        "Birthdays Today",
        lambda: [
            s for s in Student.query.filter_by(school_id=sid, status="Active").all()
            if s.dob and s.dob.month == today.month and s.dob.day == today.day
        ],
        [],
        widget_errors,
    )

    # Recent admissions
    recent_admissions = _safe_widget(
        "Recent Admissions",
        lambda: Admission.query.filter_by(school_id=sid).order_by(Admission.created_at.desc()).limit(6).all(),
        [],
        widget_errors,
    )

    # Automation today strip (single GROUP BY query instead of 3 round-trips)
    start_of_day = datetime(today.year, today.month, today.day)
    msg_today_map = _safe_widget(
        "Automation Strip",
        lambda: dict(
            db.session.query(MessageLog.template_code, func.count(MessageLog.id))
            .filter(
                MessageLog.school_id == sid,
                MessageLog.template_code.in_(["fee_reminder", "absence_alert", "notice_broadcast"]),
                MessageLog.created_at >= start_of_day,
            )
            .group_by(MessageLog.template_code)
            .all()
        ),
        {},
        widget_errors,
    )
    fee_reminders_today = int(msg_today_map.get("fee_reminder", 0) or 0)
    absence_alerts_today = int(msg_today_map.get("absence_alert", 0) or 0)
    notices_today = int(msg_today_map.get("notice_broadcast", 0) or 0)

    # Class-wise attendance summary for chart (all active classes, real counts prioritized)
    def _load_class_chart():
        classes = (
            SchoolClass.query.filter_by(school_id=sid, is_archived=False)
            .order_by(SchoolClass.numeric_order, SchoolClass.name)
            .all()
        )
        stu_counts = dict(
            db.session.query(Student.class_id, func.count(Student.id))
            .filter_by(school_id=sid, status="Active")
            .group_by(Student.class_id)
            .all()
        )
        out = []
        for c in classes:
            c_att = [a for a in today_att if a.class_id == c.id]
            c_pres = sum(1 for a in c_att if a.status in ("Present", "Late"))
            c_tot = len(c_att)
            enrolled = int(stu_counts.get(c.id, 0) or 0)
            pct = round((c_pres / c_tot) * 100, 1) if c_tot else 0.0
            out.append({
                "name": c.name,
                "pct": pct,
                "present": c_pres,
                "total": c_tot,
                "enrolled": enrolled,
                "_order": c.numeric_order or 999,
            })
        # Put classes with attendance or enrolled students first, then remaining active classes
        out.sort(key=lambda r: (0 if r["total"] > 0 else (1 if r["enrolled"] > 0 else 2), r["_order"], r["name"]))
        for r in out:
            r.pop("_order", None)
        return out

    class_chart = _safe_widget("Class Attendance Chart", _load_class_chart, [], widget_errors)

    # Global search
    q = request.args.get("q", "").strip()
    search_results = None
    if q:
        def _run_search():
            return {
                "students": Student.query.filter(
                    Student.school_id == sid,
                    (Student.first_name.ilike(f"%{q}%"))
                    | (Student.last_name.ilike(f"%{q}%"))
                    | (Student.roll_number.ilike(f"%{q}%"))
                    | (Student.admission_no.ilike(f"%{q}%")),
                ).limit(6).all(),
                "quizzes": OnlineQuiz.query.filter(
                    OnlineQuiz.school_id == sid,
                    (OnlineQuiz.title.ilike(f"%{q}%"))
                    | (OnlineQuiz.description.ilike(f"%{q}%")),
                ).order_by(OnlineQuiz.created_at.desc()).limit(6).all(),
                "invoices": Invoice.query.join(Student, Invoice.student_id == Student.id).filter(
                    Invoice.school_id == sid,
                    (Invoice.invoice_no.ilike(f"%{q}%"))
                    | (Invoice.fee_label.ilike(f"%{q}%"))
                    | (Student.first_name.ilike(f"%{q}%"))
                    | (Student.last_name.ilike(f"%{q}%")),
                ).order_by(Invoice.due_date.desc()).limit(6).all(),
                "admissions": Admission.query.filter(
                    Admission.school_id == sid,
                    (Admission.student_name.ilike(f"%{q}%"))
                    | (Admission.application_no.ilike(f"%{q}%")),
                ).limit(5).all(),
                "receipts": Receipt.query.filter(
                    Receipt.school_id == sid, Receipt.receipt_no.ilike(f"%{q}%")
                ).limit(5).all(),
            }
        search_results = _safe_widget("Global Search", _run_search, None, widget_errors)

    from app.services.system.analytics_service import get_admin_analytics
    analytics = _safe_widget("Analytics Charts", lambda: get_admin_analytics(sid), None, widget_errors)

    return render_template(
        "admin/dashboard.html",
        analytics=analytics,
        widget_errors=widget_errors,
        total_students=total_students,
        total_staff=total_staff,
        new_admissions=new_admissions,
        pending_enquiries=pending_enquiries,
        present_today=present_today,
        att_total=len(today_att),
        attendance_pct=attendance_pct,
        fees_collected=fees_collected,
        fees_due=fees_due,
        pending_invoices_count=pending_invoices_count,
        birthdays_today=birthdays_today,
        recent_admissions=recent_admissions,
        fee_reminders_today=fee_reminders_today,
        absence_alerts_today=absence_alerts_today,
        notices_today=notices_today,
        class_chart=class_chart,
        q=q,
        search_results=search_results,
    )


@dashboard_bp.route("/demo-data", methods=["POST"])
@roles_required("school_admin")
def manage_demo_data():
    from flask_login import current_user
    from app.services.system.analytics_service import clear_demo_campus_data, seed_demo_campus_data
    sid = current_school_id()
    action = request.form.get("demo_action", "seed")
    if action == "clear":
        clear_demo_campus_data(sid)
        flash("All [DEMO] campus data removed cleanly.", "info")
    else:
        res = seed_demo_campus_data(sid, actor_user_id=current_user.id)
        if res.get("ok"):
            flash(f"Demo campus data seeded for {res['student_name']}'s class (clearly tagged [DEMO] and deletable).", "success")
        else:
            flash(res.get("message", "Could not seed demo data."), "warning")
    return redirect(request.referrer or url_for("dashboard.index"))
