from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required
from app.core.security.decorators import ADMIN_ROLES
from app.services.identity.profile_service import (
    BLOOD_GROUPS,
    GENDERS,
    LOCKED_SELF_FIELDS,
    change_user_password,
    get_user_profile_data,
    remove_profile_photo,
    request_profile_email_change,
    save_profile_fields,
    save_profile_photo,
    validate_contact_form,
    validate_personal_form,
    verify_profile_email_change,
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


def _render_profile(
    personal_errors=None,
    contact_errors=None,
    password_errors=None,
    email_error="",
    form_overrides=None,
    status_code=200,
):
    ctx = get_user_profile_data(current_user)
    if form_overrides:
        for k, v in form_overrides.items():
            ctx[k] = v

    use_admin_layout = (
        current_user.role_slug in ADMIN_ROLES and bool(session.get("privileged_verified"))
    )
    base_tpl = "base_admin.html" if use_admin_layout else "base_portal.html"

    return (
        render_template(
            "portals/profile.html",
            base_tpl=base_tpl,
            profile=ctx,
            blood_groups=BLOOD_GROUPS,
            genders=GENDERS,
            personal_errors=personal_errors or {},
            contact_errors=contact_errors or {},
            password_errors=password_errors or {},
            email_error=email_error or "",
            dashboard_url=_dashboard_url_for_user(),
        ),
        status_code,
    )


@profile_bp.route("/student/profile", methods=["GET"])
@login_required
def student_profile_alias():
    return redirect(url_for("profile.index"))


@profile_bp.route("/profile", methods=["GET"])
@profile_bp.route("/profile/", methods=["GET"])
@login_required
def index():
    return _render_profile()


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
    # Reject/ignore any crafted locked fields (mass-assignment protection)
    tampered = LOCKED_SELF_FIELDS.intersection(request.form.keys())
    if tampered:
        flash("Locked institutional fields cannot be modified here. Contact school office to change.", "warning")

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
        return _render_profile(personal_errors=errors, form_overrides=submitted, status_code=400)

    ok, err, _ = save_profile_fields(current_user, current_user, cleaned, allow_locked=False)
    if not ok:
        flash(err, "danger")
        return _render_profile(form_overrides=submitted, status_code=400)

    flash("Profile updated successfully", "success")
    return redirect(url_for("profile.index"))


@profile_bp.route("/profile/contact", methods=["POST"])
@login_required
def update_contact():
    tampered = LOCKED_SELF_FIELDS.intersection(request.form.keys())
    if tampered:
        flash("Locked institutional fields cannot be modified here. Contact school office to change.", "warning")

    submitted = {
        "phone": request.form.get("phone", ""),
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
        return _render_profile(contact_errors=errors, form_overrides=submitted, status_code=400)

    ok, err, _ = save_profile_fields(current_user, current_user, cleaned, allow_locked=False)
    if not ok:
        flash(err, "danger")
        return _render_profile(form_overrides=submitted, status_code=400)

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


@profile_bp.route("/profile/password", methods=["POST"])
@login_required
def update_password():
    cur_pwd = request.form.get("current_password") or ""
    new_pwd = request.form.get("new_password") or ""
    cfm_pwd = request.form.get("confirm_password") or ""

    ok, field_errors, msg = change_user_password(current_user, cur_pwd, new_pwd, cfm_pwd)
    if not ok:
        flash(msg or "Please check the password fields and try again.", "danger")
        return _render_profile(password_errors=field_errors, status_code=400)

    # Keep THIS session valid while all other sessions have old session_version and get logged out
    session["sv"] = int(current_user.session_version or 1)
    flash(msg, "success")
    return redirect(url_for("profile.index"))
