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
from app.services.messaging.channels import normalize_indian_mobile, send_whatsapp
from app.core.security.decorators import current_school_id, roles_required

admissions_bp = Blueprint("admissions", __name__, url_prefix="/admin/admissions")


@admissions_bp.route("/")
@roles_required("school_admin", "vice_principal", "receptionist")
def index():
    sid = current_school_id()
    enquiries = Enquiry.query.filter_by(school_id=sid).order_by(Enquiry.created_at.desc()).all()
    admissions = Admission.query.filter_by(school_id=sid).order_by(Admission.created_at.desc()).all()
    classes = SchoolClass.query.filter_by(school_id=sid).order_by(SchoolClass.numeric_order).all()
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

    # Resolve class & section
    sc = adm.school_class or SchoolClass.query.filter_by(school_id=sid, name=adm.class_applying).first() or SchoolClass.query.filter_by(school_id=sid).first()
    sec = Section.query.filter_by(school_id=sid, class_id=sc.id).first()

    # Generate roll number & admission number
    next_roll = 1001 + Student.query.filter_by(school_id=sid).count() + 100
    adm_no = f"ADM-{datetime.utcnow().year}-{next_roll}"

    parts = adm.student_name.strip().split(" ", 1)
    first_name = parts[0]
    last_name = parts[1] if len(parts) > 1 else ""

    # Create student user account
    student_role = Role.query.filter_by(slug="student").first()
    st_email = f"student.{next_roll}@vidyasetu.local"
    st_user = User.query.filter_by(email=st_email).first()
    if not st_user and student_role:
        st_user = User(
            school_id=sid,
            role_id=student_role.id,
            full_name=adm.student_name,
            email=st_email,
            phone=adm.parent_whatsapp,
        )
        st_user.set_password("student123")
        db.session.add(st_user)
        db.session.flush()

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

    # Create or link parent account
    parent = Parent.query.filter_by(school_id=sid, whatsapp_number=adm.parent_whatsapp).first()
    if not parent:
        parent_role = Role.query.filter_by(slug="parent").first()
        p_email = adm.parent_email or f"parent.{adm.parent_whatsapp.replace('+', '')}@vidyasetu.local"
        p_user = User.query.filter_by(email=p_email).first()
        if not p_user and parent_role:
            p_user = User(
                school_id=sid,
                role_id=parent_role.id,
                full_name=adm.father_name or adm.mother_name or f"Parent of {adm.student_name}",
                email=p_email,
                phone=adm.parent_whatsapp,
            )
            p_user.set_password("parent123")
            db.session.add(p_user)
            db.session.flush()
        parent = Parent(
            school_id=sid,
            user_id=p_user.id if p_user else None,
            father_name=adm.father_name,
            mother_name=adm.mother_name,
            primary_mobile=adm.parent_whatsapp,
            whatsapp_number=adm.parent_whatsapp,
            email=adm.parent_email,
            address=adm.address,
        )
        db.session.add(parent)
        db.session.flush()

    db.session.add(
        StudentParent(school_id=sid, student_id=student.id, parent_id=parent.id, relationship_type="Parent")
    )

    # Auto-create admission + first fee invoice
    fs = FeeStructure.query.filter_by(school_id=sid, class_id=sc.id).first()
    fee_amount = fs.amount if fs else 2500.0
    inv_no = f"INV-{datetime.utcnow().year}-{Invoice.query.filter_by(school_id=sid).count() + 1001}"
    invoice = Invoice(
        school_id=sid,
        invoice_no=inv_no,
        student_id=student.id,
        fee_label=f"Admission & Tuition Fee ({sc.name})",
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
        f"Congratulations! Admission for {student.full_name} ({student.class_section}) at {g.school.name} is APPROVED. Roll No: {student.roll_number}. Invoice {inv_no} (INR {fee_amount:,.0f}) is ready in your Parent Portal. - Powered by VidyaSetu",
        template_code="admission_welcome",
        recipient_name=parent.father_name or student.full_name,
        dedupe_key=f"adm-welcome-{adm.id}",
    )
    log_audit("APPROVE", "Admission", adm.id, f"Approved {adm.application_no} -> Student Roll {student.roll_number}, Invoice {inv_no}")
    flash(
        f"Admission approved! Created Student {student.full_name} (Roll {student.roll_number}), Parent account, Invoice {inv_no}, and sent WhatsApp welcome message.",
        "success",
    )
    return redirect(url_for("admissions.index"))


@admissions_bp.route("/<int:adm_id>/reject", methods=["POST"])
@roles_required("school_admin", "vice_principal")
def reject(adm_id):
    sid = current_school_id()
    adm = Admission.query.filter_by(id=adm_id, school_id=sid).first_or_404()
    adm.status = "Rejected"
    adm.rejection_reason = request.form.get("reason", "Criteria not met").strip()
    db.session.commit()
    log_audit("REJECT", "Admission", adm.id, f"Rejected {adm.application_no}: {adm.rejection_reason}")
    flash(f"Application {adm.application_no} marked as Rejected.", "warning")
    return redirect(url_for("admissions.index"))
