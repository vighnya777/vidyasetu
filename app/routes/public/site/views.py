from sqlalchemy import func, or_
from flask_login import current_user
import os
from datetime import datetime, date
from flask import (
    Blueprint,
    flash,
    jsonify,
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
from app.core.runtime.extensions import csrf, db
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
from app.services.messaging.otp_service import request_email_otp, verify_email_otp
from app.models import UPIPaymentOrder
from app.services.billing.payments import is_receipt_verified, record_payment_and_receipt
from app.services.billing.upi_gateway import (
    check_upi_order_status,
    UPIGatewayOfflineError,
    create_upi_order,
    find_duplicate_utr,
    generate_upi_qr_data_uri,
    settle_upi_order,
    log_upi_webhook_event,
    submit_utr_to_gateway,
    verify_upi_webhook_signature,
)
from app.services.documents.pdf_service import generate_fee_receipt_pdf, generate_report_card_pdf

public_bp = Blueprint("public", __name__)


def _allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in current_app.config["ALLOWED_EXTENSIONS"]


@public_bp.route("/")
def home():
    school = g.school
    classes = SchoolClass.query.filter_by(school_id=school.id).order_by(SchoolClass.numeric_order).all()
    notices = Notice.query.filter(Notice.school_id == school.id, Notice.is_public == True, (Notice.status == "Published") | (Notice.status.is_(None)), Notice.audience != "Test (Admin/QA Only)").order_by(Notice.created_at.desc()).limit(4).all()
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
    parent_whatsapp = normalize_indian_mobile(request.form.get("student_whatsapp") or request.form.get("parent_whatsapp", ""))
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
            f"New Website Admission Enquiry: {student_name} for {class_applying}. Student WhatsApp: {parent_whatsapp}.",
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


@public_bp.route("/terms-and-conditions")
@public_bp.route("/terms")
def terms():
    return render_template("public/terms.html", updated_label="December 2026")


@public_bp.route("/privacy-policy")
@public_bp.route("/privacy")
def privacy():
    return render_template("public/privacy.html", updated_label="December 2026")


@public_bp.route("/forgot-password")
@public_bp.route("/forgot-password/")
def forgot_password_redirect():
    return redirect(url_for("auth.forgot_password"))


@public_bp.route("/admission")
@public_bp.route("/admission/")
@public_bp.route("/admissions")
@public_bp.route("/admissions/")
def admission_redirect():
    return redirect(url_for("public.admission_apply"))


def _find_pending_admission(school_id: int, user_id=None, emails=(), phones=()):
    conds = []
    if user_id:
        conds.append(Admission.user_id == user_id)
    clean_emails = {e.strip().lower() for e in emails if e and "@" in e}
    clean_phones = {normalize_indian_mobile(p) for p in phones if p}
    clean_phones.discard("")
    for em in clean_emails:
        conds.append(func.lower(Admission.parent_email) == em)
    for ph in clean_phones:
        conds.append(Admission.parent_whatsapp == ph)
        if len(ph) >= 10:
            conds.append(Admission.parent_whatsapp == ph[-10:])
    if not conds:
        return None
    return (
        Admission.query.filter(
            Admission.school_id == school_id,
            Admission.status.in_(["Pending", "Waitlisted"]),
            or_(*conds),
        )
        .order_by(Admission.created_at.desc())
        .first()
    )


_ADMISSION_FIELD_LABELS = {
    "student_name": "Student Full Name",
    "class_id": "Class / Program Applying For",
    "dob": "Date of Birth",
    "parent_whatsapp": "Student Mobile / WhatsApp",
    "parent_email": "Student Email Address",
    "emergency_contact": "Emergency Contact",
    "address": "Residential Address",
    "document": "Supporting Document",
    "consent": "DPDP Consent",
}


@public_bp.route("/admissions/apply", methods=["GET", "POST"])
def admission_apply():
    if not current_user.is_authenticated:
        flash("Please sign in or create a student account first to open the Online Admission Portal.", "info")
        return redirect(url_for("auth.login", next=url_for("public.admission_apply")))
    school = g.school
    if current_user.role_slug == "student" and Student.query.with_entities(Student.id).filter_by(school_id=school.id, user_id=current_user.id).first():
        flash("Your admission is already confirmed! Welcome to your Student Portal.", "info")
        return redirect(url_for("portals.student_dashboard"))
    if not get_feature_toggles(school.id).get("enable_admissions", True):
        flash("Online admissions are currently closed by the college administration.", "warning")
        return redirect(url_for("public.home"))
    classes = (
        SchoolClass.query.filter_by(school_id=school.id, is_archived=False)
        .order_by(SchoolClass.numeric_order, SchoolClass.name)
        .all()
    )

    user_pending = _find_pending_admission(
        school.id,
        user_id=current_user.id,
        emails=[current_user.email or ""],
        phones=[current_user.phone or ""],
    )
    if request.method == "GET" and user_pending:
        return render_template(
            "public/admission_apply.html",
            classes=classes,
            created_admission=None,
            existing_pending=user_pending,
            form_data={},
            field_errors={},
            field_labels=_ADMISSION_FIELD_LABELS,
        )

    default_form = {
        "student_name": "" if (not current_user.full_name or current_user.full_name == current_user.username) else current_user.full_name,
        "class_id": str(classes[0].id) if classes else "",
        "gender": "Male",
        "dob": "",
        "parent_whatsapp": (current_user.phone or "").replace("+91", ""),
        "parent_email": current_user.email or "",
        "emergency_contact": "",
        "previous_school": "",
        "address": "",
        "consent": False,
    }

    if request.method == "POST":
        form_data = {
            "student_name": request.form.get("student_name", "").strip(),
            "class_id": request.form.get("class_id", "").strip(),
            "gender": request.form.get("gender", "Male").strip(),
            "dob": request.form.get("dob", "").strip(),
            "parent_whatsapp": request.form.get("parent_whatsapp", "").strip(),
            "parent_email": request.form.get("parent_email", "").strip(),
            "emergency_contact": request.form.get("emergency_contact", "").strip(),
            "previous_school": request.form.get("previous_school", "").strip(),
            "address": request.form.get("address", "").strip(),
            "consent": bool(request.form.get("consent")),
        }
        field_errors = {}

        student_name = form_data["student_name"]
        if not student_name or len(student_name) < 3 or any(ch.isdigit() for ch in student_name):
            field_errors["student_name"] = "Enter a valid Student Full Name (at least 3 letters, no numbers)."

        class_id = request.form.get("class_id", type=int)
        valid_class_map = {c.id: c for c in classes}
        sc = valid_class_map.get(class_id) if class_id else None
        if classes and not sc:
            field_errors["class_id"] = "Please select a valid active Class / Program."
        class_applying = sc.name if sc else (request.form.get("class_applying", "").strip() or "FY (First Year)")

        parent_whatsapp = normalize_indian_mobile(form_data["parent_whatsapp"])
        if not parent_whatsapp:
            field_errors["parent_whatsapp"] = "Enter a valid 10-digit Indian mobile number starting with 6–9."

        parent_email = form_data["parent_email"] or (current_user.email or "")
        if parent_email and ("@" not in parent_email or "." not in parent_email.split("@")[-1]):
            field_errors["parent_email"] = "Enter a valid email address (e.g. student@example.com)."

        if len(form_data["emergency_contact"]) > 150:
            field_errors["emergency_contact"] = "Emergency contact must be 150 characters or fewer."

        dob_val = None
        if form_data["dob"]:
            try:
                dob_val = datetime.strptime(form_data["dob"], "%Y-%m-%d").date()
                if dob_val > datetime.utcnow().date():
                    field_errors["dob"] = "Date of birth cannot be in the future."
            except ValueError:
                field_errors["dob"] = "Please enter a valid Date of Birth (YYYY-MM-DD)."

        if form_data["address"] and len(form_data["address"]) < 5:
            field_errors["address"] = "Please enter a complete residential address (at least 5 characters)."

        if not form_data["consent"]:
            field_errors["consent"] = "Please accept the DPDP consent checkbox before submitting."

        file = request.files.get("document")
        if file and file.filename:
            if not _allowed_file(file.filename):
                field_errors["document"] = "Unsupported file format. Upload PDF, JPG, or PNG only."

        if field_errors:
            bad_names = ", ".join(_ADMISSION_FIELD_LABELS.get(k, k) for k in field_errors.keys())
            flash(f"Please fix the highlighted fields before submitting: {bad_names}.", "danger")
            return render_template(
                "public/admission_apply.html",
                classes=classes,
                created_admission=None,
                existing_pending=None,
                form_data=form_data,
                field_errors=field_errors,
                field_labels=_ADMISSION_FIELD_LABELS,
            ), 400

        existing_pending = _find_pending_admission(
            school.id,
            user_id=current_user.id,
            emails=[current_user.email or "", parent_email],
            phones=[current_user.phone or "", parent_whatsapp],
        )
        if existing_pending:
            flash(
                f"You already have a {existing_pending.status.lower()} admission application ({existing_pending.application_no}). You can submit another request only after it is approved or rejected.",
                "warning",
            )
            return render_template(
                "public/admission_apply.html",
                classes=classes,
                created_admission=None,
                existing_pending=existing_pending,
                form_data=form_data,
                field_errors={},
                field_labels=_ADMISSION_FIELD_LABELS,
            ), 409

        max_id = db.session.query(func.max(Admission.id)).scalar() or 0
        seq = max_id + 141
        app_no = f"VS-{datetime.utcnow().year}-{seq:04d}"
        while Admission.query.with_entities(Admission.id).filter_by(application_no=app_no).first():
            seq += 1
            app_no = f"VS-{datetime.utcnow().year}-{seq:04d}"

        adm = Admission(
            school_id=school.id,
            user_id=current_user.id,
            application_no=app_no,
            student_name=student_name,
            gender=form_data["gender"] or "Male",
            dob=dob_val,
            class_id=sc.id if sc else None,
            class_applying=class_applying,
            father_name="",
            mother_name="",
            parent_whatsapp=parent_whatsapp,
            parent_email=parent_email,
            emergency_contact=form_data["emergency_contact"],
            address=form_data["address"],
            previous_school=form_data["previous_school"],
            consent_accepted=form_data["consent"],
            status="Pending",
        )
        db.session.add(adm)
        db.session.flush()

        # Keep applicant user contact in sync
        if not current_user.phone:
            current_user.phone = parent_whatsapp
        if not current_user.full_name or current_user.full_name == current_user.username:
            current_user.full_name = student_name

        if file and file.filename and _allowed_file(file.filename):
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
            recipient_name=student_name,
            dedupe_key=f"adm-confirm-{app_no}",
        )
        flash(f"Application submitted successfully! Your Application Number is {app_no}.", "success")
        return render_template("public/admission_apply.html", classes=classes, created_admission=adm)

    return render_template(
        "public/admission_apply.html",
        classes=classes,
        created_admission=None,
        form_data=default_form,
        field_errors={},
        field_labels=_ADMISSION_FIELD_LABELS,
    )


@public_bp.route("/admissions/status", methods=["GET", "POST"])
def admission_status():
    school = g.school
    admission = None
    current_student = None
    step = "request"
    app_no = request.values.get("application_no", "").strip()
    phone = request.values.get("phone", "").strip()

    if request.method == "POST":
        adm = Admission.query.filter_by(school_id=school.id, application_no=app_no).first()
        norm = normalize_indian_mobile(phone)
        if not adm or adm.parent_whatsapp != norm:
            flash("Application Number and registered Mobile Number do not match.", "danger")
        else:
            admission = adm
            step = "result"
            if (adm.status or "").lower() == "approved":
                # Resolve current enrolled student class so Track Status never shows stale applying class
                if adm.approved_student_id:
                    current_student = db.session.get(Student, adm.approved_student_id)
                if not current_student and adm.parent_email:
                    u = User.query.filter(User.school_id == school.id, func.lower(User.email) == adm.parent_email.strip().lower()).first()
                    if u:
                        current_student = Student.query.filter_by(school_id=school.id, user_id=u.id).first()
                if not current_student and adm.student_name:
                    parts = adm.student_name.strip().split()
                    if parts:
                        current_student = Student.query.filter(
                            Student.school_id == school.id,
                            func.lower(Student.first_name) == parts[0].lower(),
                        ).order_by(Student.id.desc()).first()

    return render_template(
        "public/admission_status.html",
        step=step,
        app_no=app_no,
        phone=phone,
        admission=admission,
        current_student=current_student,
    )


@public_bp.route("/pay-fees", methods=["GET", "POST"])
def pay_fees():
    school = g.school
    step = "request"
    student = None
    invoices = []
    roll_no = request.values.get("roll_number", "").strip()
    email = request.values.get("email", "").strip().lower()

    if request.method == "POST":
        action = request.form.get("action")
        if action == "send_otp":
            from app.services.security.rate_limit_service import format_wait_time, get_client_ip, is_rate_limited, record_rate_hit
            client_ip = get_client_ip()
            lim_ip, rem_ip = is_rate_limited("payfees_send_ip", f"ip:{client_ip}", limit=8, window_minutes=15)
            lim_ac, rem_ac = is_rate_limited("payfees_send_acct", f"{roll_no.lower()}:{email}", limit=5, window_minutes=15)
            if lim_ip or lim_ac:
                flash(f"Too many fee lookup requests. Please wait {format_wait_time(max(rem_ip, rem_ac))} before trying again.", "danger")
                return render_template("public/fee_pay.html", step=step, roll_no=roll_no, email=email, student=student, invoices=invoices), 429
            record_rate_hit("payfees_send_ip", f"ip:{client_ip}", ip=client_ip, commit=False)
            record_rate_hit("payfees_send_acct", f"{roll_no.lower()}:{email}", ip=client_ip, commit=True)
            if not roll_no or not email or "@" not in email:
                flash("Please enter both your Roll Number and a valid email address.", "danger")
            else:
                st = Student.query.filter_by(school_id=school.id, roll_number=roll_no).first()
                matched = False
                if st:
                    known_emails = set()
                    for cand in (
                        getattr(st, "email", ""),
                        st.user.email if getattr(st, "user", None) else "",
                    ):
                        c_clean = (cand or "").strip().lower()
                        if c_clean and "@" in c_clean and not c_clean.endswith(".local"):
                            known_emails.add(c_clean)
                    if not known_emails or email in known_emails:
                        matched = True
                if matched:
                    otp, err = request_email_otp(
                        school.id,
                        email,
                        purpose="fee_payment",
                        recipient_name=st.full_name,
                    )
                    if err:
                        flash(err, "danger")
                    else:
                        step = "verify"
                        flash("If the Roll Number and email match our records, a 6-digit verification OTP has been sent.", "info")
                else:
                    step = "verify"
                    flash("If the Roll Number and email match our records, a 6-digit verification OTP has been sent.", "info")
        elif action == "verify_otp":
            from app.services.security.rate_limit_service import format_wait_time, get_client_ip, is_rate_limited, record_rate_hit
            client_ip = get_client_ip()
            lim_ip, rem_ip = is_rate_limited("payfees_ver_ip", f"ip:{client_ip}", limit=10, window_minutes=15)
            lim_ac, rem_ac = is_rate_limited("payfees_ver_acct", f"{roll_no.lower()}:{email}", limit=5, window_minutes=15)
            if lim_ip or lim_ac:
                flash(f"Too many OTP verification attempts. Please wait {format_wait_time(max(rem_ip, rem_ac))}.", "danger")
                return render_template("public/fee_pay.html", step="verify", roll_no=roll_no, email=email, student=student, invoices=invoices), 429
            code = request.form.get("otp_code", "").strip()
            ok, msg = verify_email_otp(email, "fee_payment", code)
            if not ok:
                record_rate_hit("payfees_ver_ip", f"ip:{client_ip}", ip=client_ip, commit=False)
                record_rate_hit("payfees_ver_acct", f"{roll_no.lower()}:{email}", ip=client_ip, commit=True)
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
                try:
                    order = create_upi_order(
                        school,
                        inv,
                        redirect_url=url_for("public.pay_fees", _external=True),
                    )
                except UPIGatewayOfflineError as exc:
                    return render_template(
                        "public/upi_offline.html",
                        reason=str(exc),
                        retry_url=url_for("public.pay_fees"),
                        back_url=url_for("public.home"),
                    ), 503
                session["active_upi_order_ref"] = order.order_ref
                return redirect(url_for("public.upi_checkout", order_ref=order.order_ref))

    return render_template(
        "public/fee_pay.html",
        step=step,
        roll_no=roll_no,
        email=email,
        student=student,
        invoices=invoices,
    )


@public_bp.route("/pay-fees/upi/<order_ref>", methods=["GET", "POST"])
def upi_checkout(order_ref):
    order = UPIPaymentOrder.query.filter_by(school_id=g.school.id, order_ref=order_ref).first_or_404()
    allowed = (
        session.get("active_upi_order_ref") == order.order_ref
        or session.get("verified_fee_student_id") == order.student_id
        or _can_access_student_record(order.student_id)
    )
    if not allowed:
        flash("Please verify your Email OTP on the Pay Fees page to access this UPI checkout.", "warning")
        return redirect(url_for("public.pay_fees"))

    if request.method == "POST" and request.form.get("action") == "submit_utr":
        utr = request.form.get("utr_number", "").strip().upper()
        if order.status in ("Paid", "Expired", "Failed"):
            flash(f"Cannot submit UTR for an order with status {order.status}.", "warning")
        elif len(utr) < 10 or len(utr) > 22 or not utr.isalnum():
            flash("Please enter a valid 10–22 character alphanumeric UPI UTR / reference number.", "danger")
        elif find_duplicate_utr(utr, exclude_order_id=order.id, exclude_invoice_id=order.invoice_id):
            flash("This UTR / reference number has already been used for another payment.", "danger")
        else:
            order.utr_number = utr
            if order.status == "Pending":
                order.status = "UnderReview"
            db.session.commit()
            fwd = submit_utr_to_gateway(order, utr)
            if order.status == "Paid" and order.receipt_no:
                session["last_receipt_no"] = order.receipt_no
                flash(f"UTR {utr} verified automatically! Receipt {order.receipt_no} generated.", "success")
                return redirect(url_for("public.payment_success", receipt_no=order.receipt_no))
            if fwd.get("forwarded"):
                flash(f"UTR {utr} submitted to UPI Auto-Verify! Live verification is now running.", "info")
            else:
                flash(f"UTR {utr} submitted! Automatic verification / accounts review is now active.", "info")

    st_info = check_upi_order_status(order)
    if st_info["status"] == "Paid" and st_info["receipt_no"]:
        session["last_receipt_no"] = st_info["receipt_no"]
        return redirect(url_for("public.payment_success", receipt_no=st_info["receipt_no"]))

    invoice = db.session.get(Invoice, order.invoice_id)
    qr_data_uri = generate_upi_qr_data_uri(order.upi_uri)
    return render_template(
        "public/upi_checkout.html",
        order=order,
        invoice=invoice,
        qr_data_uri=qr_data_uri,
        expires_in_seconds=st_info["expires_in_seconds"],
    )


@public_bp.route("/pay-fees/upi/<order_ref>/status", methods=["GET"])
def upi_order_status(order_ref):
    order = UPIPaymentOrder.query.filter_by(school_id=g.school.id, order_ref=order_ref).first_or_404()
    st_info = check_upi_order_status(order)
    if st_info["status"] == "Paid" and st_info["receipt_no"]:
        session["last_receipt_no"] = st_info["receipt_no"]
    return jsonify(st_info)


@public_bp.route("/webhooks/upi-gateway", methods=["POST"])
@csrf.exempt
def upi_gateway_webhook_api():
    """
    Public signed webhook endpoint for mynkdev-21/upi-gateway.
    Verifies timestamped HMAC-SHA256 signature (`t=...,v1=...`) and settles invoices automatically.
    """
    raw = request.get_data()
    sig = (
        request.headers.get("X-UPIVerify-Signature")
        or request.headers.get("X-Webhook-Signature")
        or request.headers.get("X-UPI-Signature")
        or request.headers.get("X-Signature")
        or ""
    )
    ts_header = request.headers.get("X-UPIVerify-Timestamp") or ""
    if not verify_upi_webhook_signature(raw, sig, timestamp_header=ts_header):
        log_upi_webhook_event(
            event_type=request.headers.get("X-UPIVerify-Event") or "unknown",
            source_endpoint="/webhooks/upi-gateway",
            signature_valid=False,
            http_status=401,
            processed_ok=False,
            payload_text=raw.decode("utf-8", errors="replace"),
            error_message="Invalid webhook signature",
        )
        return jsonify({"error": "Invalid webhook signature"}), 401

    payload = request.get_json(silent=True) or {}
    event_type = str(
        request.headers.get("X-UPIVerify-Event")
        or payload.get("event")
        or payload.get("type")
        or ""
    ).strip().lower()
    event_id = str(payload.get("event_id") or payload.get("id") or "").strip()
    event_seq = payload.get("event_sequence")
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload

    order_ref = str(
        data.get("reference_id")
        or data.get("client_txn_id")
        or data.get("order_ref")
        or data.get("merchant_order_id")
        or ""
    ).strip()
    gw_order_id = str(data.get("order_id") or data.get("id") or "").strip()

    order = None
    if order_ref:
        order = UPIPaymentOrder.query.filter_by(order_ref=order_ref).first()
    if not order and gw_order_id:
        order = UPIPaymentOrder.query.filter_by(gateway_order_id=gw_order_id).first()
    if not order:
        log_upi_webhook_event(
            order_ref=order_ref,
            gateway_order_id=gw_order_id,
            event_type=event_type,
            event_id=event_id,
            source_endpoint="/webhooks/upi-gateway",
            signature_valid=True,
            http_status=404,
            processed_ok=False,
            payload_text=raw.decode("utf-8", errors="replace"),
            error_message="UPI order not found",
        )
        return jsonify({"error": "UPI order not found"}), 404

    if event_type in ("payment.paid", "payment.late", "order.paid", "payment.captured", "paid", "success"):
        utr = str(data.get("utr") or data.get("upi_txn_id") or data.get("txn_id") or "").strip()
        order, receipt, created = settle_upi_order(
            order,
            utr=utr,
            gateway_payment_id=utr or gw_order_id or order.order_ref,
            event_id=event_id,
            event_sequence=event_seq,
        )
        log_upi_webhook_event(
            school_id=order.school_id,
            order_ref=order.order_ref,
            gateway_order_id=gw_order_id or order.gateway_order_id,
            event_type=event_type,
            event_id=event_id,
            source_endpoint="/webhooks/upi-gateway",
            signature_valid=True,
            http_status=200,
            processed_ok=True,
            payload_text=raw.decode("utf-8", errors="replace"),
        )
        return jsonify({
            "status": "ok",
            "order_ref": order.order_ref,
            "order_status": order.status,
            "receipt_no": order.receipt_no,
            "created": created,
        })

    if event_type in ("order.expired", "expired") and order.status == "Pending":
        order.status = "Expired"
        db.session.commit()
    elif event_type in ("order.under_review", "under_review") and order.status == "Pending":
        order.status = "UnderReview"
        utr = str(data.get("utr") or "").strip()
        if utr:
            order.utr_number = utr
        db.session.commit()
    elif event_type in ("payment.rejected", "order.failed", "failed") and order.status in ("Pending", "UnderReview"):
        order.status = "Failed"
        db.session.commit()

    log_upi_webhook_event(
        school_id=order.school_id,
        order_ref=order.order_ref,
        gateway_order_id=gw_order_id or order.gateway_order_id,
        event_type=event_type,
        event_id=event_id,
        source_endpoint="/webhooks/upi-gateway",
        signature_valid=True,
        http_status=200,
        processed_ok=True,
        payload_text=raw.decode("utf-8", errors="replace"),
    )
    return jsonify({"status": "ok", "order_ref": order.order_ref, "order_status": order.status})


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
        flash("Please verify your Email OTP on the Pay Fees page to view this receipt.", "warning")
        return redirect(url_for("public.pay_fees"))
    if not is_receipt_verified(receipt):
        flash("Payment is not verified yet. Confirmation is only shown after verified payment settlement.", "danger")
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
        flash("Please verify your Email OTP on the Pay Fees page to download this receipt.", "warning")
        return redirect(url_for("public.pay_fees"))
    if not is_receipt_verified(receipt):
        flash("Receipt PDF cannot be downloaded until payment is verified.", "danger")
        return redirect(url_for("public.pay_fees"))
    pdf_buf = generate_fee_receipt_pdf(g.school, receipt)
    return send_file(
        pdf_buf,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"Receipt_{receipt.receipt_no}.pdf",
    )


@public_bp.route("/results", methods=["GET"])
def results():
    """Automatically display published results for the signed-in Student or Parent (no Roll No lookup)."""
    from flask_login import current_user
    from app.models import Parent

    school = g.school
    if not current_user.is_authenticated:
        return render_template(
            "public/results.html",
            auth_required=True,
            is_staff=False,
            student_bundles=[],
        )

    if current_user.role_slug in ("super_admin", "school_admin", "vice_principal", "teacher", "accountant"):
        return render_template(
            "public/results.html",
            auth_required=False,
            is_staff=True,
            student_bundles=[],
        )

    students = []
    if current_user.role_slug == "student":
        st = Student.query.filter_by(school_id=school.id, user_id=current_user.id).first()
        if st:
            students = [st]
    elif current_user.role_slug == "parent":
        parent = Parent.query.filter_by(school_id=school.id, user_id=current_user.id).first()
        if parent:
            students = list(parent.students)

    from app.models import OnlineQuiz
    from app.services.smart.quiz_service import get_effective_attempt

    student_bundles = []
    for st in students:
        published_cards = [
            rc
            for rc in ReportCard.query.filter_by(school_id=school.id, student_id=st.id)
            .order_by(ReportCard.id.desc())
            .all()
            if rc.exam and rc.exam.is_published
        ]
        cards_with_marks = []
        for rc in published_cards:
            card_marks = Mark.query.filter_by(
                school_id=school.id,
                exam_id=rc.exam_id,
                student_id=st.id,
            ).all()
            cards_with_marks.append({"card": rc, "marks": card_marks})

        published_quizzes = (
            OnlineQuiz.query.filter_by(
                school_id=school.id,
                class_id=st.class_id,
                is_published=True,
                results_published=True,
            )
            .order_by(OnlineQuiz.created_at.desc())
            .all()
        )
        quiz_results = []
        for q in published_quizzes:
            eff = get_effective_attempt(school.id, q.id, st.id)
            if eff:
                quiz_results.append({"quiz": q, "attempt": eff})

        student_bundles.append({
            "student": st,
            "cards": cards_with_marks,
            "quiz_results": quiz_results,
        })

    return render_template(
        "public/results.html",
        auth_required=False,
        is_staff=False,
        student_bundles=student_bundles,
    )


@public_bp.route("/results/<int:rc_id>/pdf")
def download_result_pdf(rc_id):
    from flask_login import current_user

    if not current_user.is_authenticated:
        flash("Please sign in to your Student or Parent account to download your report card.", "warning")
        return redirect(url_for("auth.login", next=url_for("public.results")))

    rc = ReportCard.query.filter_by(id=rc_id, school_id=g.school.id).first_or_404()
    if not _can_access_student_record(rc.student_id):
        flash("You can only download report cards linked to your own login.", "danger")
        return redirect(url_for("public.results"))

    is_staff = current_user.role_slug in ("super_admin", "school_admin", "vice_principal", "teacher", "accountant")
    if not is_staff and not (rc.exam and rc.exam.is_published):
        flash("This exam result has not been published yet.", "warning")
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
    items = Notice.query.filter(Notice.school_id == school.id, Notice.is_public == True, (Notice.status == "Published") | (Notice.status.is_(None)), Notice.audience != "Test (Admin/QA Only)").order_by(Notice.created_at.desc()).all()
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
            flash("Thank you! Your message has been sent to the college office.", "success")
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
