from datetime import date, datetime, timedelta
from app.core.runtime.extensions import db
from app.models import (
    School,
    Student,
    Staff,
    AttendanceStudent,
    Invoice,
    BookIssue,
    Vehicle,
)
from app.services.messaging.channels import send_whatsapp


def send_daily_absence_alerts(school_id: int, target_date: date = None) -> int:
    """Send duplicate-safe WhatsApp absence alerts for absent students."""
    target_date = target_date or date.today()
    school = db.session.get(School, school_id)
    school_name = school.name if school else "School"
    records = AttendanceStudent.query.filter_by(
        school_id=school_id, attendance_date=target_date, status="Absent", alert_sent_at=None
    ).all()
    sent_count = 0
    for rec in records:
        student = rec.student
        parent = student.primary_parent if student else None
        if not parent:
            continue
        dedupe = f"absence-{student.id}-{target_date.isoformat()}"
        body = (
            f"Dear Parent, {student.full_name} (Class {student.class_section}) was marked ABSENT "
            f"today ({target_date.strftime('%d %b %Y')}). If this is unexpected, please contact "
            f"{school_name} office. - Powered by VidyaSetu"
        )
        _, created = send_whatsapp(
            school_id=school_id,
            to_phone=parent.whatsapp_number,
            body=body,
            template_code="absence_alert",
            recipient_name=parent.father_name or "Parent",
            dedupe_key=dedupe,
        )
        rec.alert_sent_at = datetime.utcnow()
        if created:
            sent_count += 1
    db.session.commit()
    return sent_count


def send_fee_due_reminders(school_id: int, today: date = None) -> int:
    """Send duplicate-safe fee reminders 3 days before, on due date, and 3 days after."""
    today = today or date.today()
    school = db.session.get(School, school_id)
    school_name = school.name if school else "School"
    invoices = Invoice.query.filter(
        Invoice.school_id == school_id, Invoice.status.in_(["Due", "Partial"])
    ).all()
    sent_count = 0
    for inv in invoices:
        if inv.balance_due <= 0:
            continue
        delta = (inv.due_date - today).days
        stage = None
        if delta == 3 and not inv.reminder_before_sent:
            stage = "before"
            inv.reminder_before_sent = True
        elif delta == 0 and not inv.reminder_on_sent:
            stage = "on"
            inv.reminder_on_sent = True
        elif delta <= -3 and not inv.reminder_after_sent:
            stage = "after"
            inv.reminder_after_sent = True
        else:
            continue

        student = inv.student
        parent = student.primary_parent if student else None
        if not parent:
            continue
        body = (
            f"Dear Parent, {inv.fee_label} of INR {inv.balance_due:,.0f} for {student.full_name} "
            f"(Class {student.class_section}) is due on {inv.due_date.strftime('%d %B %Y')}. "
            f"Pay securely online via your {school_name} portal. - Powered by VidyaSetu"
        )
        _, created = send_whatsapp(
            school_id=school_id,
            to_phone=parent.whatsapp_number,
            body=body,
            template_code="fee_reminder",
            recipient_name=parent.father_name or "Parent",
            dedupe_key=f"fee-rem-{inv.id}-{stage}",
        )
        if created:
            sent_count += 1
    db.session.commit()
    return sent_count


def send_birthday_wishes(school_id: int, today: date = None) -> int:
    today = today or date.today()
    school = db.session.get(School, school_id)
    school_name = school.name if school else "School"
    sent = 0
    for st in Student.query.filter_by(school_id=school_id, status="Active").all():
        if st.dob and st.dob.month == today.month and st.dob.day == today.day:
            parent = st.primary_parent
            if parent:
                _, created = send_whatsapp(
                    school_id,
                    parent.whatsapp_number,
                    f"Happy Birthday to {st.full_name}! Wishing a joyful year ahead from everyone at {school_name}. - Powered by VidyaSetu",
                    template_code="birthday_wish",
                    recipient_name=st.full_name,
                    dedupe_key=f"bday-student-{st.id}-{today.year}",
                )
                if created:
                    sent += 1
    for mem in Staff.query.filter_by(school_id=school_id, status="Active").all():
        if mem.dob and mem.dob.month == today.month and mem.dob.day == today.day and mem.phone:
            _, created = send_whatsapp(
                school_id,
                mem.phone,
                f"Happy Birthday {mem.full_name}! Warm wishes from {school_name}. - Powered by VidyaSetu",
                template_code="birthday_wish",
                recipient_name=mem.full_name,
                dedupe_key=f"bday-staff-{mem.id}-{today.year}",
            )
            if created:
                sent += 1
    return sent


def send_library_and_expiry_reminders(school_id: int, today: date = None) -> int:
    today = today or date.today()
    school = db.session.get(School, school_id)
    school_name = school.name if school else "School"
    sent = 0
    overdue = BookIssue.query.filter(
        BookIssue.school_id == school_id,
        BookIssue.status == "Issued",
        BookIssue.due_date <= today,
    ).all()
    for issue in overdue:
        if issue.student and issue.student.primary_parent:
            _, created = send_whatsapp(
                school_id,
                issue.student.primary_parent.whatsapp_number,
                f"Library Reminder: Book '{issue.book.title}' issued to {issue.student.full_name} was due on {issue.due_date.strftime('%d %b %Y')}. Please return to avoid late fine. - {school_name}",
                template_code="library_due",
                recipient_name=issue.student.full_name,
                dedupe_key=f"lib-due-{issue.id}-{today.isoformat()}",
            )
            if created:
                sent += 1

    soon = today + timedelta(days=15)
    vehicles = Vehicle.query.filter_by(school_id=school_id).all()
    for v in vehicles:
        if (v.insurance_expiry and v.insurance_expiry <= soon) or (v.fitness_expiry and v.fitness_expiry <= soon):
            if school and school.phone:
                _, created = send_whatsapp(
                    school_id,
                    school.phone,
                    f"Transport Alert: Vehicle {v.registration_no} has an upcoming document expiry (Insurance: {v.insurance_expiry}, Fitness: {v.fitness_expiry}).",
                    template_code="vehicle_expiry",
                    recipient_name="Transport Manager",
                    dedupe_key=f"veh-exp-{v.id}-{today.strftime('%Y-%m')}",
                )
                if created:
                    sent += 1
    return sent


def run_all_daily_automations(app):
    with app.app_context():
        for school in School.query.filter_by(is_active=True).all():
            send_daily_absence_alerts(school.id)
            send_fee_due_reminders(school.id)
            send_birthday_wishes(school.id)
            send_library_and_expiry_reminders(school.id)
