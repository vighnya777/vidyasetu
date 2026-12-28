from datetime import date, datetime, timedelta
from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from app.core.runtime.extensions import db
from app.models import (
    Admission,
    Enquiry,
    FeeStructure,
    Invoice,
    Parent,
    Role,
    SchoolClass,
    Section,
    Student,
    StudentParent,
    User,
)
from app.services.system.audit_service import log_audit
from app.services.messaging.channels import normalize_indian_mobile, send_email, send_whatsapp
from app.core.security.decorators import current_school_id, roles_required

admissions_bp = Blueprint("admissions", __name__, url_prefix="/admin/admissions")


@admissions_bp.route("/")
@roles_required("school_admin", "vice_principal", "receptionist")
def index():
    sid = current_school_id()
    enquiries = Enquiry.query.filter_by(school_id=sid).order_by(Enquiry.created_at.desc()).all()
    admissions = Admission.query.filter_by(school_id=sid).order_by(Admission.created_at.desc()).all()
    classes = SchoolClass.query.filter_by(school_id=sid, is_archived=False).order_by(SchoolClass.numeric_order).all()
    seat_stats = []
    for c in classes:
        enrolled = Student.query.filter_by(school_id=sid, class_id=c.id, status="Active").count()
        seat_stats.append({
            "class": c,
            "enrolled": enrolled,
            "available": max(0, c.seat_capacity - enrolled),
        })
    return render_template(
        "admin/admissions.html",
        enquiries=enquiries,
        admissions=admissions,
        classes=classes,
        seat_stats=seat_stats,
    )


@admissions_bp.route("/enquiry/add", methods=["POST"])
@roles_required("school_admin", "vice_principal", "receptionist")
def add_enquiry():
    sid = current_school_id()
    phone = normalize_indian_mobile(request.form.get("parent_whatsapp", ""))
    if not phone:
        flash("Enter a valid 10-digit Indian mobile number.", "danger")
        return redirect(url_for("admissions.index"))
    fdate_str = request.form.get("follow_up_date", "").strip()
    fdate = datetime.strptime(fdate_str, "%Y-%m-%d").date() if fdate_str else None
    enq = Enquiry(
        school_id=sid,
        student_name=request.form.get("student_name", "").strip(),
        class_applying=request.form.get("class_applying", "Class 1").strip(),
        parent_name=request.form.get("parent_name", "").strip(),
        parent_whatsapp=phone,
        source=request.form.get("source", "Walk-in"),
        status=request.form.get("status", "New"),
        follow_up_date=fdate,
        notes=request.form.get("notes", "").strip(),
    )
    db.session.add(enq)
    db.session.commit()
    log_audit("CREATE", "Enquiry", enq.id, f"Added enquiry for {enq.student_name}")
    flash("Enquiry recorded in CRM.", "success")
    return redirect(url_for("admissions.index"))


@admissions_bp.route("/enquiry/<int:enq_id>/status", methods=["POST"])
@roles_required("school_admin", "vice_principal", "receptionist")
def update_enquiry_status(enq_id):
    sid = current_school_id()
    enq = Enquiry.query.filter_by(id=enq_id, school_id=sid).first_or_404()
    enq.status = request.form.get("status", enq.status)
    enq.notes = request.form.get("notes", enq.notes)
    db.session.commit()
    log_audit("UPDATE", "Enquiry", enq.id, f"Status updated to {enq.status}")
    flash(f"Enquiry status updated to {enq.status}.", "success")
    return redirect(url_for("admissions.index"))


@admissions_bp.route("/<int:adm_id>/approve", methods=["POST"])
@roles_required("school_admin", "vice_principal")
def approve(adm_id):
    """
    On approve: auto-create Student, Roll Number, Parent account,
    Fee Invoice, and send WhatsApp Welcome Message.
    """
    sid = current_school_id()
    adm = Admission.query.filter_by(id=adm_id, school_id=sid).first_or_404()
    if adm.status == "Approved":
        flash("Admission is already approved.", "info")
        return redirect(url_for("admissions.index"))

    # Resolve class & section (auto-create default section A if class has none)
    sc = adm.school_class or SchoolClass.query.filter_by(school_id=sid, name=adm.class_applying).first() or SchoolClass.query.filter_by(school_id=sid, is_archived=False).first()
    if not sc:
        flash("No active class found to enroll this student. Please create a class first.", "danger")
        return redirect(url_for("admissions.index"))
    sec = Section.query.filter_by(school_id=sid, class_id=sc.id).first()
    if not sec:
        sec = Section(school_id=sid, class_id=sc.id, name="A", room_no="R-101")
        db.session.add(sec)
        db.session.flush()

    # Generate unique roll number & admission number
    next_roll = 1001 + Student.query.filter_by(school_id=sid).count() + 100
    while Student.query.filter_by(school_id=sid, roll_number=str(next_roll)).first():
        next_roll += 1
    adm_no = f"ADM-{datetime.utcnow().year}-{next_roll}"

    parts = adm.student_name.strip().split(" ", 1)
    first_name = parts[0]
    last_name = parts[1] if len(parts) > 1 else ""

    # Link existing registered applicant user (1: adm.user_id, 2: email, 3: normalized phone), else create student user
    student_role = Role.query.filter_by(school_id=sid, slug="student").first() or Role.query.filter_by(slug="student").first()
    st_user = None
    if student_role:
        if adm.user_id:
            candidate = db.session.get(User, adm.user_id)
            if candidate and not Student.query.filter_by(school_id=sid, user_id=candidate.id).first():
                st_user = candidate
        if not st_user and adm.parent_email:
            candidate = User.query.filter(
                db.func.lower(User.email) == adm.parent_email.strip().lower(),
                User.role_id == student_role.id,
            ).first()
            if candidate and not Student.query.filter_by(school_id=sid, user_id=candidate.id).first():
                st_user = candidate
        if not st_user and adm.parent_whatsapp:
            raw_ph = adm.parent_whatsapp.strip()
            digits10 = "".join(ch for ch in raw_ph if ch.isdigit())[-10:]
            phone_cands = [raw_ph]
            if digits10:
                phone_cands.extend([digits10, f"+91{digits10}"])
            candidate = User.query.filter(
                User.phone.in_(list(dict.fromkeys(phone_cands))),
                User.role_id == student_role.id,
            ).first()
            if candidate and not Student.query.filter_by(school_id=sid, user_id=candidate.id).first():
                st_user = candidate
        if st_user:
            if st_user.role_slug not in ("super_admin", "school_admin", "teacher"):
                st_user.role_id = student_role.id
            st_user.is_active = True
            st_user.full_name = adm.student_name
            st_user.email_verified = True
            if not st_user.phone and adm.parent_whatsapp:
                st_user.phone = adm.parent_whatsapp
            adm.user_id = st_user.id
        else:
            st_email = f"student.{next_roll}@vidyasetu.local"
            st_user = User.query.filter_by(email=st_email).first()
            if not st_user:
                st_user = User(
                    school_id=sid,
                    role_id=student_role.id,
                    full_name=adm.student_name,
                    email=st_email,
                    phone=adm.parent_whatsapp,
                    email_verified=True,
                )
                st_user.set_password("student123")
                db.session.add(st_user)
                db.session.flush()
            adm.user_id = st_user.id

    student = Student(
        school_id=sid,
        user_id=st_user.id if st_user else None,
        admission_no=adm_no,
        roll_number=str(next_roll),
        first_name=first_name,
        last_name=last_name,
        gender=adm.gender or "Male",
        dob=adm.dob,
        class_id=sc.id,
        section_id=sec.id,
        address=adm.address,
        previous_school=adm.previous_school,
        status="Active",
    )
    db.session.add(student)
    db.session.flush()

    # Auto-create admission + first fee invoice
    fs = FeeStructure.query.filter_by(school_id=sid, class_id=sc.id).first()
    fee_amount = fs.amount if fs else 2500.0
    inv_no = f"INV-{datetime.utcnow().year}-{Invoice.query.filter_by(school_id=sid).count() + 1001}"
    invoice = Invoice(
        school_id=sid,
        invoice_no=inv_no,
        student_id=student.id,
        fee_label=f"Admission & Tuition Fee ({student.class_section})",
        total_amount=fee_amount,
        due_date=date.today() + timedelta(days=10),
        status="Due",
    )
    db.session.add(invoice)

    adm.status = "Approved"
    adm.documents_verified = True
    adm.approved_student_id = student.id
    db.session.commit()

    send_whatsapp(
        sid,
        adm.parent_whatsapp,
        f"Congratulations! Admission for {student.full_name} ({student.class_section}) at {g.school.name} is APPROVED. Roll No: {student.roll_number}. Invoice {inv_no} (INR {fee_amount:,.0f}) is ready in your Student Portal. - Powered by VidyaSetu",
        template_code="admission_welcome",
        recipient_name=student.full_name,
        dedupe_key=f"adm-welcome-{adm.id}",
    )

    notify_emails = []
    if adm.parent_email and "@" in adm.parent_email:
        notify_emails.append(adm.parent_email.strip().lower())
    if st_user and st_user.email and "@" in st_user.email and not st_user.email.endswith(".local"):
        if st_user.email.strip().lower() not in notify_emails:
            notify_emails.append(st_user.email.strip().lower())

    for recipient_email in notify_emails:
        send_email(
            school_id=sid,
            to_email=recipient_email,
            subject=f"Admission Approved — {student.full_name} ({adm.application_no}) | {g.school.name}",
            body=(
                f"Congratulations! Your admission application ({adm.application_no}) for {student.full_name} "
                f"at {g.school.name} has been APPROVED.\n\n"
                f"Assigned Class & Section: {student.class_section}\n"
                f"Admission Number: {student.admission_no}\n"
                f"Roll Number: {student.roll_number}\n"
                f"Fee Invoice: {inv_no} (INR {fee_amount:,.0f})\n\n"
                f"Your full Enrolled Student Portal is now active — sign in to access your timetable, study materials, homework, and scheduled exams."
            ),
            template_code="admission_approved",
            recipient_name=student.full_name,
            dedupe_key=f"adm-approved-email-{adm.id}-{recipient_email}",
        )

    log_audit("APPROVE", "Admission", adm.id, f"Approved {adm.application_no} -> Student Roll {student.roll_number}, Invoice {inv_no}")
    flash(
        f"Admission approved! Created Student {student.full_name} (Roll {student.roll_number}), Invoice {inv_no}, and sent Approval Email & WhatsApp notification.",
        "success",
    )
    return redirect(url_for("admissions.index"))


@admissions_bp.route("/<int:adm_id>/reject", methods=["POST"])
@roles_required("school_admin", "vice_principal")
def reject(adm_id):
    sid = current_school_id()
    adm = Admission.query.filter_by(id=adm_id, school_id=sid).first_or_404()
    adm.status = "Rejected"
    adm.rejection_reason = request.form.get("reason", "Criteria not met").strip() or "Criteria not met"
    db.session.commit()

    notify_email = (adm.parent_email or "").strip().lower()
    if not notify_email and adm.parent_whatsapp:
        linked_u = User.query.filter_by(phone=adm.parent_whatsapp).first()
        if linked_u and linked_u.email and "@" in linked_u.email and not linked_u.email.endswith(".local"):
            notify_email = linked_u.email.strip().lower()

    if notify_email and "@" in notify_email:
        send_email(
            school_id=sid,
            to_email=notify_email,
            subject=f"Admission Application Update — {adm.student_name} ({adm.application_no}) | {g.school.name}",
            body=(
                f"We regret to inform you that your admission application ({adm.application_no}) for {adm.student_name} "
                f"({adm.class_applying}) at {g.school.name} could not be approved at this time.\n\n"
                f"Status: Rejected\n"
                f"Remarks / Reason: {adm.rejection_reason}\n\n"
                f"For clarification or re-application guidance, please contact the {g.school.name} Admissions Desk."
            ),
            template_code="admission_rejected",
            recipient_name=adm.father_name or adm.student_name,
            dedupe_key=f"adm-rejected-email-{adm.id}-{notify_email}",
        )

    log_audit("REJECT", "Admission", adm.id, f"Rejected {adm.application_no}: {adm.rejection_reason}")
    flash(f"Application {adm.application_no} marked as Rejected and notification email sent.", "warning")
    return redirect(url_for("admissions.index"))
