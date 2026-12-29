import json
from flask import Blueprint, Response, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required
from sqlalchemy.orm import joinedload
from app.core.security.decorators import ADMIN_ROLES
from app.models import ProfileAuditLog
from app.services.identity.profile_service import (
    BLOOD_GROUPS,
    GENDERS,
    LOCKED_SELF_FIELDS,
    change_user_password,
    get_user_profile_data,
    remove_profile_photo,
    request_profile_email_change,
    request_profile_phone_change,
    save_profile_fields,
    save_profile_photo,
    validate_contact_form,
    validate_personal_form,
    verify_profile_email_change,
    verify_profile_phone_change,
)

profile_bp = Blueprint("profile", __name__)


def _dashboard_url_for_user():
    slug = current_user.role_slug
    if slug == "student":
        return url_for("portals.student_dashboard")
    if slug == "parent":
        return url_for("portals.parent_dashboard")
    if slug == "teacher" and session.get("privileged_verified"):
        return url_for("portals.teacher_dashboard")
    if slug in ADMIN_ROLES and session.get("privileged_verified"):
        return url_for("dashboard.index")
    return url_for("public.home")


def _has_real_profile_photo(user) -> bool:
    url = getattr(user, "photo_url", "") or ""
    if not url:
        return False
    if url.startswith(("http://", "https://")):
        return True
    rel = url.lstrip("/")
    if rel.startswith("static/"):
        rel = rel[len("static/"):]
    from flask import current_app
    import os
    return os.path.isfile(os.path.join(current_app.static_folder, rel))


def _compute_profile_completion(ctx: dict) -> dict:
    u = ctx["user"]
    email_val = (getattr(u, "email", "") or "").strip().lower()
    has_real_email = bool(email_val and "@" in email_val and not email_val.endswith(".local"))
    checks = [
        ("Profile Photo", _has_real_profile_photo(u)),
        ("Full Name", bool(ctx["full_name"])),
        ("Email Address", has_real_email),
        ("Date of Birth", bool(ctx["dob"])),
        ("Gender", bool(ctx["gender"])),
        ("Blood Group", bool(ctx["blood_group"])),
        ("Verified Mobile / WhatsApp", bool(ctx["phone"]) and bool(getattr(u, "phone_verified", False))),
        ("Address", bool(ctx["address"])),
        ("City", bool(ctx["city"])),
        ("PIN Code", bool(ctx["pincode"])),
        ("Emergency Contact Name", bool(ctx["emergency_contact_name"])),
        ("Emergency Contact Mobile", bool(ctx["emergency_contact_number"])),
    ]
    done = sum(1 for _, ok in checks if ok)
    pct = int(round((done / len(checks)) * 100))
    missing = [label for label, ok in checks if not ok]
    return {"pct": pct, "done": done, "total": len(checks), "missing": missing}


def _render_profile(
    personal_errors=None,
    contact_errors=None,
    password_errors=None,
    email_error="",
    phone_error="",
    form_overrides=None,
    edit_section="",
    status_code=200,
):
    import time as _t
    from flask import current_app as _capp, make_response as _mk_resp
    _t0 = _t.perf_counter()
    saved_ctx = get_user_profile_data(current_user)
    completion = _compute_profile_completion(saved_ctx)
    ctx = dict(saved_ctx)
    if form_overrides:
        for k, v in form_overrides.items():
            ctx[k] = v

    use_admin_layout = (
        current_user.role_slug in ADMIN_ROLES and bool(session.get("privileged_verified"))
    )
    base_tpl = "base_admin.html" if use_admin_layout else "base_portal.html"

    my_history = (
        ProfileAuditLog.query.options(joinedload(ProfileAuditLog.changed_by))
        .filter_by(user_id=current_user.id)
        .order_by(ProfileAuditLog.created_at.desc())
        .limit(10)
        .all()
    )

    _t1 = _t.perf_counter()
    _html = render_template(
        "portals/profile.html",
        base_tpl=base_tpl,
        profile=ctx,
        saved_profile=saved_ctx,
        completion=completion,
        my_history=my_history,
        edit_section=edit_section,
        blood_groups=BLOOD_GROUPS,
        genders=GENDERS,
        personal_errors=personal_errors or {},
        contact_errors=contact_errors or {},
        password_errors=password_errors or {},
        email_error=email_error or "",
        phone_error=phone_error or "",
        pwd_otp_unlocked=(float(session.get("pwd_change_verified_until", 0) or 0) > _t.time()),
        pwd_otp_pending=bool(session.get("pwd_change_otp_sent")),
        pwd_otp_target=session.get("pwd_change_otp_target", ""),
        dashboard_url=_dashboard_url_for_user(),
    )
    _t2 = _t.perf_counter()
    _perf = (
        f"db={(_t1 - _t0) * 1000:.1f}ms "
        f"template={(_t2 - _t1) * 1000:.1f}ms "
        f"total={(_t2 - _t0) * 1000:.1f}ms"
    )
    _capp.logger.info("[PERF] GET /profile user=%s %s", current_user.id, _perf)
    _resp = _mk_resp(_html, status_code)
    _resp.headers["X-VidyaSetu-Perf"] = _perf
    return _resp


@profile_bp.route("/student/profile", methods=["GET"])
@login_required
def student_profile_alias():
    return redirect(url_for("profile.index"))


@profile_bp.route("/profile", methods=["GET"])
@profile_bp.route("/profile/", methods=["GET"])
@login_required
def index():
    return _render_profile()


@profile_bp.route("/profile/export", methods=["GET"])
@login_required
def export_my_data():
    """Download own profile data as JSON (strictly current_user, zero passwords/OTPs)."""
    ctx = get_user_profile_data(current_user)
    u = ctx["user"]
    st = ctx["student"]
    payload = {
        "account": {
            "username": u.username or "",
            "email": u.email or "",
            "email_verified": bool(u.email_verified),
            "role": u.role.name if u.role else "",
            "member_since": u.created_at.isoformat() if u.created_at else "",
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else "",
        },
        "personal": {
            "full_name": ctx["full_name"],
            "dob": ctx["dob"],
            "gender": ctx["gender"],
            "blood_group": ctx["blood_group"],
            "father_name": ctx["father_name"],
            "mother_name": ctx["mother_name"],
            "guardian_name": ctx["guardian_name"],
            "previous_school": ctx["previous_school"],
        },
        "contact": {
            "phone": ctx["phone"],
            "alternate_mobile": ctx["alternate_mobile"],
            "address": ctx["address"],
            "city": ctx["city"],
            "pincode": ctx["pincode"],
            "emergency_contact_name": ctx["emergency_contact_name"],
            "emergency_contact_number": ctx["emergency_contact_number"],
        },
    }
    if st:
        payload["institutional"] = {
            "class_section": st.class_section,
            "roll_number": st.roll_number,
            "admission_no": st.admission_no,
            "gr_number": st.gr_number or "",
            "status": st.status or "Active",
        }
    return Response(
        json.dumps(payload, indent=2),
        mimetype="application/json",
        headers={"Content-Disposition": f'attachment; filename="vidyasetu_profile_{u.username or u.id}.json"'},
    )


@profile_bp.route("/profile/photo", methods=["POST"])
@login_required
def update_photo():
    action = (request.form.get("action") or "upload").strip()
    if action == "remove":
        ok, msg = remove_profile_photo(current_user, current_user)
        flash(msg, "success" if ok else "danger")
        return redirect(url_for("profile.index"))

    file_obj = request.files.get("profile_photo")
    ok, msg = save_profile_photo(current_user, current_user, file_obj)
    if ok:
        flash("Profile updated successfully", "success")
    else:
        flash(msg, "danger")
    return redirect(url_for("profile.index"))


@profile_bp.route("/profile/personal", methods=["POST"])
@login_required
def update_personal():
    tampered = LOCKED_SELF_FIELDS.intersection(request.form.keys())
    if tampered:
        flash("Locked institutional fields cannot be modified here. Contact college office to change.", "warning")

    ctx = get_user_profile_data(current_user)
    is_student = bool(ctx["student"]) or current_user.role_slug == "student"

    submitted = {
        "full_name": request.form.get("full_name", ""),
        "dob": request.form.get("dob", ""),
        "gender": request.form.get("gender", ""),
        "blood_group": request.form.get("blood_group", ""),
        "guardian_name": request.form.get("guardian_name", ""),
    }
    if is_student:
        submitted["father_name"] = request.form.get("father_name", "")
        submitted["mother_name"] = request.form.get("mother_name", "")
        submitted["previous_school"] = request.form.get("previous_school", "")

    cleaned, errors = validate_personal_form(submitted, is_student=is_student)
    if errors:
        flash("Please fix the highlighted personal details errors.", "danger")
        return _render_profile(personal_errors=errors, form_overrides=submitted, edit_section="personal", status_code=400)

    for _legacy_k in ("father_name", "mother_name", "guardian_name"):
        if _legacy_k not in request.form:
            cleaned.pop(_legacy_k, None)
    ok, err, _ = save_profile_fields(current_user, current_user, cleaned, allow_locked=False)
    if not ok:
        flash(err, "danger")
        return _render_profile(form_overrides=submitted, edit_section="personal", status_code=400)

    flash("Profile updated successfully", "success")
    return redirect(url_for("profile.index"))


@profile_bp.route("/profile/contact", methods=["POST"])
@login_required
def update_contact():
    tampered = LOCKED_SELF_FIELDS.intersection(request.form.keys())
    if tampered:
        flash("Locked institutional fields cannot be modified here. Contact college office to change.", "warning")

    submitted = {
        "alternate_mobile": request.form.get("alternate_mobile", ""),
        "address": request.form.get("address", ""),
        "city": request.form.get("city", ""),
        "pincode": request.form.get("pincode", ""),
        "emergency_contact_name": request.form.get("emergency_contact_name", ""),
        "emergency_contact_number": request.form.get("emergency_contact_number", ""),
    }

    cleaned, errors = validate_contact_form(submitted)
    if errors:
        flash("Please fix the highlighted contact details errors.", "danger")
        return _render_profile(contact_errors=errors, form_overrides=submitted, edit_section="contact", status_code=400)

    ok, err, _ = save_profile_fields(current_user, current_user, cleaned, allow_locked=False)
    if not ok:
        flash(err, "danger")
        return _render_profile(form_overrides=submitted, edit_section="contact", status_code=400)

    flash("Profile updated successfully", "success")
    return redirect(url_for("profile.index"))


@profile_bp.route("/profile/email", methods=["POST"])
@login_required
def update_email():
    action = (request.form.get("action") or "request_otp").strip()
    if action == "cancel":
        from app.core.runtime.extensions import db
        current_user.pending_email = ""
        db.session.commit()
        flash("Pending email change cancelled.", "info")
        return redirect(url_for("profile.index"))

    if action == "verify_otp":
        otp_code = (request.form.get("otp_code") or "").strip()
        ok, msg = verify_profile_email_change(current_user, otp_code)
        if not ok:
            flash(msg, "danger")
            return _render_profile(email_error=msg, status_code=400)
        flash("Profile updated successfully", "success")
        return redirect(url_for("profile.index"))

    new_email = (request.form.get("new_email") or "").strip()
    ok, msg = request_profile_email_change(current_user, new_email)
    if not ok:
        flash(msg, "danger")
        return _render_profile(email_error=msg, status_code=400)
    flash(msg, "info")
    return redirect(url_for("profile.index"))


@profile_bp.route("/profile/phone", methods=["POST"])
@login_required
def update_phone():
    action = (request.form.get("action") or "request_otp").strip()
    if action == "cancel":
        from app.core.runtime.extensions import db
        current_user.pending_phone = ""
        db.session.commit()
        flash("Pending WhatsApp number verification cancelled.", "info")
        return redirect(url_for("profile.index"))

    if action == "verify_otp":
        otp_code = (request.form.get("otp_code") or "").strip()
        ok, msg = verify_profile_phone_change(current_user, otp_code)
        if not ok:
            flash(msg, "danger")
            return _render_profile(phone_error=msg, status_code=400)
        flash(msg, "success")
        return redirect(url_for("profile.index"))

    new_phone = (request.form.get("new_phone") or "").strip()
    force_new = request.form.get("resend") == "1"
    ok, msg = request_profile_phone_change(current_user, new_phone, force_new=force_new)
    if not ok:
        flash(msg, "danger")
        return _render_profile(phone_error=msg, status_code=400)
    flash(msg, "info")
    return redirect(url_for("profile.index"))


@profile_bp.route("/profile/password/otp", methods=["POST"])
@login_required
def password_change_otp():
    import time as _t
    from app.services.messaging.otp_service import request_email_otp, verify_email_otp, request_whatsapp_phone_otp, verify_whatsapp_phone_otp

    action = (request.form.get("action") or "request_otp").strip()
    sid = current_user.school_id or 1

    if action == "cancel":
        session.pop("pwd_change_otp_sent", None)
        session.pop("pwd_change_otp_target", None)
        session.pop("pwd_change_otp_channel", None)
        session.pop("pwd_change_verified_until", None)
        flash("Password change verification cancelled.", "info")
        return redirect(url_for("profile.index"))

    if action == "verify_otp":
        code = (request.form.get("otp_code") or "").strip()
        channel = session.get("pwd_change_otp_channel", "email")
        target = session.get("pwd_change_otp_target", "")
        if not target:
            flash("Please request a security OTP first.", "warning")
            return redirect(url_for("profile.index"))
        if channel == "whatsapp":
            ok, msg = verify_whatsapp_phone_otp(target, "password_change", code)
        else:
            ok, msg = verify_email_otp(target, "password_change", code)
        if not ok:
            flash(msg, "danger")
            return _render_profile(password_errors={"otp": msg}, status_code=400)
        session["pwd_change_verified_until"] = _t.time() + 600  # 10 minutes
        session.pop("pwd_change_otp_sent", None)
        flash("Security OTP verified! You can now set your new password below (valid for 10 minutes).", "success")
        return redirect(url_for("profile.index"))

    # action == "request_otp"
    force_new = request.form.get("resend") == "1"
    # Prefer verified WhatsApp if available and requested, else verified email
    preferred = (request.form.get("channel") or "auto").strip().lower()
    verified_wa = getattr(current_user, "verified_phone", "") or ""
    user_email = (current_user.email or "").strip().lower()

    if preferred == "whatsapp" and verified_wa:
        otp, err = request_whatsapp_phone_otp(sid, verified_wa, purpose="password_change", recipient_name=current_user.full_name, force_new=force_new)
        if err:
            flash(err, "danger")
            return _render_profile(password_errors={"otp": err}, status_code=400)
        session["pwd_change_otp_sent"] = True
        session["pwd_change_otp_channel"] = "whatsapp"
        session["pwd_change_otp_target"] = verified_wa
        flash(f"A 6-digit security OTP has been sent to your verified WhatsApp (+91 {verified_wa}).", "info")
        return redirect(url_for("profile.index"))

    if user_email and "@" in user_email:
        otp, err = request_email_otp(sid, user_email, purpose="password_change", recipient_name=current_user.full_name, force_new=force_new)
        if err:
            flash(err, "danger")
            return _render_profile(password_errors={"otp": err}, status_code=400)
        session["pwd_change_otp_sent"] = True
        session["pwd_change_otp_channel"] = "email"
        session["pwd_change_otp_target"] = user_email
        flash(f"A 6-digit security OTP has been sent to {user_email}. Verify it to unlock password change.", "info")
        return redirect(url_for("profile.index"))

    if verified_wa:
        otp, err = request_whatsapp_phone_otp(sid, verified_wa, purpose="password_change", recipient_name=current_user.full_name, force_new=force_new)
        if err:
            flash(err, "danger")
            return _render_profile(password_errors={"otp": err}, status_code=400)
        session["pwd_change_otp_sent"] = True
        session["pwd_change_otp_channel"] = "whatsapp"
        session["pwd_change_otp_target"] = verified_wa
        flash(f"A 6-digit security OTP has been sent to your verified WhatsApp (+91 {verified_wa}).", "info")
        return redirect(url_for("profile.index"))

    flash("No verified email or WhatsApp number found on your account to send a security OTP.", "danger")
    return redirect(url_for("profile.index"))


@profile_bp.route("/profile/password", methods=["POST"])
@login_required
def update_password():
    import time as _t
    if float(session.get("pwd_change_verified_until", 0) or 0) <= _t.time():
        flash("Please verify your 6-digit security OTP first before changing your password.", "warning")
        return _render_profile(password_errors={"otp": "OTP verification required before changing password."}, status_code=403)

    cur_pwd = request.form.get("current_password") or ""
    new_pwd = request.form.get("new_password") or ""
    cfm_pwd = request.form.get("confirm_password") or ""

    ok, field_errors, msg = change_user_password(current_user, cur_pwd, new_pwd, cfm_pwd)
    if not ok:
        flash(msg or "Please check the password fields and try again.", "danger")
        return _render_profile(password_errors=field_errors, status_code=400)

    session.pop("pwd_change_verified_until", None)
    session.pop("pwd_change_otp_sent", None)
    session.pop("pwd_change_otp_target", None)
    session.pop("pwd_change_otp_channel", None)
    session["sv"] = int(current_user.session_version or 1)
    flash(msg, "success")
    return redirect(url_for("profile.index"))
