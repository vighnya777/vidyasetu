import re
from collections import defaultdict
from datetime import datetime, timedelta
from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func
from app.core.security.decorators import ADMIN_ROLES
from app.core.runtime.extensions import db
from app.models import Parent, Role, Student, User
from app.services.system.audit_service import log_audit
from app.services.messaging.channels import normalize_indian_mobile
from app.services.messaging.otp_service import (
    request_email_otp,
    request_otp,
    request_privilege_otp,
    verify_email_otp,
    verify_otp,
    verify_privilege_otp,
)

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")
_FAILED_LOGINS = defaultdict(list)
_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_]{3,30}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _is_rate_limited(key, limit=10, window_minutes=15):
    cutoff = datetime.utcnow() - timedelta(minutes=window_minutes)
    attempts = [t for t in _FAILED_LOGINS[key] if t > cutoff]
    _FAILED_LOGINS[key] = attempts
    return len(attempts) >= limit


def _record_failure(key):
    _FAILED_LOGINS[key].append(datetime.utcnow())


def _clear_failures(key):
    _FAILED_LOGINS.pop(key, None)


def _safe_next_url():
    nxt = (request.values.get("next") or "").strip()
    if nxt.startswith("/") and not nxt.startswith("//"):
        if not nxt.startswith(("/admin", "/superadmin", "/teacher")):
            return nxt
    return None


def _post_login_redirect(user):
    nxt = _safe_next_url()
    if nxt:
        return redirect(nxt)
    if user.role_slug == "student":
        return redirect(url_for("portals.student_dashboard"))
    if user.role_slug == "parent":
        return redirect(url_for("portals.parent_dashboard"))
    if user.role_slug in ADMIN_ROLES:
        if session.get("privileged_verified"):
            return redirect(url_for("dashboard.index"))
        return redirect(url_for("public.home"))
    return redirect(url_for("public.home"))


def _resolve_user_by_identifier(identifier: str):
    ident = (identifier or "").strip()
    if not ident:
        return None
    if "@" in ident:
        return User.query.filter_by(email=ident.lower(), is_active=True).first()
    u = User.query.filter(func.lower(User.username) == ident.lower(), User.is_active.is_(True)).first()
    if u:
        return u
    if g.school:
        student = Student.query.filter_by(school_id=g.school.id, roll_number=ident).first()
        if student and student.user and student.user.is_active:
            return student.user
    norm = normalize_indian_mobile(ident)
    if norm:
        u = User.query.filter_by(phone=norm, is_active=True).first()
        if u:
            return u
    return User.query.filter_by(email=ident.lower(), is_active=True).first()


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return _post_login_redirect(current_user)

    mode = request.values.get("mode", "password")
    step = "request"
    phone = request.values.get("phone", "").strip()
    identifier = (request.values.get("identifier") or request.values.get("email") or "").strip()
    otp_preview = None

    if request.method == "POST":
        action = request.form.get("action", "password_login")
        if action == "password_login":
            identifier = (request.form.get("identifier") or request.form.get("email") or "").strip()
            password = request.form.get("password", "")
            if not identifier or not password:
                flash("Please enter both your Username/Email/Roll Number and password.", "danger")
                return render_template("auth/login.html", mode="password", step=step, phone=phone, identifier=identifier, otp_preview=otp_preview), 400
            rk = f"unified:{request.remote_addr}:{identifier.lower()}"
            if _is_rate_limited(rk):
                flash("Too many failed attempts. Please wait 15 minutes before trying again.", "danger")
                return render_template("auth/login.html", mode="password", step=step, phone=phone, identifier=identifier, otp_preview=otp_preview), 429
            user = _resolve_user_by_identifier(identifier)
            if user and user.check_password(password):
                if not getattr(user, "email_verified", True):
                    sid = g.school.id if getattr(g, "school", None) else (user.school_id or 1)
                    otp, err = request_email_otp(sid, user.email, purpose="email_verify", recipient_name=user.full_name)
                    session["pending_verify_email"] = user.email
                    if err:
                        flash(err, "warning")
                    else:
                        flash(f"You are not verified yet. Please verify your email ({user.email}) with the 6-digit OTP sent to your inbox before logging in.", "warning")
                    return redirect(url_for("auth.verify_email"))
                _clear_failures(rk)
                session.clear()
                session["privileged_verified"] = False
                login_user(user)
                user.last_login_at = datetime.utcnow()
                db.session.commit()
                log_audit("LOGIN", "User", user.id, f"{user.email} signed in via unified login", school_id=user.school_id)
                if user.role_slug in ADMIN_ROLES:
                    flash(f"Signed in as {user.full_name}. Click '{user.role.name} Panel' in the top bar and verify OTP to unlock your dashboard.", "info")
                return _post_login_redirect(user)
            _record_failure(rk)
            flash("Invalid Username, Email, Roll Number, or password.", "danger")
        elif action == "send_otp":
            mode = "otp"
            sid = g.school.id if getattr(g, "school", None) else 1
            norm = normalize_indian_mobile(phone)
            target_user = None
            send_target = ""
            via_email = False
            if norm:
                parent = Parent.query.filter_by(school_id=sid, whatsapp_number=norm).first()
                target_user = parent.user if (parent and parent.user) else User.query.filter_by(phone=norm, is_active=True).first()
                send_target = norm
            elif "@" in phone:
                target_user = User.query.filter(func.lower(User.email) == phone.lower(), User.is_active.is_(True)).first()
                if target_user:
                    if normalize_indian_mobile(target_user.phone):
                        send_target = normalize_indian_mobile(target_user.phone)
                    else:
                        send_target = target_user.email
                        via_email = True
            else:
                target_user = _resolve_user_by_identifier(phone)
                if target_user:
                    if normalize_indian_mobile(target_user.phone):
                        send_target = normalize_indian_mobile(target_user.phone)
                    elif target_user.email:
                        send_target = target_user.email
                        via_email = True
            if not target_user or not send_target:
                flash("No active account found for that mobile number or email.", "danger")
            elif not getattr(target_user, "email_verified", True):
                otp_v, err_v = request_email_otp(sid, target_user.email, purpose="email_verify", recipient_name=target_user.full_name)
                session["pending_verify_email"] = target_user.email
                if err_v:
                    flash(err_v, "warning")
                else:
                    flash(f"You are not verified yet. Please verify your email ({target_user.email}) with the 6-digit OTP sent to your inbox before logging in.", "warning")
                return redirect(url_for("auth.verify_email"))
            else:
                if "@" in send_target:
                    via_email = True
                otp, err = request_otp(sid, send_target, "parent_login", fallback_email=target_user.email, recipient_name=target_user.full_name)
                if err:
                    flash(err, "danger")
                else:
                    phone = send_target
                    step = "verify"
                    used_email = via_email or ("@" in send_target) or (otp and str(otp.phone).startswith("email:"))
                    if used_email and target_user.email:
                        phone = target_user.email
                    channel_label = f"email ({phone})" if used_email else "registered WhatsApp number"
                    flash(f"A 6-digit OTP has been sent to your {channel_label}.", "info")
        elif action == "verify_otp":
            mode = "otp"
            sid = g.school.id if getattr(g, "school", None) else 1
            code = request.form.get("otp_code", "").strip()
            ok, msg = verify_otp(phone, "parent_login", code)
            if not ok:
                flash(msg, "danger")
                step = "verify"
            else:
                target_user = None
                if "@" in phone:
                    target_user = User.query.filter(func.lower(User.email) == phone.lower(), User.is_active.is_(True)).first()
                else:
                    norm = normalize_indian_mobile(phone)
                    parent = Parent.query.filter_by(school_id=sid, whatsapp_number=norm).first()
                    target_user = parent.user if (parent and parent.user) else User.query.filter_by(phone=norm, is_active=True).first()
                if target_user:
                    if not getattr(target_user, "email_verified", True):
                        session["pending_verify_email"] = target_user.email
                        flash(f"You are not verified yet. Please verify your email ({target_user.email}) before logging in.", "warning")
                        return redirect(url_for("auth.verify_email"))
                    session.clear()
                    session["privileged_verified"] = False
                    login_user(target_user)
                    target_user.last_login_at = datetime.utcnow()
                    db.session.commit()
                    log_audit("LOGIN", "User", target_user.id, f"OTP login ({phone})", school_id=sid)
                    return _post_login_redirect(target_user)
                flash("Account not linked.", "danger")

    return render_template("auth/login.html", mode=mode, step=step, phone=phone, identifier=identifier, otp_preview=otp_preview)


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return _post_login_redirect(current_user)

    errors = {}
    form_data = {"username": "", "email": ""}

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        form_data = {"username": username, "email": email}

        if not _USERNAME_RE.match(username):
            errors["username"] = "Username must be 3–30 characters (letters, numbers, underscores)."
        elif User.query.filter(func.lower(User.username) == username.lower()).first():
            errors["username"] = "This username is already taken."

        if not _EMAIL_RE.match(email):
            errors["email"] = "Please enter a valid email address."
        elif User.query.filter(func.lower(User.email) == email).first():
            errors["email"] = "This email is already registered."

        if len(password) < 6:
            errors["password"] = "Password must be at least 6 characters."

        if confirm_password != password:
            errors["confirm_password"] = "Passwords do not match."

        if not errors:
            sid = g.school.id if getattr(g, "school", None) else 1
            student_role = Role.query.filter_by(school_id=sid, slug="student").first() or Role.query.filter_by(slug="student").first()
            if not student_role:
                flash("Student role is not configured yet. Please contact the school administrator.", "danger")
                return render_template("auth/register.html", errors=errors, form_data=form_data), 500
            try:
                u = User(
                    school_id=sid,
                    role_id=student_role.id,
                    full_name=username,
                    username=username.lower(),
                    email=email,
                    phone="",
                    email_verified=False,
                )
                u.set_password(password)
                db.session.add(u)
                db.session.commit()
            except Exception:
                db.session.rollback()
                errors["email"] = "Could not create account right now. This username or email may already exist."
                return render_template("auth/register.html", errors=errors, form_data=form_data), 400
            try:
                log_audit("REGISTER", "User", u.id, f"Registered account {u.username} ({u.email})", school_id=sid)
            except Exception:
                db.session.rollback()
            session["pending_verify_email"] = u.email
            try:
                otp, err = request_email_otp(sid, u.email, purpose="email_verify", recipient_name=u.full_name)
            except Exception:
                db.session.rollback()
                err = "Account created, but we couldn't send the verification OTP right now. Please click Resend OTP below."
            if err:
                flash(err, "warning")
            else:
                flash(f"Account created! A 6-digit verification OTP has been sent to {u.email}.", "info")
            return redirect(url_for("auth.verify_email"))

    return render_template("auth/register.html", errors=errors, form_data=form_data)




@auth_bp.route("/verify-email", methods=["GET", "POST"])
def verify_email():
    if current_user.is_authenticated:
        return _post_login_redirect(current_user)
    email = (request.values.get("email") or session.get("pending_verify_email") or "").strip().lower()
    sid = g.school.id if getattr(g, "school", None) else 1

    if request.method == "POST":
        action = request.form.get("action", "verify_email_otp")
        if action == "resend_email_otp":
            if not email:
                flash("Please enter your registered email address to resend the verification OTP.", "warning")
                return render_template("auth/verify_email.html", email="")
            user = User.query.filter(func.lower(User.email) == email).first()
            if not user:
                flash("No account found for this email address.", "danger")
            elif getattr(user, "email_verified", True):
                flash("Your email is already verified. Please sign in.", "success")
                return redirect(url_for("auth.login"))
            else:
                otp, err = request_email_otp(sid, user.email, purpose="email_verify", recipient_name=user.full_name)
                if err:
                    flash(err, "danger")
                else:
                    session["pending_verify_email"] = user.email
                    flash(f"A new 6-digit verification OTP has been sent to {user.email}.", "info")
        else:
            code = request.form.get("otp_code", "").strip()
            ok, msg = verify_email_otp(email, "email_verify", code)
            if not ok:
                flash(msg, "danger")
            else:
                user = User.query.filter(func.lower(User.email) == email).first()
                if user:
                    user.email_verified = True
                    db.session.commit()
                    session.pop("pending_verify_email", None)
                    log_audit("EMAIL_VERIFIED", "User", user.id, f"Verified email {user.email}", school_id=sid)
                    flash("Email verified successfully! You can now sign in to VidyaSetu.", "success")
                    return redirect(url_for("auth.login"))
                flash("Account not found.", "danger")

    return render_template("auth/verify_email.html", email=email)


@auth_bp.route("/check-availability", methods=["POST"])
def check_availability():
    data = request.get_json(silent=True) or request.form
    username = (data.get("username") or "").strip()
    email = (data.get("email") or "").strip().lower()
    resp = {}

    if "username" in data:
        if not username:
            resp["username_status"] = "empty"
            resp["username_message"] = ""
        elif not _USERNAME_RE.match(username):
            resp["username_status"] = "invalid"
            resp["username_message"] = "Use 3–30 letters, numbers, or underscores."
        elif User.query.filter(func.lower(User.username) == username.lower()).first():
            resp["username_status"] = "taken"
            resp["username_message"] = "This username is already taken."
        else:
            resp["username_status"] = "available"
            resp["username_message"] = "Username is available."

    if "email" in data:
        if not email:
            resp["email_status"] = "empty"
            resp["email_message"] = ""
        elif not _EMAIL_RE.match(email):
            resp["email_status"] = "invalid"
            resp["email_message"] = "Please enter a valid email address."
        elif User.query.filter(func.lower(User.email) == email).first():
            resp["email_status"] = "taken"
            resp["email_message"] = "This email is already registered."
        else:
            resp["email_status"] = "available"
            resp["email_message"] = "Email is available."

    return jsonify(resp)


@auth_bp.route("/elevate", methods=["GET", "POST"])
@login_required
def elevate():
    if current_user.role_slug not in ADMIN_ROLES:
        abort(404)
    if session.get("privileged_verified"):
        return redirect(url_for("dashboard.index"))

    sid = g.school.id if getattr(g, "school", None) else (current_user.school_id or 1)
    otp_preview = None
    masked_contact = ""

    if request.method == "POST":
        action = request.form.get("action", "verify_otp")
        if action == "resend_otp":
            otp, masked_contact, err = request_privilege_otp(sid, current_user)
            if err:
                flash(err, "danger")
            else:
                flash(f"New security OTP sent to {masked_contact}.", "info")
        else:
            code = request.form.get("otp_code", "").strip()
            ok, msg = verify_privilege_otp(current_user, code)
            if ok:
                session["privileged_verified"] = True
                session["privileged_at"] = datetime.utcnow().isoformat()
                log_audit("PRIVILEGE_ELEVATED", "User", current_user.id, f"{current_user.role_slug} verified OTP", school_id=sid)
                flash(f"OTP verified. Welcome to the {current_user.role.name} Dashboard.", "success")
                return redirect(url_for("dashboard.index"))
            flash(msg, "danger")
            masked_contact = f"{current_user.phone or ''} / {current_user.email}"
    else:
        otp, masked_contact, err = request_privilege_otp(sid, current_user)
        if err:
            flash(err, "danger")
        else:
            flash(f"Security OTP sent to {masked_contact}.", "info")

    return render_template(
        "auth/elevate.html",
        masked_contact=masked_contact,
        otp_preview=otp_preview,
    )


@auth_bp.route("/parent-login")
def parent_login():
    return redirect(url_for("auth.login", mode="otp"))


@auth_bp.route("/student-login")
def student_login():
    return redirect(url_for("auth.login"))


@auth_bp.route("/logout")
def logout():
    if current_user.is_authenticated:
        log_audit("LOGOUT", "User", current_user.id, f"{current_user.email} logged out")
    logout_user()
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("public.home"))
