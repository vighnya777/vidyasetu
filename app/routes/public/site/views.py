from flask_login import current_user
import os
from datetime import datetime, date
from flask import (
    Blueprint,
    flash,
    g,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
    Response,
    current_app,
)
from werkzeug.utils import secure_filename
from app.core.runtime.extensions import db
from app.core.runtime.toggles import get_feature_toggles
from app.models import (
    Admission,
    AlumniRegistration,
    CareerApplication,
    CmsPage,
    Document,
    Enquiry,
    Event,
    Invoice,
    Mark,
    Notice,
    Receipt,
    ReportCard,
    SchoolClass,
    Staff,
    Student,
)
from app.services.messaging.channels import normalize_indian_mobile, send_whatsapp
from app.services.messaging.otp_service import request_otp, verify_otp, is_mock_otp_mode
from app.services.billing.payments import record_payment_and_receipt
from app.services.documents.pdf_service import generate_fee_receipt_pdf, generate_report_card_pdf

public_bp = Blueprint("public", __name__)


def _allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in current_app.config["ALLOWED_EXTENSIONS"]


@public_bp.route("/")
def home():
    school = g.school
    classes = SchoolClass.query.filter_by(school_id=school.id).order_by(SchoolClass.numeric_order).all()
    notices = Notice.query.filter_by(school_id=school.id, is_public=True).order_by(Notice.created_at.desc()).limit(4).all()
    events = Event.query.filter_by(school_id=school.id, is_public=True).order_by(Event.event_date.asc()).limit(4).all()
    toppers = (
        ReportCard.query.filter_by(school_id=school.id)
        .order_by(ReportCard.percentage.desc())
        .limit(3)
        .all()
    )
    return render_template(
        "public/home.html",
        classes=classes,
        notices=notices,
        events=events,
        toppers=toppers,
    )


@public_bp.route("/quick-enquiry", methods=["POST"])
def quick_enquiry():
    school = g.school
    student_name = request.form.get("student_name", "").strip()
    class_applying = request.form.get("class_applying", "").strip()
    parent_whatsapp = normalize_indian_mobile(request.form.get("parent_whatsapp", ""))
    if not student_name or not class_applying or not parent_whatsapp:
        flash("Please enter Student Name, Class, and a valid 10-digit WhatsApp number.", "danger")
        return redirect(url_for("public.home"))

    enq = Enquiry(
        school_id=school.id,
        student_name=student_name,
        class_applying=class_applying,
        parent_whatsapp=parent_whatsapp,
        source="Website",
        status="New",
    )
    db.session.add(enq)
    db.session.commit()

    send_whatsapp(
        school.id,
        parent_whatsapp,
        f"Thank you for enquiring about admission for {student_name} ({class_applying}) at {school.name}. Our admissions desk will contact you shortly. - Powered by VidyaSetu",
        template_code="enquiry_confirmation",
        recipient_name=student_name,
    )
    if school.phone:
        send_whatsapp(
            school.id,
            school.phone,
            f"New Website Admission Enquiry: {student_name} for {class_applying}. Parent WhatsApp: {parent_whatsapp}.",
            template_code="office_enquiry_alert",
            recipient_name="Admissions Office",
        )
    flash(
        f"Enquiry submitted for {student_name}! WhatsApp confirmation has been logged (Mock Mode preview available in Admin Message Logs).",
        "success",
    )
    return redirect(url_for("public.home"))


@public_bp.route("/page/<slug>")
def cms_page(slug):
    school = g.school
    page = CmsPage.query.filter_by(school_id=school.id, slug=slug).first()
    faculty = Staff.query.filter_by(school_id=school.id, status="Active").all() if slug == "faculty" else []
    events = Event.query.filter_by(school_id=school.id, is_public=True).order_by(Event.event_date.asc()).all() if slug == "events" else []
    return render_template("public/page.html", page=page, slug=slug, faculty=faculty, events=events)


@public_bp.route("/admissions/apply", methods=["GET", "POST"])
def admission_apply():
    if not current_user.is_authenticated:
        flash("Please sign in or create a student account first to open the Online Admission Portal.", "info")
        return redirect(url_for("auth.login", next=url_for("public.admission_apply")))
    school = g.school
    if not get_feature_toggles(school.id).get("enable_admissions", True):
        flash("Online admissions are currently closed by the school administration.", "warning")
        return redirect(url_for("public.home"))
    classes = SchoolClass.query.filter_by(school_id=school.id).order_by(SchoolClass.numeric_order).all()
    if request.method == "POST":
        student_name = request.form.get("student_name", "").strip()
        class_id = request.form.get("class_id", type=int)
        sc = db.session.get(SchoolClass, class_id) if class_id else None
        class_applying = sc.name if sc else request.form.get("class_applying", "Class 1")
        parent_whatsapp = normalize_indian_mobile(request.form.get("parent_whatsapp", ""))
        if not student_name or not parent_whatsapp:
            flash("Please provide Student Name and a valid 10-digit Parent WhatsApp number.", "danger")
            return redirect(url_for("public.admission_apply"))

        dob_str = request.form.get("dob", "").strip()
        dob_val = None
        if dob_str:
            try:
                dob_val = datetime.strptime(dob_str, "%Y-%m-%d").date()
            except ValueError:
                flash("Please enter a valid Date of Birth (YYYY-MM-DD).", "danger")
                return redirect(url_for("public.admission_apply"))

        seq = Admission.query.count() + 141
        app_no = f"VS-{datetime.utcnow().year}-{seq:04d}"
        while Admission.query.filter_by(application_no=app_no).first():
            seq += 1
            app_no = f"VS-{datetime.utcnow().year}-{seq:04d}"

        adm = Admission(
            school_id=school.id,
            application_no=app_no,
            student_name=student_name,
            gender=request.form.get("gender", "Male"),
            dob=dob_val,
            class_id=sc.id if sc else None,
            class_applying=class_applying,
            father_name=request.form.get("father_name", "").strip(),
            mother_name=request.form.get("mother_name", "").strip(),
            parent_whatsapp=parent_whatsapp,
            parent_email=request.form.get("parent_email", "").strip(),
            address=request.form.get("address", "").strip(),
            previous_school=request.form.get("previous_school", "").strip(),
            consent_accepted=bool(request.form.get("consent")),
            status="Pending",
        )
        db.session.add(adm)
        db.session.commit()

        # Optional document upload
        file = request.files.get("document")
        if file and file.filename and not _allowed_file(file.filename):
            flash("Document skipped: only PDF, JPG, and PNG files are allowed.", "warning")
        elif file and file.filename and _allowed_file(file.filename):
            os.makedirs(current_app.config["UPLOAD_FOLDER"], exist_ok=True)
            fname = secure_filename(f"{app_no}_{file.filename}")
            fpath = os.path.join(current_app.config["UPLOAD_FOLDER"], fname)
            file.save(fpath)
            db.session.add(
                Document(
                    school_id=school.id,
                    entity_type="admission",
                    entity_id=adm.id,
                    doc_type="Admission Document",
                    file_name=fname,
                    file_path=fpath,
                )
            )
            db.session.commit()

        send_whatsapp(
            school.id,
            parent_whatsapp,
            f"Admission Application Received! Application No: {app_no} for {student_name} ({class_applying}) at {school.name}. Track status online anytime. - Powered by VidyaSetu",
            template_code="admission_confirmation",
            recipient_name=adm.father_name or student_name,
            dedupe_key=f"adm-confirm-{app_no}",
        )
        flash(f"Application submitted successfully! Your Application Number is {app_no}.", "success")
        return render_template("public/admission_apply.html", classes=classes, created_admission=adm)

    return render_template("public/admission_apply.html", classes=classes, created_admission=None)


@public_bp.route("/admissions/status", methods=["GET", "POST"])
def admission_status():
    school = g.school
    admission = None
    otp_preview = None
    step = "request"
    app_no = request.values.get("application_no", "").strip()
    phone = request.values.get("phone", "").strip()

    if request.method == "POST":
        action = request.form.get("action")
        if action == "send_otp":
            adm = Admission.query.filter_by(school_id=school.id, application_no=app_no).first()
            norm = normalize_indian_mobile(phone)
            if not adm or adm.parent_whatsapp != norm:
                flash("Application Number and registered Parent WhatsApp number do not match.", "danger")
            else:
                otp, err = request_otp(school.id, norm, "admission_status")
                if err:
                    flash(err, "danger")
                else:
                    step = "verify"
                    if is_mock_otp_mode():
                        flash(f"Verification OTP generated (Demo OTP: {otp.code}).", "info")
                    flash("OTP sent to your registered WhatsApp number.", "info")
        elif action == "verify_otp":
            code = request.form.get("otp_code", "").strip()
            ok, msg = verify_otp(phone, "admission_status", code)
            if not ok:
                flash(msg, "danger")
                step = "verify"
            else:
                admission = Admission.query.filter_by(school_id=school.id, application_no=app_no).first()
                step = "result"

    return render_template(
        "public/admission_status.html",
        step=step,
        app_no=app_no,
        phone=phone,
        otp_preview=otp_preview,
        admission=admission,
    )


@public_bp.route("/pay-fees", methods=["GET", "POST"])
def pay_fees():
    school = g.school
    step = "request"
    otp_preview = None
    student = None
    invoices = []
    roll_no = request.values.get("roll_number", "").strip()
    phone = request.values.get("phone", "").strip()

    if request.method == "POST":
        action = request.form.get("action")
        if action == "send_otp":
            st = Student.query.filter_by(school_id=school.id, roll_number=roll_no).first()
            norm = normalize_indian_mobile(phone)
            parent = st.primary_parent if st else None
            if not st or not parent or parent.whatsapp_number != norm:
                flash("Roll Number and registered Parent Mobile do not match.", "danger")
            else:
                otp, err = request_otp(school.id, norm, "fee_payment")
                if err:
                    flash(err, "danger")
                else:
                    step = "verify"
                    if is_mock_otp_mode():
                        flash(f"Verification OTP generated (Demo OTP: {otp.code}).", "info")
                    flash("OTP sent to parent mobile.", "info")
        elif action == "verify_otp":
            code = request.form.get("otp_code", "").strip()
            ok, msg = verify_otp(phone, "fee_payment", code)
            if not ok:
                flash(msg, "danger")
                step = "verify"
            else:
                st = Student.query.filter_by(school_id=school.id, roll_number=roll_no).first()
                if st:
                    session["verified_fee_student_id"] = st.id
                    student = st
                    invoices = Invoice.query.filter_by(school_id=school.id, student_id=st.id).order_by(Invoice.due_date.asc()).all()
                    step = "invoices"
        elif action == "pay_now":
            inv_id = request.form.get("invoice_id", type=int)
            mode = request.form.get("mode", "UPI")
            verified_sid = session.get("verified_fee_student_id")
            inv = Invoice.query.filter_by(id=inv_id, school_id=school.id, student_id=verified_sid).first()
            if not inv or inv.balance_due <= 0:
                flash("Invoice not found or already paid.", "warning")
            else:
                _, receipt, _ = record_payment_and_receipt(
                    inv, inv.balance_due, mode=mode, gateway="Mock"
                )
                session["last_receipt_no"] = receipt.receipt_no
                return redirect(url_for("public.payment_success", receipt_no=receipt.receipt_no))

    return render_template(
        "public/fee_pay.html",
        step=step,
        roll_no=roll_no,
        phone=phone,
        otp_preview=otp_preview,
        student=student,
        invoices=invoices,
    )


def _can_access_student_record(student_id):
    from flask_login import current_user
    from app.models import Parent
    if current_user.is_authenticated:
        if current_user.role_slug in ("super_admin", "school_admin", "vice_principal", "accountant", "teacher"):
            return True
        if current_user.role_slug == "student":
            st = Student.query.filter_by(school_id=g.school.id, user_id=current_user.id).first()
            return bool(st and st.id == student_id)
        if current_user.role_slug == "parent":
            parent = Parent.query.filter_by(school_id=g.school.id, user_id=current_user.id).first()
            return bool(parent and any(s.id == student_id for s in parent.students))
    return False


@public_bp.route("/payment/success/<receipt_no>")
def payment_success(receipt_no):
    receipt = Receipt.query.filter_by(school_id=g.school.id, receipt_no=receipt_no).first_or_404()
    allowed = (
        session.get("last_receipt_no") == receipt.receipt_no
        or session.get("verified_fee_student_id") == receipt.student_id
        or _can_access_student_record(receipt.student_id)
    )
    if not allowed:
        flash("Please verify your Parent Mobile OTP to view this receipt.", "warning")
        return redirect(url_for("public.pay_fees"))
    return render_template("public/payment_success.html", receipt=receipt)


@public_bp.route("/receipt/<receipt_no>/pdf")
def download_receipt_pdf(receipt_no):
    receipt = Receipt.query.filter_by(school_id=g.school.id, receipt_no=receipt_no).first_or_404()
    allowed = (
        session.get("last_receipt_no") == receipt.receipt_no
        or session.get("verified_fee_student_id") == receipt.student_id
        or _can_access_student_record(receipt.student_id)
    )
    if not allowed:
        flash("Please verify your Parent Mobile OTP to download this receipt.", "warning")
        return redirect(url_for("public.pay_fees"))
    pdf_buf = generate_fee_receipt_pdf(g.school, receipt)
    return send_file(
        pdf_buf,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"Receipt_{receipt.receipt_no}.pdf",
    )


@public_bp.route("/results", methods=["GET", "POST"])
def results():
    """Never show result on roll number alone; require parent mobile OTP."""
    school = g.school
    step = "request"
    otp_preview = None
    student = None
    report_cards = []
    selected_card = None
    marks = []
    roll_no = request.values.get("roll_number", "").strip()
    phone = request.values.get("phone", "").strip()

    if request.method == "POST":
        action = request.form.get("action")
        if action == "send_otp":
            st = Student.query.filter_by(school_id=school.id, roll_number=roll_no).first()
            norm = normalize_indian_mobile(phone)
            parent = st.primary_parent if st else None
            if not st or not parent or parent.whatsapp_number != norm:
                flash("Roll Number and registered Parent Mobile do not match.", "danger")
            else:
                otp, err = request_otp(school.id, norm, "result_view")
                if err:
                    flash(err, "danger")
                else:
                    step = "verify"
                    if is_mock_otp_mode():
                        flash(f"Verification OTP generated (Demo OTP: {otp.code}).", "info")
                    flash("OTP sent to parent mobile for result verification.", "info")
        elif action == "verify_otp":
            code = request.form.get("otp_code", "").strip()
            ok, msg = verify_otp(phone, "result_view", code)
            if not ok:
                flash(msg, "danger")
                step = "verify"
            else:
                st = Student.query.filter_by(school_id=school.id, roll_number=roll_no).first()
                if st:
                    session["verified_result_student_id"] = st.id
                    student = st
                    report_cards = [
                        rc
                        for rc in ReportCard.query.filter_by(school_id=school.id, student_id=st.id).all()
                        if rc.exam and rc.exam.is_published
                    ]
                    if report_cards:
                        selected_card = report_cards[0]
                        marks = Mark.query.filter_by(
                            school_id=school.id,
                            exam_id=selected_card.exam_id,
                            student_id=st.id,
                        ).all()
                    step = "result"

    return render_template(
        "public/results.html",
        step=step,
        roll_no=roll_no,
        phone=phone,
        otp_preview=otp_preview,
        student=student,
        report_cards=report_cards,
        selected_card=selected_card,
        marks=marks,
    )


@public_bp.route("/results/<int:rc_id>/pdf")
def download_result_pdf(rc_id):
    rc = ReportCard.query.filter_by(id=rc_id, school_id=g.school.id).first_or_404()
    verified_sid = session.get("verified_result_student_id")
    allowed = (verified_sid == rc.student_id) or _can_access_student_record(rc.student_id)
    if not allowed:
        flash("Please verify your Parent Mobile OTP to download this report card.", "warning")
        return redirect(url_for("public.results"))
    marks = Mark.query.filter_by(school_id=g.school.id, exam_id=rc.exam_id, student_id=rc.student_id).all()
    pdf_buf = generate_report_card_pdf(g.school, rc, marks)
    return send_file(
        pdf_buf,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"ReportCard_{rc.student.roll_number}_{rc.exam.name.replace(' ', '_')}.pdf",
    )


@public_bp.route("/notices")
def notices():
    school = g.school
    items = Notice.query.filter_by(school_id=school.id, is_public=True).order_by(Notice.created_at.desc()).all()
    events = Event.query.filter_by(school_id=school.id, is_public=True).order_by(Event.event_date.asc()).all()
    return render_template("public/notices.html", notices=items, events=events)


@public_bp.route("/contact", methods=["GET", "POST"])
def contact():
    school = g.school
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        phone = normalize_indian_mobile(request.form.get("phone", ""))
        message = request.form.get("message", "").strip()
        if name and phone:
            db.session.add(
                Enquiry(
                    school_id=school.id,
                    student_name=name,
                    class_applying="General Contact",
                    parent_name=name,
                    parent_whatsapp=phone,
                    email=request.form.get("email", "").strip(),
                    source="Website",
                    notes=message,
                )
            )
            db.session.commit()
            if school.phone:
                send_whatsapp(
                    school.id,
                    school.phone,
                    f"Website Contact Message from {name} ({phone}): {message}",
                    template_code="contact_alert",
                    recipient_name="School Office",
                )
            flash("Thank you! Your message has been sent to the school office.", "success")
        else:
            flash("Please enter your name and a valid 10-digit mobile number.", "danger")
        return redirect(url_for("public.contact"))
    return render_template("public/contact.html")


@public_bp.route("/careers", methods=["GET", "POST"])
def careers():
    school = g.school
    if request.method == "POST":
        app_obj = CareerApplication(
            school_id=school.id,
            applicant_name=request.form.get("applicant_name", "").strip(),
            role_applied=request.form.get("role_applied", "Teacher").strip(),
            phone=request.form.get("phone", "").strip(),
            email=request.form.get("email", "").strip(),
            qualification=request.form.get("qualification", "").strip(),
            experience_years=request.form.get("experience_years", "").strip(),
        )
        db.session.add(app_obj)
        db.session.commit()
        flash("Your job application has been submitted. Our HR team will contact you.", "success")
        return redirect(url_for("public.careers"))
    return render_template("public/careers.html")


@public_bp.route("/alumni", methods=["GET", "POST"])
def alumni():
    school = g.school
    if request.method == "POST":
        al = AlumniRegistration(
            school_id=school.id,
            full_name=request.form.get("full_name", "").strip(),
            batch_year=request.form.get("batch_year", "").strip(),
            phone=request.form.get("phone", "").strip(),
            email=request.form.get("email", "").strip(),
            current_profession=request.form.get("current_profession", "").strip(),
            message=request.form.get("message", "").strip(),
        )
        db.session.add(al)
        db.session.commit()
        flash("Welcome back! You have been registered in the school alumni network.", "success")
        return redirect(url_for("public.alumni"))
    alumni_list = AlumniRegistration.query.filter_by(school_id=school.id).order_by(AlumniRegistration.created_at.desc()).limit(10).all()
    return render_template("public/alumni.html", alumni_list=alumni_list)


@public_bp.route("/sitemap.xml")
def sitemap():
    base = request.url_root.rstrip("/")
    urls = ["/", "/admissions/apply", "/admissions/status", "/pay-fees", "/results", "/notices", "/contact", "/careers", "/alumni", "/page/about", "/page/facilities", "/page/faculty"]
    xml = ['<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for u in urls:
        xml.append(f"<url><loc>{base}{u}</loc><lastmod>{date.today().isoformat()}</lastmod></url>")
    xml.append("</urlset>")
    return Response("".join(xml), mimetype="application/xml")
