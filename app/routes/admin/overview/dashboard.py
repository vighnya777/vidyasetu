from datetime import date, datetime, timedelta
from flask import flash, redirect, url_for, Blueprint, render_template, request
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
from app.core.security.decorators import roles_required, admin_access_required, current_school_id

dashboard_bp = Blueprint("dashboard", __name__, url_prefix="/admin")


@dashboard_bp.route("")
@dashboard_bp.route("/")
@admin_access_required
def index():
    sid = current_school_id()
    today = date.today()

    total_students = Student.query.filter_by(school_id=sid, status="Active").count()
    total_staff = Staff.query.filter_by(school_id=sid, status="Active").count()
    new_admissions = Admission.query.filter_by(school_id=sid).count()
    pending_enquiries = Enquiry.query.filter(
        Enquiry.school_id == sid, Enquiry.status.in_(["New", "Contacted", "Visit"])
    ).count()

    # Attendance today
    today_att = AttendanceStudent.query.filter_by(school_id=sid, attendance_date=today).all()
    present_today = sum(1 for a in today_att if a.status in ("Present", "Late"))
    att_total = len(today_att) or total_students or 1
    attendance_pct = round((present_today / att_total) * 100, 1) if today_att else 0.0

    # Fees collected & due
    fees_collected = (
        db.session.query(func.coalesce(func.sum(Payment.amount), 0.0))
        .filter_by(school_id=sid, status="Success")
        .scalar()
        or 0.0
    )
    due_invoices = Invoice.query.filter(
        Invoice.school_id == sid, Invoice.status.in_(["Due", "Partial"])
    ).all()
    fees_due = sum(inv.balance_due for inv in due_invoices)
    pending_invoices_count = len([i for i in due_invoices if i.balance_due > 0])

    # Birthdays today
    birthdays_today = [
        s for s in Student.query.filter_by(school_id=sid, status="Active").all()
        if s.dob and s.dob.month == today.month and s.dob.day == today.day
    ]

    # Recent admissions
    recent_admissions = (
        Admission.query.filter_by(school_id=sid)
        .order_by(Admission.created_at.desc())
        .limit(6)
        .all()
    )

    # Automation today strip
    start_of_day = datetime(today.year, today.month, today.day)
    fee_reminders_today = MessageLog.query.filter(
        MessageLog.school_id == sid,
        MessageLog.template_code == "fee_reminder",
        MessageLog.created_at >= start_of_day,
    ).count()
    absence_alerts_today = MessageLog.query.filter(
        MessageLog.school_id == sid,
        MessageLog.template_code == "absence_alert",
        MessageLog.created_at >= start_of_day,
    ).count()
    notices_today = MessageLog.query.filter(
        MessageLog.school_id == sid,
        MessageLog.template_code == "notice_broadcast",
        MessageLog.created_at >= start_of_day,
    ).count()

    # Class-wise attendance summary for chart
    classes = SchoolClass.query.filter_by(school_id=sid).order_by(SchoolClass.numeric_order).limit(6).all()
    class_chart = []
    for c in classes:
        c_att = [a for a in today_att if a.class_id == c.id]
        c_pres = sum(1 for a in c_att if a.status in ("Present", "Late"))
        pct = round((c_pres / len(c_att)) * 100, 1) if c_att else 0
        class_chart.append({"name": c.name, "pct": pct, "present": c_pres, "total": len(c_att)})

    # Global search
    q = request.args.get("q", "").strip()
    search_results = None
    if q:
        search_results = {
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

    from app.services.system.analytics_service import get_admin_analytics
    analytics = get_admin_analytics(sid)
    return render_template(
        "admin/dashboard.html",
        analytics=analytics,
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
    from app.services.system.analytics_service import seed_demo_campus_data, clear_demo_campus_data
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
