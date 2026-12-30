from datetime import datetime
from flask import Blueprint, flash, g, jsonify, redirect, render_template, request, send_file, url_for
from app.core.runtime.extensions import db
from app.models import (
    AttendanceStudent,
    BookIssue,
    Certificate,
    DisciplineRecord,
    Invoice,
    Mark,
    MedicalRecord,
    Parent,
    Role,
    SchoolClass,
    Section,
    Student,
    StudentParent,
    TransportAssignment,
    User,
)
from app.services.system.audit_service import log_audit
from app.services.documents.export_service import generate_excel_bytes
from app.services.messaging.channels import normalize_indian_mobile
from app.services.documents.pdf_service import (
    generate_certificate_pdf,
    generate_generic_table_pdf,
    generate_student_id_card_pdf,
)
from app.core.security.decorators import current_school_id, roles_required

students_bp = Blueprint("students", __name__, url_prefix="/admin/students")


@students_bp.route("/")
@roles_required("school_admin", "vice_principal", "teacher", "accountant", "receptionist")
def index():
    sid = current_school_id()
    class_id = request.args.get("class_id", type=int)
    q = request.args.get("q", "").strip()
    query = Student.query.filter_by(school_id=sid)
    if class_id:
        query = query.filter_by(class_id=class_id)
    if q:
        query = query.filter(
            (Student.first_name.ilike(f"%{q}%"))
            | (Student.last_name.ilike(f"%{q}%"))
            | (Student.roll_number.ilike(f"%{q}%"))
            | (Student.admission_no.ilike(f"%{q}%"))
        )
    students = query.order_by(Student.class_id, Student.roll_number).all()
    classes = SchoolClass.query.filter_by(school_id=sid, is_archived=False).order_by(SchoolClass.numeric_order).all()
    sections = Section.query.filter_by(school_id=sid, is_archived=False).all()
    return render_template(
        "admin/students.html",
        students=students,
        classes=classes,
        sections=sections,
        selected_class_id=class_id,
        q=q,
    )


@students_bp.route("/add", methods=["POST"])
@roles_required("school_admin", "vice_principal", "receptionist")
def add_student():
    sid = current_school_id()
    class_id = request.form.get("class_id", type=int)
    section_id = request.form.get("section_id", type=int)
    sec = Section.query.filter_by(id=section_id, school_id=sid).first() or Section.query.filter_by(school_id=sid, class_id=class_id).first()
    next_roll = request.form.get("roll_number", "").strip() or str(1001 + Student.query.filter_by(school_id=sid).count() + 100)
    adm_no = f"ADM-{datetime.utcnow().year}-{next_roll}"

    st = Student(
        school_id=sid,
        admission_no=adm_no,
        roll_number=next_roll,
        first_name=request.form.get("first_name", "").strip(),
        last_name=request.form.get("last_name", "").strip(),
        gender=request.form.get("gender", "Male"),
        blood_group=request.form.get("blood_group", "").strip(),
        category=request.form.get("category", "General"),
        class_id=sec.class_id,
        section_id=sec.id,
        address=request.form.get("address", "").strip(),
    )
    student_email = (request.form.get("student_email") or "").strip().lower()
    student_pwd = (request.form.get("student_password") or "").strip()
    if student_email and "@" in student_email:
        existing_u = User.query.filter(db.func.lower(User.email) == student_email).first()
        if existing_u:
            existing_u.email_verified = True
            st.user_id = existing_u.id
        else:
            st_role = Role.query.filter_by(school_id=sid, slug="student").first() or Role.query.filter_by(slug="student").first()
            if st_role:
                base_uname = student_email.split("@")[0].lower().replace(".", "_").replace("-", "_")[:24] or f"stu_{next_roll}"
                uname = base_uname
                if User.query.filter(db.func.lower(User.username) == uname).first():
                    uname = f"{base_uname}_{next_roll}"[:30]
                u = User(
                    school_id=sid,
                    role_id=st_role.id,
                    full_name=f"{st.first_name} {st.last_name}".strip() or uname,
                    username=uname,
                    email=student_email,
                    phone=normalize_indian_mobile(request.form.get("parent_whatsapp", "")) or "",
                    email_verified=True,
                )
                u.set_password(student_pwd if len(student_pwd) >= 6 else "student123")
                db.session.add(u)
                db.session.flush()
                st.user_id = u.id

    db.session.add(st)
    db.session.flush()

    p_phone = normalize_indian_mobile(request.form.get("parent_whatsapp", ""))
    if p_phone:
        parent = Parent.query.filter_by(school_id=sid, whatsapp_number=p_phone).first()
        if not parent:
            parent = Parent(
                school_id=sid,
                father_name=request.form.get("father_name", "").strip(),
                primary_mobile=p_phone,
                whatsapp_number=p_phone,
            )
            db.session.add(parent)
            db.session.flush()
        db.session.add(StudentParent(school_id=sid, student_id=st.id, parent_id=parent.id))

    db.session.commit()
    log_audit("CREATE", "Student", st.id, f"Added student {st.full_name} ({st.roll_number})")
    flash(f"Student {st.full_name} added successfully.", "success")
    return redirect(url_for("students.index"))


@students_bp.route("/<int:student_id>")
@roles_required("school_admin", "vice_principal", "teacher", "accountant", "receptionist")
def profile(student_id):
    sid = current_school_id()
    st = Student.query.filter_by(id=student_id, school_id=sid).first_or_404()
    from app.models import FeeStructure, Payment
    invoices = Invoice.query.filter_by(school_id=sid, student_id=st.id).order_by(Invoice.due_date.asc()).all()
    fee_structures = FeeStructure.query.filter_by(school_id=sid, class_id=st.class_id).all() if st.class_id else []
    payments = Payment.query.filter_by(school_id=sid, student_id=st.id).order_by(Payment.created_at.desc()).all()
    total_billed = round(sum(float(i.total_amount or 0) - float(i.discount_amount or 0) + float(i.late_fee or 0) for i in invoices), 2)
    total_paid = round(sum(float(i.paid_amount or 0) for i in invoices), 2)
    total_due = round(max(0.0, total_billed - total_paid), 2)
    att = AttendanceStudent.query.filter_by(school_id=sid, student_id=st.id).order_by(AttendanceStudent.attendance_date.desc()).all()
    att_pct = round(sum(1 for a in att if a.status in ("Present", "Late")) / len(att) * 100, 1) if att else 0.0
    marks = Mark.query.filter_by(school_id=sid, student_id=st.id).all()
    books = BookIssue.query.filter_by(school_id=sid, student_id=st.id).all()
    transport = TransportAssignment.query.filter_by(school_id=sid, student_id=st.id).first()
    medical = MedicalRecord.query.filter_by(school_id=sid, student_id=st.id).all()
    discipline = DisciplineRecord.query.filter_by(school_id=sid, student_id=st.id).all()
    certs = Certificate.query.filter_by(school_id=sid, student_id=st.id).all()
    return render_template(
        "admin/student_profile.html",
        student=st,
        invoices=invoices,
        fee_structures=fee_structures,
        payments=payments,
        total_billed=total_billed,
        total_paid=total_paid,
        total_due=total_due,
        att=att[:20],
        att_pct=att_pct,
        marks=marks,
        books=books,
        transport=transport,
        medical=medical,
        discipline=discipline,
        certs=certs,
    )


@students_bp.route("/<int:student_id>/id-card")
@roles_required("school_admin", "vice_principal", "receptionist")
def id_card_pdf(student_id):
    st = Student.query.filter_by(id=student_id, school_id=current_school_id()).first_or_404()
    buf = generate_student_id_card_pdf(g.school, st)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=f"IDCard_{st.roll_number}.pdf")


@students_bp.route("/<int:student_id>/certificate", methods=["POST"])
@roles_required("school_admin", "vice_principal", "receptionist")
def issue_certificate(student_id):
    sid = current_school_id()
    st = Student.query.filter_by(id=student_id, school_id=sid).first_or_404()
    cert_type = request.form.get("cert_type", "Bonafide")
    remarks = request.form.get("remarks", "").strip()
    serial = f"CERT-{datetime.utcnow().year}-{Certificate.query.filter_by(school_id=sid).count() + 101}"
    cert = Certificate(school_id=sid, serial_no=serial, student_id=st.id, cert_type=cert_type, remarks=remarks)
    db.session.add(cert)
    if cert_type == "Transfer Certificate":
        st.status = "Transferred"
    db.session.commit()
    log_audit("ISSUE_CERT", "Certificate", cert.id, f"{cert_type} ({serial}) for {st.full_name}")
    buf = generate_certificate_pdf(g.school, cert)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=f"{cert_type.replace(' ', '_')}_{st.roll_number}.pdf")


@students_bp.route("/promote", methods=["POST"])
@roles_required("school_admin")
def promote():
    sid = current_school_id()
    from_cid = request.form.get("from_class_id", type=int)
    to_cid = request.form.get("to_class_id", type=int)
    to_sec = Section.query.filter_by(school_id=sid, class_id=to_cid).first()
    if not to_sec:
        flash("Target class has no sections configured.", "danger")
        return redirect(url_for("students.index"))
    students = Student.query.filter_by(school_id=sid, class_id=from_cid, status="Active").all()
    for s in students:
        s.class_id = to_cid
        s.section_id = to_sec.id
    db.session.commit()
    log_audit("PROMOTE", "Student", from_cid, f"Promoted {len(students)} students to class {to_cid}")
    flash(f"Promoted {len(students)} students to the next class.", "success")
    return redirect(url_for("students.index"))


@students_bp.route("/export/<fmt>")
@roles_required("school_admin", "vice_principal", "accountant")
def export_students(fmt):
    sid = current_school_id()
    students = Student.query.filter_by(school_id=sid).order_by(Student.class_id, Student.roll_number).all()
    headers = ["Roll No", "Admission No", "Student Name", "Class", "Gender", "Category", "Parent Mobile", "Status"]
    rows = [
        [
            s.roll_number,
            s.admission_no,
            s.full_name,
            s.class_section,
            s.gender,
            s.category,
            s.primary_parent.whatsapp_number if s.primary_parent else "",
            s.status,
        ]
        for s in students
    ]
    if fmt == "xlsx":
        buf = generate_excel_bytes("Students", headers, rows)
        return send_file(buf, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", as_attachment=True, download_name="VidyaSetu_Students.xlsx")
    buf = generate_generic_table_pdf(g.school, "Student Directory", headers, rows)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name="VidyaSetu_Students.pdf")


@students_bp.route("/<int:student_id>/dpdp-export")
@roles_required("school_admin")
def dpdp_export(student_id):
    sid = current_school_id()
    st = Student.query.filter_by(id=student_id, school_id=sid).first_or_404()
    parent = st.primary_parent
    log_audit("DPDP_EXPORT", "Student", st.id, f"Exported personal data for {st.full_name}")
    return jsonify({
        "student": {
            "admission_no": st.admission_no,
            "roll_number": st.roll_number,
            "full_name": st.full_name,
            "class": st.class_section,
            "dob": st.dob.isoformat() if st.dob else None,
            "address": st.address,
            "status": st.status,
        },
        "parent": {
            "father_name": parent.father_name if parent else "",
            "mother_name": parent.mother_name if parent else "",
            "whatsapp": parent.whatsapp_number if parent else "",
            "email": parent.email if parent else "",
        },
    })
