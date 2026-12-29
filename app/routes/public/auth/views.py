import re
from datetime import datetime, timedelta
from flask import current_app, Blueprint, abort, flash, g, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func
from app.core.security.decorators import ADMIN_ROLES
from app.core.runtime.extensions import db
from app.models import Parent, Role, Student, User
from app.services.system.audit_service import log_audit
from app.services.messaging.channels import normalize_indian_mobile
from app.services.security.rate_limit_service import (
    check_login_lockout,
    clear_login_failures,
    clear_rate_hits,
    format_wait_time,
    get_client_ip,
    is_rate_limited,
    record_login_failure,
    record_rate_hit,
)
from app.services.messaging.otp_service import (
    _mask_contact,
    request_email_otp,
    request_otp,
    request_privilege_otp,
    verify_email_otp,
    verify_otp,
    verify_privilege_otp,
)

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")
_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_]{3,30}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _is_rate_limited(key, limit=5, window_minutes=15):
    limited, _ = is_rate_limited("auth_gen", key, limit=limit, window_minutes=window_minutes)
    return limited


def _record_failure(key):
    record_rate_hit("auth_gen", key, ip=get_client_ip(), commit=True)


def _clear_failures(key):
    clear_rate_hits("auth_gen", key, commit=True)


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
    if user.role_slug in ADMIN_ROLES:
        if session.get("privileged_verified"):
            return redirect(url_for("dashboard.index"))
        return redirect(url_for("public.home"))
    return redirect(url_for("public.home"))


def _resolve_user_by_identifier(identifier: str):
    ident = (identifier or "").strip()
    if not ident:
        return None
    ident_low = ident.lower()
    from sqlalchemy.orm import joinedload
    base_uq = User.query.options(joinedload(User.role))
    if "@" in ident_low:
        return (
            base_uq.filter_by(email=ident_low, is_active=True).first()
            or base_uq.filter(func.lower(User.email) == ident_low, User.is_active.is_(True)).first()
        )
    # Pure numeric short identifier (e.g. roll number 1102): check Student.roll_number first with eager User+Role load
    if ident.isdigit() and len(ident) <= 8 and getattr(g, "school", None):
        student = (
            Student.query.options(joinedload(Student.user).joinedload(User.role))
            .filter_by(school_id=g.school.id, roll_number=ident)
            .first()
        )
        if student and student.user and student.user.is_active:
            return student.user
    # Fast indexed exact lowercase username lookup
    u = base_uq.filter_by(username=ident_low, is_active=True).first()
    if u:
        return u
    if ident != ident_low:
        u = base_uq.filter(func.lower(User.username) == ident_low, User.is_active.is_(True)).first()
        if u:
            return u
    if not (ident.isdigit() and len(ident) <= 8) and getattr(g, "school", None):
        student = (
            Student.query.options(joinedload(Student.user).joinedload(User.role))
            .filter_by(school_id=g.school.id, roll_number=ident)
            .first()
        )
        if student and student.user and student.user.is_active:
            return student.user
    norm = normalize_indian_mobile(ident)
    if norm:
        u = User.query.filter_by(phone=norm, is_active=True).first()
        if u:
            return u
        # Also match 10-digit stored phone
        digits10 = norm[-10:]
        u = User.query.filter_by(phone=digits10, is_active=True).first()
        if u:
            return u
    return User.query.filter_by(email=ident_low, is_active=True).first()


def _check_user_ban_message(user):
    if not getattr(user, "is_banned", False):
        return None
    if user.banned_until and user.banned_until <= datetime.utcnow():
        user.is_banned = False
        user.banned_until = None
        user.ban_reason = ""
        user.banned_at = None
        db.session.commit()
        return None
    reason = user.ban_reason or "Account suspended by administrator"
    if user.banned_until:
        until_str = (user.banned_until + timedelta(hours=5, minutes=30)).strftime("%d %b %Y, %I:%M %p IST")
        return f"Your account is temporarily banned until {until_str} ({user.ban_remaining_label}). Reason: {reason}"
    return f"Your account is permanently banned. Reason: {reason}"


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
            import time as _t
            _t0 = _t.perf_counter()
            client_ip = get_client_ip()
            user = _resolve_user_by_identifier(identifier)
            _t1 = _t.perf_counter()
            locked, rem_secs, lock_msg = check_login_lockout(identifier, user, ip=client_ip)
            _t2 = _t.perf_counter()
            if locked:
                flash(lock_msg, "danger")
                return render_template("auth/login.html", mode="password", step=step, phone=phone, identifier=identifier, otp_preview=otp_preview), 429
            pwd_ok = bool(user and user.check_password(password))
            _t3 = _t.perf_counter()
            if pwd_ok:
                ban_msg = _check_user_ban_message(user)
                if ban_msg:
                    flash(ban_msg, "danger")
                    return render_template("auth/login.html", mode="password", step=step, phone=phone, identifier=identifier, otp_preview=otp_preview), 403
                if not getattr(user, "email_verified", True):
                    sid = g.school.id if getattr(g, "school", None) else (user.school_id or 1)
                    otp, err = request_email_otp(sid, user.email, purpose="email_verify", recipient_name=user.full_name)
                    session["pending_verify_email"] = user.email
                    if err:
                        flash(err, "warning")
                    else:
                        flash(f"You are not verified yet. Please verify your email ({user.email}) with the 6-digit OTP sent to your inbox before logging in.", "warning")
                    return redirect(url_for("auth.verify_email"))
                clear_login_failures(user, identifier=identifier, ip=client_ip, commit=False)
                session.clear()
                session["privileged_verified"] = False
                login_user(user)
                session["sv"] = int(getattr(user, "session_version", 1) or 1)
                user.last_login_at = datetime.utcnow()
                log_audit("LOGIN", "User", user.id, f"{user.email} signed in via unified login", school_id=user.school_id, commit=False)
                db.session.commit()
                _t4 = _t.perf_counter()
                perf_str = f"resolve={(_t1-_t0)*1000:.0f}ms lockout={(_t2-_t1)*1000:.0f}ms pwd={(_t3-_t2)*1000:.0f}ms commit={(_t4-_t3)*1000:.0f}ms total={(_t4-_t0)*1000:.0f}ms"
                current_app.logger.info("[PERF] POST /auth/login (%s) %s", user.role_slug, perf_str)
                if user.role_slug in ADMIN_ROLES:
                    flash(f"Signed in as {user.full_name}. Click '{user.role.name} Panel' in the top bar and verify OTP to unlock your dashboard.", "info")
                resp = _post_login_redirect(user)
                resp.headers["X-VidyaSetu-Perf"] = perf_str
                return resp
            now_locked, rem_secs, lock_msg = record_login_failure(identifier, user, ip=client_ip)
            if now_locked:
                flash(lock_msg, "danger")
                return render_template("auth/login.html", mode="password", step=step, phone=phone, identifier=identifier, otp_preview=otp_preview), 429
            flash("Invalid Username, Email, Roll Number, or password.", "danger")
        elif action == "send_otp":
            mode = "otp"
            sid = g.school.id if getattr(g, "school", None) else 1
            client_ip = get_client_ip()
            lim_ip, rem_ip = is_rate_limited("otp_send_ip", f"login:{client_ip}", limit=8, window_minutes=15)
            lim_ac, rem_ac = is_rate_limited("otp_send_acct", f"login:{phone.lower()}", limit=5, window_minutes=15)
            if lim_ip or lim_ac:
                flash(f"Too many OTP requests. Please wait {format_wait_time(max(rem_ip, rem_ac))} before trying again.", "danger")
                return render_template("auth/login.html", mode="otp", step="request", phone=phone, identifier=identifier, otp_preview=otp_preview), 429
            record_rate_hit("otp_send_ip", f"login:{client_ip}", ip=client_ip, commit=False)
            record_rate_hit("otp_send_acct", f"login:{phone.lower()}", ip=client_ip, commit=True)
            norm = normalize_indian_mobile(phone)
            target_user = None
            send_target = ""
            via_email = False
            unverified_phone_blocked = False
            if norm:
                digits10 = norm[-10:]
                target_user = (
                    User.query.filter_by(phone=norm, is_active=True).first()
                    or User.query.filter_by(phone=digits10, is_active=True).first()
                )
                if target_user and not getattr(target_user, "phone_verified", False):
                    unverified_phone_blocked = True
                elif target_user:
                    send_target = norm
            elif "@" in phone:
                target_user = User.query.filter(func.lower(User.email) == phone.lower(), User.is_active.is_(True)).first()
                if target_user:
                    if normalize_indian_mobile(target_user.verified_phone):
                        send_target = normalize_indian_mobile(target_user.verified_phone)
                    else:
                        send_target = target_user.email
                        via_email = True
            else:
                target_user = _resolve_user_by_identifier(phone)
                if target_user:
                    if normalize_indian_mobile(target_user.verified_phone):
                        send_target = normalize_indian_mobile(target_user.verified_phone)
                    elif target_user.email:
                        send_target = target_user.email
                        via_email = True
            if unverified_phone_blocked:
                flash("This mobile number is not yet verified on WhatsApp. Please sign in with your email and verify your number in My Profile first.", "warning")
            elif not target_user or not send_target:
                flash("No active account found for that mobile number or email.", "danger")
            elif _check_user_ban_message(target_user):
                flash(_check_user_ban_message(target_user), "danger")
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
                otp, err = request_otp(sid, send_target, "otp_login", fallback_email=target_user.email, recipient_name=target_user.full_name)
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
            client_ip = get_client_ip()
            lim_ip, rem_ip = is_rate_limited("otp_verify_ip", f"login:{client_ip}", limit=10, window_minutes=15)
            lim_ac, rem_ac = is_rate_limited("otp_verify_acct", f"login:{phone.lower()}", limit=5, window_minutes=15)
            if lim_ip or lim_ac:
                flash(f"Too many OTP verification attempts. Please wait {format_wait_time(max(rem_ip, rem_ac))}.", "danger")
                return render_template("auth/login.html", mode="otp", step="verify", phone=phone, identifier=identifier, otp_preview=otp_preview), 429
            code = request.form.get("otp_code", "").strip()
            ok, msg = verify_otp(phone, "otp_login", code)
            if not ok:
                record_rate_hit("otp_verify_ip", f"login:{client_ip}", ip=client_ip, commit=False)
                record_rate_hit("otp_verify_acct", f"login:{phone.lower()}", ip=client_ip, commit=True)
                flash(msg, "danger")
                step = "verify"
            else:
                target_user = None
                if "@" in phone:
                    target_user = User.query.filter(func.lower(User.email) == phone.lower(), User.is_active.is_(True)).first()
                else:
                    norm = normalize_indian_mobile(phone)
                    target_user = User.query.filter_by(phone=norm, is_active=True).first()
                if target_user:
                    ban_msg = _check_user_ban_message(target_user)
                    if ban_msg:
                        flash(ban_msg, "danger")
                        return render_template("auth/login.html", mode="otp", step="request", phone=phone, identifier=identifier, otp_preview=otp_preview), 403
                    if not getattr(target_user, "email_verified", True):
                        session["pending_verify_email"] = target_user.email
                        flash(f"You are not verified yet. Please verify your email ({target_user.email}) before logging in.", "warning")
                        return redirect(url_for("auth.verify_email"))
                    session.clear()
                    session["privileged_verified"] = False
                    login_user(target_user)
                    session["sv"] = int(getattr(target_user, "session_version", 1) or 1)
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
    form_data = {"username": "", "email": "", "accept_terms": False}

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        accept_terms = request.form.get("accept_terms") in ("1", "on", "true", "yes")
        form_data = {"username": username, "email": email, "accept_terms": accept_terms}

        u_valid = bool(_USERNAME_RE.match(username))
        e_valid = bool(_EMAIL_RE.match(email))
        if not u_valid:
            errors["username"] = "Username must be 3–30 characters (letters, numbers, underscores)."
        if not e_valid:
            errors["email"] = "Please enter a valid email address."
        if u_valid or e_valid:
            dup_conds = []
            if u_valid:
                dup_conds.append(func.lower(User.username) == username.lower())
            if e_valid:
                dup_conds.append(func.lower(User.email) == email)
            existing_rows = User.query.with_entities(User.username, User.email).filter(db.or_(*dup_conds)).all()
            for ex_u, ex_e in existing_rows:
                if u_valid and (ex_u or "").lower() == username.lower():
                    errors["username"] = "This username is already taken."
                if e_valid and (ex_e or "").lower() == email:
                    errors["email"] = "This email is already registered."

        if len(password) < 8 or not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
            errors["password"] = "Password must be at least 8 characters and include both letters and numbers."
        else:
            pwd_l = password.lower()
            u_l = username.lower()
            e_local = email.split("@", 1)[0].lower() if "@" in email else ""
            if (len(u_l) >= 3 and u_l in pwd_l) or (len(e_local) >= 3 and e_local in pwd_l):
                errors["password"] = "Password cannot be the same as or contain your username or email."

        if confirm_password != password:
            errors["confirm_password"] = "Passwords do not match."

        if not accept_terms:
            errors["accept_terms"] = "Please accept the Terms & Conditions and Privacy Policy to continue."

        if not errors:
            sid = g.school.id if getattr(g, "school", None) else 1
            student_role = Role.query.filter_by(school_id=sid, slug="student").first() or Role.query.filter_by(slug="student").first()
            if not student_role:
                flash("Student role is not configured yet. Please contact the campus administrator.", "danger")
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
                db.session.flush()
                log_audit("REGISTER", "User", u.id, f"Registered account {u.username} ({u.email}) — accepted Terms & Privacy", school_id=sid, commit=False)
                db.session.commit()
            except Exception:
                db.session.rollback()
                errors["email"] = "Could not create account right now. This username or email may already exist."
                return render_template("auth/register.html", errors=errors, form_data=form_data), 400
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
        client_ip = get_client_ip()
        if action == "resend_email_otp":
            lim_ip, rem_ip = is_rate_limited("otp_send_ip", f"vemail:{client_ip}", limit=8, window_minutes=15)
            lim_ac, rem_ac = is_rate_limited("otp_send_acct", f"vemail:{email}", limit=5, window_minutes=15)
            if lim_ip or lim_ac:
                flash(f"Too many OTP requests. Please wait {format_wait_time(max(rem_ip, rem_ac))}.", "danger")
                return render_template("auth/verify_email.html", email=email), 429
            record_rate_hit("otp_send_ip", f"vemail:{client_ip}", ip=client_ip, commit=False)
            record_rate_hit("otp_send_acct", f"vemail:{email}", ip=client_ip, commit=True)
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
                otp, err = request_email_otp(sid, user.email, purpose="email_verify", recipient_name=user.full_name, force_new=True)
                if err:
                    flash(err, "danger")
                else:
                    session["pending_verify_email"] = user.email
                    flash(f"A new 6-digit verification OTP has been sent to {user.email}.", "info")
        else:
            lim_ip, rem_ip = is_rate_limited("otp_verify_ip", f"vemail:{client_ip}", limit=10, window_minutes=15)
            lim_ac, rem_ac = is_rate_limited("otp_verify_acct", f"vemail:{email}", limit=5, window_minutes=15)
            if lim_ip or lim_ac:
                flash(f"Too many OTP verification attempts. Please wait {format_wait_time(max(rem_ip, rem_ac))}.", "danger")
                return render_template("auth/verify_email.html", email=email), 429
            code = request.form.get("otp_code", "").strip()
            ok, msg = verify_email_otp(email, "email_verify", code)
            if not ok:
                record_rate_hit("otp_verify_ip", f"vemail:{client_ip}", ip=client_ip, commit=False)
                record_rate_hit("otp_verify_acct", f"vemail:{email}", ip=client_ip, commit=True)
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
    client_ip = get_client_ip()
    lim, rem = is_rate_limited("chkavail", f"ip:{client_ip}", limit=120, window_minutes=15)
    if lim:
        return jsonify({"error": f"Too many requests. Please wait {format_wait_time(rem)}."}), 429
    record_rate_hit("chkavail", f"ip:{client_ip}", ip=client_ip, commit=True)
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
            otp, masked_contact, err = request_privilege_otp(sid, current_user, force_new=True)
            if err:
                flash(err, "danger")
            else:
                flash(f"New security OTP sent to {masked_contact}.", "info")
        else:
            client_ip = get_client_ip()
            lim_ac, rem_ac = is_rate_limited("otp_verify_acct", f"elevate:{current_user.id}", limit=5, window_minutes=15)
            if lim_ac:
                flash(f"Too many OTP verification attempts. Please wait {format_wait_time(rem_ac)}.", "danger")
                return render_template("auth/elevate.html", masked_contact=f"{current_user.verified_phone + ' / ' if current_user.verified_phone else ''}{current_user.email}", otp_preview=otp_preview), 429
            code = request.form.get("otp_code", "").strip()
            ok, msg = verify_privilege_otp(current_user, code)
            if not ok:
                record_rate_hit("otp_verify_acct", f"elevate:{current_user.id}", ip=client_ip, commit=True)
            if ok:
                session["privileged_verified"] = True
                session["privileged_at"] = datetime.utcnow().isoformat()
                log_audit("PRIVILEGE_ELEVATED", "User", current_user.id, f"{current_user.role_slug} verified OTP", school_id=sid)
                flash(f"OTP verified. Welcome to the {current_user.role.name} Dashboard.", "success")
                return redirect(url_for("dashboard.index"))
            flash(msg, "danger")
            masked_contact = f"{current_user.verified_phone + ' / ' if current_user.verified_phone else ''}{current_user.email}"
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




def _clear_pw_reset_session():
    for k in (
        "pw_reset_uid",
        "pw_reset_target",
        "pw_reset_masked",
        "pw_reset_verified",
        "pw_reset_verified_at",
    ):
        session.pop(k, None)


def _validate_new_password(new_password: str, confirm_password: str, user=None):
    if not new_password or not confirm_password:
        return "Please enter and confirm your new password."
    if len(new_password) < 8:
        return "Password must be at least 8 characters long."
    if len(new_password) > 128:
        return "Password must be 128 characters or fewer."
    if not re.search(r"[A-Za-z]", new_password) or not re.search(r"\d", new_password):
        return "Password must contain at least one letter and one number."
    if new_password != confirm_password:
        return "New password and confirmation do not match."
    if user:
        pwd_l = new_password.lower()
        u_l = (user.username or "").strip().lower()
        e_local = (user.email or "").split("@", 1)[0].strip().lower() if "@" in (user.email or "") else ""
        if (len(u_l) >= 3 and u_l in pwd_l) or (len(e_local) >= 3 and e_local in pwd_l):
            return "Password cannot be the same as or contain your username or email."
        if user.check_password(new_password):
            return "New password cannot be the same as your current password."
    return None


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if current_user.is_authenticated:
        return _post_login_redirect(current_user)

    if request.args.get("reset") == "1":
        _clear_pw_reset_session()
        return redirect(url_for("auth.forgot_password"))

    sid = g.school.id if getattr(g, "school", None) else 1
    identifier = (request.values.get("identifier") or "").strip()
    field_error = None

    uid = session.get("pw_reset_uid")
    target = session.get("pw_reset_target", "")
    masked_contact = session.get("pw_reset_masked", "")
    verified = bool(session.get("pw_reset_verified"))
    verified_at_raw = session.get("pw_reset_verified_at")

    # Enforce 10-minute verification window for Step 3
    if verified and verified_at_raw:
        try:
            verified_dt = datetime.fromisoformat(verified_at_raw)
            if datetime.utcnow() - verified_dt > timedelta(minutes=10):
                _clear_pw_reset_session()
                flash("Your password reset session expired. Please request a new OTP.", "warning")
                return redirect(url_for("auth.forgot_password"))
        except ValueError:
            _clear_pw_reset_session()
            return redirect(url_for("auth.forgot_password"))

    if verified and uid:
        step = "reset"
    elif uid and target:
        step = "verify"
    else:
        step = "request"

    if request.method == "POST":
        action = request.form.get("action", "request_otp")

        if action == "request_otp":
            step = "request"
            identifier = (request.form.get("identifier") or "").strip()
            if not identifier:
                field_error = "Please enter your registered email, username, roll number, or mobile number."
                return render_template("auth/forgot_password.html", step=step, identifier=identifier, masked_contact="", field_error=field_error), 400

            client_ip = get_client_ip()
            lim_ip, rem_ip = is_rate_limited("fp_req_ip", f"ip:{client_ip}", limit=8, window_minutes=15)
            lim_ac, rem_ac = is_rate_limited("fp_req_acct", f"id:{identifier.lower()}", limit=5, window_minutes=15)
            if lim_ip or lim_ac:
                field_error = f"Too many password reset attempts. Please wait {format_wait_time(max(rem_ip, rem_ac))} before trying again."
                return render_template("auth/forgot_password.html", step=step, identifier=identifier, masked_contact="", field_error=field_error), 429
            record_rate_hit("fp_req_ip", f"ip:{client_ip}", ip=client_ip, commit=False)
            record_rate_hit("fp_req_acct", f"id:{identifier.lower()}", ip=client_ip, commit=True)
            rk = f"pwreset:{client_ip}:{identifier.lower()}"

            user = _resolve_user_by_identifier(identifier)
            if not user:
                _record_failure(rk)
                session["pw_reset_uid"] = -1
                session["pw_reset_target"] = identifier.lower()
                session["pw_reset_masked"] = "your registered contact"
                session["pw_reset_verified"] = False
                flash("If an active account matches the details provided, a 6-digit password reset OTP has been sent.", "info")
                return redirect(url_for("auth.forgot_password"))

            norm_phone = normalize_indian_mobile(user.verified_phone)
            send_target = norm_phone if norm_phone else (user.email or "").strip().lower()
            if not send_target:
                _record_failure(rk)
                session["pw_reset_uid"] = -1
                session["pw_reset_target"] = identifier.lower()
                session["pw_reset_masked"] = "your registered contact"
                session["pw_reset_verified"] = False
                flash("If an active account matches the details provided, a 6-digit password reset OTP has been sent.", "info")
                return redirect(url_for("auth.forgot_password"))

            otp, err = request_otp(
                user.school_id or sid,
                send_target,
                "password_reset",
                fallback_email=user.email or "",
                recipient_name=user.full_name or user.email or "User",
            )
            if err:
                field_error = err
                return render_template("auth/forgot_password.html", step=step, identifier=identifier, masked_contact="", field_error=field_error), 429

            used_email = (otp and str(otp.phone).startswith("email:")) or ("@" in send_target)
            final_target = (user.email or "").strip().lower() if (used_email and user.email) else send_target
            masked = _mask_contact(
                "" if used_email else final_target,
                user.email or "" if used_email else "",
                whatsapp_sent=not used_email,
                email_sent=used_email,
            )
            session["pw_reset_uid"] = user.id
            session["pw_reset_target"] = final_target
            session["pw_reset_masked"] = masked
            session["pw_reset_verified"] = False
            session.pop("pw_reset_verified_at", None)
            _clear_failures(rk)
            flash("If an active account matches the details provided, a 6-digit password reset OTP has been sent.", "info")
            return redirect(url_for("auth.forgot_password"))

        elif action == "resend_otp":
            user = db.session.get(User, uid) if uid else None
            if not user or not user.is_active or not target:
                _clear_pw_reset_session()
                flash("Reset session expired. Please enter your account details again.", "warning")
                return redirect(url_for("auth.forgot_password"))

            otp, err = request_otp(
                user.school_id or sid,
                target,
                "password_reset",
                fallback_email=user.email or "",
                recipient_name=user.full_name or user.email or "User",
                force_new=True,
            )
            if err:
                field_error = err
                return render_template("auth/forgot_password.html", step="verify", identifier=identifier, masked_contact=masked_contact, field_error=field_error), 429
            flash(f"A new 6-digit reset OTP has been sent to {masked_contact}.", "info")
            return redirect(url_for("auth.forgot_password"))

        elif action == "verify_otp":
            client_ip = get_client_ip()
            vrk = f"fpverify:{client_ip}:{target}"
            lim_ip, rem_ip = is_rate_limited("otp_verify_ip", f"fp:{client_ip}", limit=10, window_minutes=15)
            lim_ac, rem_ac = is_rate_limited("otp_verify_acct", f"fp:{target}", limit=5, window_minutes=15)
            if lim_ip or lim_ac:
                field_error = f"Too many OTP verification attempts. Please wait {format_wait_time(max(rem_ip, rem_ac))}."
                return render_template("auth/forgot_password.html", step="verify", identifier=identifier, masked_contact=masked_contact, field_error=field_error), 429
            if uid == -1:
                _record_failure(vrk)
                field_error = "Incorrect or expired OTP. Please try again."
                return render_template("auth/forgot_password.html", step="verify", identifier=identifier, masked_contact=masked_contact, field_error=field_error), 400
            user = db.session.get(User, uid) if uid else None
            if not user or not user.is_active or not target:
                _clear_pw_reset_session()
                flash("Reset session expired. Please start again.", "warning")
                return redirect(url_for("auth.forgot_password"))

            code = (request.form.get("otp_code") or "").strip()
            if not re.fullmatch(r"\d{6}", code):
                field_error = "Please enter a valid 6-digit numeric OTP."
                return render_template("auth/forgot_password.html", step="verify", identifier=identifier, masked_contact=masked_contact, field_error=field_error), 400

            ok, msg = verify_otp(target, "password_reset", code, fallback_email=user.email or "")
            if not ok:
                record_rate_hit("otp_verify_ip", f"fp:{client_ip}", ip=client_ip, commit=False)
                record_rate_hit("otp_verify_acct", f"fp:{target}", ip=client_ip, commit=True)
                field_error = msg
                return render_template("auth/forgot_password.html", step="verify", identifier=identifier, masked_contact=masked_contact, field_error=field_error), 400

            session["pw_reset_verified"] = True
            session["pw_reset_verified_at"] = datetime.utcnow().isoformat()
            flash("OTP verified! You can now set a new password.", "success")
            return redirect(url_for("auth.forgot_password"))

        elif action == "reset_password":
            user = db.session.get(User, uid) if uid else None
            if not verified or not user or not user.is_active:
                _clear_pw_reset_session()
                flash("Please verify your reset OTP first before setting a new password.", "warning")
                return redirect(url_for("auth.forgot_password"))

            new_password = request.form.get("new_password") or ""
            confirm_password = request.form.get("confirm_password") or ""
            err_msg = _validate_new_password(new_password, confirm_password, user=user)
            if err_msg:
                field_error = err_msg
                return render_template("auth/forgot_password.html", step="reset", identifier=identifier, masked_contact=masked_contact, field_error=field_error), 400

            user.set_password(new_password)
            clear_login_failures(user, identifier=user.email or "", ip=get_client_ip(), commit=False)
            if user.username:
                clear_login_failures(user, identifier=user.username, ip=get_client_ip(), commit=False)
            log_audit("PASSWORD_RESET", "User", user.id, f"{user.email} reset password via OTP", school_id=user.school_id, commit=False)
            db.session.commit()
            login_hint = user.email or user.username or ""
            _clear_pw_reset_session()
            flash("Password updated successfully! Sign in with your new password.", "success")
            return redirect(url_for("auth.login", identifier=login_hint))

    return render_template(
        "auth/forgot_password.html",
        step=step,
        identifier=identifier,
        masked_contact=masked_contact,
        field_error=field_error,
    )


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
