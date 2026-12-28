import re
from datetime import datetime, timedelta
from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func
from app.core.runtime.extensions import db
from app.core.security.decorators import current_school_id, roles_required
from app.models import (
    Admission,
    AttendanceStudent,
    AuditLog,
    Document,
    Invoice,
    ProfileAuditLog,
    QuizAttempt,
    ReportCard,
    Role,
    SchoolClass,
    Section,
    Student,
    User,
)
from app.services.identity.profile_service import (
    BLOOD_GROUPS,
    GENDERS,
    get_user_profile_data,
    remove_profile_photo,
    save_profile_fields,
    save_profile_photo,
    validate_contact_form,
    validate_personal_form,
)
from app.services.security.rate_limit_service import unlock_user_account
from app.services.system.audit_service import log_audit

users_bp = Blueprint("users", __name__, url_prefix="/admin/users")

PRESET_DURATIONS = {
    "15m": ("15 Minutes", timedelta(minutes=15)),
    "1h": ("1 Hour", timedelta(hours=1)),
    "6h": ("6 Hours", timedelta(hours=6)),
    "24h": ("24 Hours", timedelta(hours=24)),
    "7d": ("7 Days", timedelta(days=7)),
    "30d": ("30 Days", timedelta(days=30)),
}


def _parse_custom_dt_to_utc(raw: str):
    """Parse HTML datetime-local input (assumed IST +05:30) and return naive UTC datetime."""
    val = (raw or "").strip()
    if not val:
        return None
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt_ist = datetime.strptime(val, fmt)
            return dt_ist - timedelta(hours=5, minutes=30)
        except ValueError:
            continue
    return None


def _can_manage_target(actor: User, target: User) -> tuple:
    if not target:
        return False, "User not found."
    if target.id == actor.id:
        return False, "You cannot ban, deactivate, or convert your own active admin account."
    if target.role_slug == "super_admin" and actor.role_slug != "super_admin":
        return False, "Only a Super Admin can modify a Super Admin account."
    return True, ""


def _clear_expired_bans(users_list):
    now = datetime.utcnow()
    dirty = False
    for u in users_list:
        if u.is_banned and u.banned_until and u.banned_until <= now:
            u.is_banned = False
            u.banned_until = None
            u.ban_reason = ""
            u.banned_at = None
            dirty = True
    if dirty:
        db.session.commit()


def _next_admission_no(sid: int) -> str:
    yr = datetime.utcnow().year
    count = Student.query.filter_by(school_id=sid).count() + 1
    while True:
        cand = f"ADM-{yr}-{1100 + count}"
        if not Student.query.filter_by(admission_no=cand).first():
            return cand
        count += 1


def _next_roll_no(sid: int, class_id: int) -> str:
    count = Student.query.filter_by(school_id=sid, class_id=class_id).count() + 1
    while True:
        cand = str(1100 + count)
        if not Student.query.filter_by(school_id=sid, class_id=class_id, roll_number=cand).first():
            return cand
        count += 1


@users_bp.route("", methods=["GET", "POST"])
@users_bp.route("/", methods=["GET", "POST"])
@roles_required("super_admin", "school_admin")
def index():
    sid = current_school_id()
    roles_q = Role.query
    if current_user.role_slug != "super_admin":
        roles_q = roles_q.filter_by(school_id=sid)
    roles = roles_q.filter(Role.slug != "parent").order_by(Role.name.asc()).all()
    if not roles:
        roles = Role.query.filter(Role.slug != "parent").order_by(Role.name.asc()).all()

    classes = SchoolClass.query.filter_by(school_id=sid).order_by(SchoolClass.numeric_order.asc()).all()
    sections = Section.query.filter_by(school_id=sid).order_by(Section.name.asc()).all()

    if request.method == "POST":
        action = (request.form.get("action") or "").strip()
        user_id = request.form.get("user_id", type=int)

        if action == "create_user":
            full_name = (request.form.get("full_name") or "").strip()
            email = (request.form.get("email") or "").strip().lower()
            username = (request.form.get("username") or "").strip().lower()
            phone = (request.form.get("phone") or "").strip()
            password = request.form.get("password") or ""
            role_id = request.form.get("role_id", type=int)

            if not full_name or not email or not password or not role_id:
                flash("Full name, email, password, and role are required.", "danger")
                return redirect(url_for("users.index"))
            if len(password) < 8 or not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
                flash("Password must be at least 8 characters with both letters and numbers.", "danger")
                return redirect(url_for("users.index"))
            if User.query.filter(func.lower(User.email) == email).first():
                flash(f"An account with email '{email}' already exists.", "warning")
                return redirect(url_for("users.index"))
            if not username:
                base = re.sub(r"[^a-z0-9_]", "", email.split("@")[0].lower()) or "user"
                username = base
                idx = 1
                while User.query.filter(func.lower(User.username) == username).first():
                    username = f"{base}{idx}"
                    idx += 1
            elif User.query.filter(func.lower(User.username) == username).first():
                flash(f"Username '{username}' is already taken.", "warning")
                return redirect(url_for("users.index"))

            role_obj = db.session.get(Role, role_id)
            if not role_obj:
                flash("Selected role not found.", "danger")
                return redirect(url_for("users.index"))
            if role_obj.slug == "super_admin" and current_user.role_slug != "super_admin":
                flash("Only a Super Admin can create a Super Admin account.", "danger")
                return redirect(url_for("users.index"))

            new_u = User(
                school_id=sid,
                role_id=role_obj.id,
                full_name=full_name,
                username=username,
                email=email,
                phone=phone,
                email_verified=bool(request.form.get("email_verified", "1")),
                is_active=True,
            )
            new_u.set_password(password)
            db.session.add(new_u)
            db.session.commit()
            log_audit("USER_CREATED", "User", new_u.id, f"Created {new_u.email} ({role_obj.slug})", school_id=sid)
            flash(f"Created user account for {new_u.full_name} ({role_obj.name}).", "success")
            return redirect(url_for("users.index"))

        # Actions targeting an existing user
        tq = User.query.filter_by(id=user_id)
        if current_user.role_slug != "super_admin":
            tq = tq.filter_by(school_id=sid)
        target = tq.first()
        ok, err_msg = _can_manage_target(current_user, target)

        if action == "convert_to_student":
            if not ok:
                flash(err_msg, "danger")
                return redirect(url_for("users.index"))
            class_id = request.form.get("class_id", type=int)
            section_id = request.form.get("section_id", type=int)
            roll_no = (request.form.get("roll_number") or "").strip()
            adm_no = (request.form.get("admission_no") or "").strip()
            gender = (request.form.get("gender") or "Male").strip()

            cls_obj = SchoolClass.query.filter_by(id=class_id, school_id=sid).first() if class_id else None
            if not cls_obj:
                flash("Please select a valid Class to enroll this user as a Student.", "danger")
                return redirect(url_for("users.index"))
            sec_obj = Section.query.filter_by(id=section_id, school_id=sid, class_id=cls_obj.id).first() if section_id else None
            if not sec_obj:
                sec_obj = Section.query.filter_by(school_id=sid, class_id=cls_obj.id).order_by(Section.name.asc()).first()
            if not sec_obj:
                sec_obj = Section(school_id=sid, class_id=cls_obj.id, name="A")
                db.session.add(sec_obj)
                db.session.flush()

            st_role = Role.query.filter_by(school_id=sid, slug="student").first() or Role.query.filter_by(slug="student").first()
            if not st_role:
                flash("Student role not found in database.", "danger")
                return redirect(url_for("users.index"))

            parts = (target.full_name or "Student").strip().split(" ", 1)
            first_name = parts[0][:100]
            last_name = (parts[1] if len(parts) > 1 else "")[:100]

            existing_st = Student.query.filter_by(school_id=sid, user_id=target.id).first()
            if existing_st:
                existing_st.class_id = cls_obj.id
                existing_st.section_id = sec_obj.id
                if roll_no:
                    existing_st.roll_number = roll_no
                if gender:
                    existing_st.gender = gender
                existing_st.status = "Active"
                target.role = st_role
                target.role_id = st_role.id
                db.session.commit()
                log_audit(
                    "USER_CONVERTED_TO_STUDENT",
                    "User",
                    target.id,
                    f"Updated student enrollment for {target.email}: {cls_obj.name}-{sec_obj.name}, Roll {existing_st.roll_number}",
                    school_id=sid,
                )
                flash(f"Updated {target.full_name} as Student ({cls_obj.name} - {sec_obj.name}, Roll {existing_st.roll_number}).", "success")
            else:
                if not adm_no:
                    adm_no = _next_admission_no(sid)
                elif Student.query.filter_by(admission_no=adm_no).first():
                    flash(f"Admission number '{adm_no}' already exists.", "warning")
                    return redirect(url_for("users.index"))
                if not roll_no:
                    roll_no = _next_roll_no(sid, cls_obj.id)

                new_st = Student(
                    school_id=sid,
                    user_id=target.id,
                    admission_no=adm_no,
                    roll_number=roll_no,
                    first_name=first_name,
                    last_name=last_name,
                    gender=gender,
                    class_id=cls_obj.id,
                    section_id=sec_obj.id,
                    status="Active",
                )
                target.role = st_role
                target.role_id = st_role.id
                target.is_active = True
                target.email_verified = True
                db.session.add(new_st)
                db.session.commit()
                log_audit(
                    "USER_CONVERTED_TO_STUDENT",
                    "User",
                    target.id,
                    f"Converted {target.email} -> Student ({adm_no}, {cls_obj.name}-{sec_obj.name}, Roll {roll_no})",
                    school_id=sid,
                )
                flash(f"Converted {target.full_name} into an enrolled Student ({cls_obj.name} - {sec_obj.name}, Roll {roll_no}, Adm {adm_no}).", "success")

        elif action == "ban_user":
            if not ok:
                flash(err_msg, "danger")
                return redirect(url_for("users.index"))
            mode = (request.form.get("ban_mode") or "permanent").strip()
            reason = (request.form.get("ban_reason") or "").strip()[:255] or "Suspended by administrator"

            if mode == "permanent":
                target.is_banned = True
                target.banned_until = None
                target.ban_reason = reason
                target.banned_at = datetime.utcnow()
                target.banned_by_id = current_user.id
                db.session.commit()
                log_audit("USER_BANNED", "User", target.id, f"Permanent ban: {reason}", school_id=sid)
                flash(f"{target.full_name} has been permanently banned.", "warning")
            elif mode == "preset":
                preset_key = (request.form.get("preset_duration") or "24h").strip()
                label, delta = PRESET_DURATIONS.get(preset_key, PRESET_DURATIONS["24h"])
                target.is_banned = True
                target.banned_until = datetime.utcnow() + delta
                target.ban_reason = reason
                target.banned_at = datetime.utcnow()
                target.banned_by_id = current_user.id
                db.session.commit()
                log_audit("USER_TEMP_BANNED", "User", target.id, f"Time ban ({label}): {reason}", school_id=sid)
                flash(f"{target.full_name} is temporarily banned for {label}.", "warning")
            elif mode == "custom":
                until_utc = _parse_custom_dt_to_utc(request.form.get("custom_until"))
                if not until_utc or until_utc <= datetime.utcnow():
                    flash("Please pick a valid future date & time for the custom time ban.", "danger")
                    return redirect(url_for("users.index"))
                target.is_banned = True
                target.banned_until = until_utc
                target.ban_reason = reason
                target.banned_at = datetime.utcnow()
                target.banned_by_id = current_user.id
                db.session.commit()
                until_ist = (until_utc + timedelta(hours=5, minutes=30)).strftime("%d %b %Y, %I:%M %p IST")
                log_audit("USER_TEMP_BANNED", "User", target.id, f"Custom time ban until {until_ist}: {reason}", school_id=sid)
                flash(f"{target.full_name} is banned until {until_ist}.", "warning")
            else:
                flash("Invalid ban mode selected.", "danger")

        elif action == "unban_user":
            if not target:
                flash("User not found.", "danger")
            else:
                target.is_banned = False
                target.banned_until = None
                target.ban_reason = ""
                target.banned_at = None
                target.banned_by_id = None
                db.session.commit()
                log_audit("USER_UNBANNED", "User", target.id, f"Unbanned {target.email}", school_id=sid)
                flash(f"{target.full_name} has been unbanned and can sign in again.", "success")

        elif action == "unlock_account":
            if not target:
                flash("User not found.", "danger")
            else:
                unlock_user_account(target, current_user)
                flash(f"Unlocked login lockout for {target.full_name}. They can sign in again immediately.", "success")

        elif action == "toggle_active":
            if not ok:
                flash(err_msg, "danger")
            else:
                target.is_active = not target.is_active
                db.session.commit()
                state = "activated" if target.is_active else "deactivated"
                log_audit("USER_STATUS_CHANGED", "User", target.id, f"{target.email} {state}", school_id=sid)
                flash(f"{target.full_name} account {state}.", "success")

        elif action == "change_role":
            if not ok:
                flash(err_msg, "danger")
            else:
                new_role_id = request.form.get("role_id", type=int)
                new_role = db.session.get(Role, new_role_id)
                if not new_role:
                    flash("Role not found.", "danger")
                elif new_role.slug == "super_admin" and current_user.role_slug != "super_admin":
                    flash("Only a Super Admin can assign the Super Admin role.", "danger")
                else:
                    old_name = target.role.name if target.role else "Unknown"
                    target.role = new_role
                    target.role_id = new_role.id
                    db.session.commit()
                    log_audit("USER_ROLE_CHANGED", "User", target.id, f"{target.email}: {old_name} -> {new_role.name}", school_id=sid)
                    flash(f"Updated {target.full_name}'s role to {new_role.name}.", "success")

        elif action == "verify_email":
            if not target:
                flash("User not found.", "danger")
            else:
                target.email_verified = True
                db.session.commit()
                log_audit("USER_EMAIL_VERIFIED", "User", target.id, f"Manually verified {target.email}", school_id=sid)
                flash(f"Marked {target.email} as verified.", "success")

        elif action == "reset_password":
            if not target:
                flash("User not found.", "danger")
            elif target.role_slug == "super_admin" and current_user.role_slug != "super_admin":
                flash("Only a Super Admin can reset a Super Admin password.", "danger")
            else:
                new_pwd = request.form.get("new_password") or ""
                if len(new_pwd) < 8 or not re.search(r"[A-Za-z]", new_pwd) or not re.search(r"\d", new_pwd):
                    flash("New password must be at least 8 characters with both letters and numbers.", "danger")
                else:
                    target.set_password(new_pwd)
                    db.session.commit()
                    log_audit("USER_PASSWORD_RESET", "User", target.id, f"Admin reset password for {target.email}", school_id=sid)
                    flash(f"Password updated for {target.full_name}.", "success")

        return redirect(url_for("users.index"))

    # GET: listing, search & filters
    q_text = (request.args.get("q") or "").strip()
    role_filter = (request.args.get("role") or "all").strip()
    status_filter = (request.args.get("status") or "all").strip()

    base_q = User.query
    if current_user.role_slug != "super_admin":
        base_q = base_q.filter_by(school_id=sid)
    all_users = [u for u in base_q.order_by(User.created_at.desc()).all() if u.role_slug != "parent"]
    _clear_expired_bans(all_users)

    student_map = {
        s.user_id: s
        for s in Student.query.filter(Student.school_id == sid, Student.user_id.isnot(None)).all()
    }

    total_users = len(all_users)
    active_count = sum(1 for u in all_users if u.is_active and not u.is_currently_banned())
    perm_ban_count = sum(1 for u in all_users if u.ban_type == "permanent")
    temp_ban_count = sum(1 for u in all_users if u.ban_type == "temp")
    enrolled_student_count = sum(1 for u in all_users if u.id in student_map)

    filtered = []
    q_low = q_text.lower()
    for u in all_users:
        if q_low:
            st_obj = student_map.get(u.id)
            hay = f"{u.full_name} {u.email} {u.username or ''} {u.phone or ''} {st_obj.roll_number if st_obj else ''} {st_obj.admission_no if st_obj else ''}".lower()
            if q_low not in hay:
                continue
        if role_filter != "all" and u.role_slug != role_filter:
            continue
        if status_filter == "active" and (not u.is_active or u.is_currently_banned()):
            continue
        elif status_filter == "banned" and not u.is_currently_banned():
            continue
        elif status_filter == "perm_banned" and u.ban_type != "permanent":
            continue
        elif status_filter == "temp_banned" and u.ban_type != "temp":
            continue
        elif status_filter == "inactive" and u.is_active:
            continue
        elif status_filter == "not_enrolled" and u.id in student_map:
            continue
        filtered.append(u)

    if request.args.get("export") == "csv":
        import csv as _csv
        import io as _io
        from flask import Response as _Resp
        buf = _io.StringIO()
        w = _csv.writer(buf)
        w.writerow([
            "Full Name", "Email", "Username", "Phone", "Role",
            "Enrollment", "Status", "Ban Info", "Email Verified", "Last Login (IST)",
        ])
        for u in filtered:
            st_obj = student_map.get(u.id)
            enroll = f"{st_obj.school_class.name if st_obj.school_class else ''}-{st_obj.section.name if st_obj.section else ''} (Roll {st_obj.roll_number})" if st_obj else ""
            banned = u.is_currently_banned()
            status_lbl = "Banned" if banned else ("Active" if u.is_active else "Inactive")
            ban_lbl = f"{u.ban_type}: {u.ban_reason}" if banned else ""
            ll_ist = (u.last_login_at + timedelta(hours=5, minutes=30)).strftime("%d %b %Y %I:%M %p IST") if u.last_login_at else "Never"
            w.writerow([
                u.full_name, u.email, u.username or "", u.phone or "",
                u.role.name if u.role else "", enroll, status_lbl, ban_lbl,
                "Yes" if u.email_verified else "No", ll_ist,
            ])
        return _Resp(
            buf.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": 'attachment; filename="vidyasetu-users.csv"'},
        )

    recent_audit = (
        AuditLog.query.filter(
            AuditLog.entity == "User",
            AuditLog.school_id == sid if current_user.role_slug != "super_admin" else True,
        )
        .order_by(AuditLog.created_at.desc())
        .limit(15)
        .all()
    )

    return render_template(
        "admin/users.html",
        users=filtered,
        student_map=student_map,
        roles=roles,
        classes=classes,
        sections=sections,
        q_text=q_text,
        role_filter=role_filter,
        status_filter=status_filter,
        total_users=total_users,
        active_count=active_count,
        perm_ban_count=perm_ban_count,
        temp_ban_count=temp_ban_count,
        enrolled_student_count=enrolled_student_count,
        recent_audit=recent_audit,
        preset_durations=PRESET_DURATIONS,
    )


@users_bp.route("/<int:user_id>", methods=["GET", "POST"])
@roles_required("super_admin", "school_admin")
def detail(user_id):
    sid = current_school_id()
    tq = User.query.filter_by(id=user_id)
    if current_user.role_slug != "super_admin":
        tq = tq.filter_by(school_id=sid)
    target = tq.first()
    if not target:
        flash("User not found.", "danger")
        return redirect(url_for("users.index"))

    roles_q = Role.query
    if current_user.role_slug != "super_admin":
        roles_q = roles_q.filter_by(school_id=sid)
    roles = roles_q.filter(Role.slug != "parent").order_by(Role.name.asc()).all() or Role.query.filter(Role.slug != "parent").order_by(Role.name.asc()).all()
    classes = SchoolClass.query.filter_by(school_id=sid).order_by(SchoolClass.numeric_order.asc()).all()
    sections = Section.query.filter_by(school_id=sid).order_by(Section.name.asc()).all()

    if request.method == "POST":
        action = (request.form.get("action") or "save_all").strip()
        if target.role_slug == "super_admin" and current_user.role_slug != "super_admin":
            flash("Only a Super Admin can modify a Super Admin account.", "danger")
            return redirect(url_for("users.detail", user_id=target.id))

        if action == "upload_photo":
            ok, msg = save_profile_photo(target, current_user, request.files.get("profile_photo"))
            flash(msg, "success" if ok else "danger")
            return redirect(url_for("users.detail", user_id=target.id))

        if action == "remove_photo":
            ok, msg = remove_profile_photo(target, current_user)
            flash(msg, "success" if ok else "danger")
            return redirect(url_for("users.detail", user_id=target.id))

        if action == "unlock_account":
            unlock_user_account(target, current_user)
            flash(f"Unlocked login lockout for {target.full_name}. They can sign in again immediately.", "success")
            return redirect(url_for("users.detail", user_id=target.id))

        # Full two-way admin profile update (including locked fields)
        p_clean, p_err = validate_personal_form(request.form, is_student=True)
        c_clean, c_err = validate_contact_form(request.form)
        all_err = {**p_err, **c_err}
        if all_err:
            for msg in all_err.values():
                flash(msg, "danger")
            return redirect(url_for("users.detail", user_id=target.id))

        updates = {**p_clean, **c_clean}
        for _legacy_k in ("father_name", "mother_name", "guardian_name"):
            if _legacy_k not in request.form:
                updates.pop(_legacy_k, None)
        updates["username"] = (request.form.get("username") or "").strip()
        updates["email"] = (request.form.get("email") or "").strip()
        if request.form.get("role_id", type=int):
            updates["role_id"] = request.form.get("role_id", type=int)
        if target.id != current_user.id:
            updates["is_active"] = request.form.get("is_active") == "1"
        if request.form.get("class_id", type=int):
            updates["class_id"] = request.form.get("class_id", type=int)
        if request.form.get("section_id", type=int):
            updates["section_id"] = request.form.get("section_id", type=int)
        if "roll_number" in request.form:
            updates["roll_number"] = (request.form.get("roll_number") or "").strip()
        if "admission_no" in request.form:
            updates["admission_no"] = (request.form.get("admission_no") or "").strip()
        if "gr_number" in request.form:
            updates["gr_number"] = (request.form.get("gr_number") or "").strip()
        if "student_status" in request.form:
            updates["student_status"] = (request.form.get("student_status") or "").strip()

        ok, err, count = save_profile_fields(target, current_user, updates, allow_locked=True)
        if not ok:
            flash(err, "danger")
        else:
            flash("User profile updated successfully.", "success")
        return redirect(url_for("users.detail", user_id=target.id))

    profile = get_user_profile_data(target)
    st = profile["student"]

    # Live academic, admission, document, fee, attendance & exam summaries
    admission = None
    documents = []
    invoices = []
    fee_summary = {"billed": 0.0, "paid": 0.0, "due": 0.0}
    att_summary = {"total": 0, "present": 0, "pct": 0.0}
    quiz_attempts = []
    report_cards = []

    if st:
        admission = (
            Admission.query.filter_by(school_id=sid, approved_student_id=st.id)
            .order_by(Admission.id.desc())
            .first()
        )
        documents = (
            Document.query.filter_by(school_id=sid, entity_type="student", entity_id=st.id)
            .order_by(Document.created_at.desc())
            .all()
        )
        if admission:
            adm_docs = (
                Document.query.filter_by(school_id=sid, entity_type="admission", entity_id=admission.id)
                .order_by(Document.created_at.desc())
                .all()
            )
            documents.extend(adm_docs)
        invoices = (
            Invoice.query.filter_by(school_id=sid, student_id=st.id)
            .order_by(Invoice.created_at.desc())
            .all()
        )
        fee_summary["billed"] = sum(float(i.total_amount or 0) for i in invoices)
        fee_summary["paid"] = sum(float(i.paid_amount or 0) for i in invoices)
        fee_summary["due"] = sum(float(i.balance_due or 0) for i in invoices)

        att_rows = AttendanceStudent.query.filter_by(school_id=sid, student_id=st.id).all()
        att_summary["total"] = len(att_rows)
        att_summary["present"] = sum(1 for a in att_rows if (a.status or "").lower() in ("present", "late"))
        att_summary["pct"] = round((att_summary["present"] / att_summary["total"]) * 100, 1) if att_summary["total"] else 0.0

        quiz_attempts = (
            QuizAttempt.query.filter_by(school_id=sid, student_id=st.id)
            .order_by(QuizAttempt.created_at.desc())
            .limit(15)
            .all()
        )
        report_cards = (
            ReportCard.query.filter_by(school_id=sid, student_id=st.id)
            .order_by(ReportCard.created_at.desc())
            .limit(10)
            .all()
        )
    else:
        admission = (
            Admission.query.filter(
                Admission.school_id == sid,
                func.lower(Admission.parent_email) == (target.email or "").lower(),
            )
            .order_by(Admission.id.desc())
            .first()
        )
        if admission:
            documents = (
                Document.query.filter_by(school_id=sid, entity_type="admission", entity_id=admission.id)
                .order_by(Document.created_at.desc())
                .all()
            )

    history = (
        ProfileAuditLog.query.filter_by(user_id=target.id)
        .order_by(ProfileAuditLog.created_at.desc())
        .limit(50)
        .all()
    )

    return render_template(
        "admin/user_detail.html",
        profile=profile,
        target=target,
        roles=roles,
        classes=classes,
        sections=sections,
        blood_groups=BLOOD_GROUPS,
        genders=GENDERS,
        admission=admission,
        documents=documents,
        invoices=invoices,
        fee_summary=fee_summary,
        att_summary=att_summary,
        quiz_attempts=quiz_attempts,
        report_cards=report_cards,
        history=history,
    )
