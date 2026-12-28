import os
from flask import Blueprint, current_app, flash, redirect, render_template, request, send_file, url_for
from app.core.config.settings import Config
from app.core.security.decorators import current_school_id, roles_required
from app.core.runtime.extensions import db
from app.core.security.rbac import RBAC_MODULES, RBAC_ROLES, get_rbac_matrix, reset_rbac_matrix, save_rbac_matrix
from app.core.runtime.toggles import TOGGLE_GROUPS, get_feature_toggles, get_library_fine_rate, save_feature_toggles, save_library_fine_rate
from app.models import AuditLog, Permission, Role, School, User
from app.services.system.audit_service import log_audit
from app.services.messaging.channels import get_whatsapp_gateway_status, send_email, send_whatsapp

settings_bp = Blueprint("settings", __name__, url_prefix="/admin/settings")


@settings_bp.route("/", methods=["GET", "POST"])
@roles_required("school_admin")
def index():
    sid = current_school_id()
    school = db.session.get(School, sid)
    if request.method == "POST":
        action = request.form.get("action")
        if action == "update_toggles":
            prev_ts = bool(get_feature_toggles(sid).get("enable_test_sessions", False))
            save_feature_toggles(sid, request.form)
            new_ts = "enable_test_sessions" in request.form
            if prev_ts != new_ts:
                log_audit(
                    "TOGGLE_TEST_SESSIONS",
                    "Setting",
                    sid,
                    f"Global Test Sessions toggled {'ON' if new_ts else 'OFF'} (existing session data preserved)",
                )
            log_audit("UPDATE", "Settings", sid, "Updated module and automation ON/OFF toggles")
            flash("Module and automation switches updated.", "success")
        elif action == "update_rbac":
            save_rbac_matrix(sid, request.form)
            log_audit("UPDATE", "RBAC", sid, "Updated role-based access permissions")
            flash("Role permissions (RBAC) saved successfully.", "success")
        elif action == "reset_rbac":
            reset_rbac_matrix(sid)
            log_audit("RESET", "RBAC", sid, "Reset RBAC permissions to defaults")
            flash("Role permissions reset to recommended defaults.", "info")
        elif action == "update_profile":
            school.name = request.form.get("name", school.name).strip()
            school.tagline = request.form.get("tagline", school.tagline).strip()
            school.address = request.form.get("address", school.address).strip()
            school.phone = request.form.get("phone", school.phone).strip()
            school.email = request.form.get("email", school.email).strip()
            school.website = request.form.get("website", school.website).strip()
            school.theme_color = request.form.get("theme_color", school.theme_color).strip()
            school.sidebar_color = request.form.get("sidebar_color", school.sidebar_color).strip()
            school.academic_year_label = request.form.get("academic_year_label", school.academic_year_label).strip()
            school.timings = request.form.get("timings", school.timings).strip()
            if "library_fine_per_day" in request.form:
                save_library_fine_rate(sid, request.form.get("library_fine_per_day", 5.0))
            db.session.commit()
            log_audit("UPDATE", "School", school.id, "Updated school profile and theme")
            flash("School settings saved.", "success")
        elif action == "test_whatsapp":
            phone = request.form.get("test_phone", school.phone).strip()
            send_whatsapp(sid, phone, f"Test notification from {school.name} via VidyaSetu.", template_code="system_test", recipient_name="Admin Test")
            flash("Test WhatsApp notification triggered. Check Message Logs for status.", "info")
        elif action == "test_email":
            to_email = request.form.get("test_email", school.email).strip()
            log, _ = send_email(
                sid,
                to_email,
                f"Test Email from {school.name} (VidyaSetu)",
                f"Hello from {school.name}! Your MailSetu transactional email integration is active.",
                template_code="mailsetu_test",
                recipient_name="Admin Test",
            )
            flash(f"Test Email triggered via MailSetu (Status: {log.status if log else 'Skipped'}). Check Message Logs.", "info")
        elif action == "add_user":
            email = request.form.get("email", "").strip().lower()
            if User.query.filter_by(email=email).first():
                flash("Email already exists.", "danger")
            else:
                u = User(
                    school_id=sid,
                    role_id=request.form.get("role_id", type=int),
                    full_name=request.form.get("full_name", "").strip(),
                    username=email.split("@")[0].lower(),
                    email=email,
                    phone=request.form.get("phone", "").strip(),
                )
                u.set_password(request.form.get("password", "vidyasetu123"))
                db.session.add(u)
                db.session.commit()
                log_audit("CREATE", "User", u.id, f"Created user {u.email}")
                flash(f"User {u.full_name} created.", "success")
        return redirect(url_for("settings.index"))

    roles = Role.query.filter(Role.slug != "parent").order_by(Role.name.asc()).all()
    users = [u for u in User.query.filter_by(school_id=sid).all() if u.role_slug != "parent"]
    permissions = Permission.query.all()
    audit_logs = AuditLog.query.filter_by(school_id=sid).order_by(AuditLog.created_at.desc()).limit(35).all()
    whatsapp_status = get_whatsapp_gateway_status()
    integrations = {
        "whatsapp_gateway": Config.whatsapp_live(),
        "upi_gateway": Config.upi_gateway_live(),
        "mailsetu": Config.mailsetu_live(),
        "smtp": Config.smtp_live(),
        "sms": Config.sms_live(),
    }
    return render_template(
        "admin/settings.html",
        school=school,
        users=users,
        roles=roles,
        permissions=permissions,
        audit_logs=audit_logs,
        whatsapp_status=whatsapp_status,
        integrations=integrations,
        toggle_groups=TOGGLE_GROUPS,
        current_toggles=get_feature_toggles(sid),
        rbac_roles=RBAC_ROLES,
        rbac_modules=RBAC_MODULES,
        rbac_matrix=get_rbac_matrix(sid),
        library_fine_per_day=get_library_fine_rate(sid),
    )


@settings_bp.route("/backup")
@roles_required("school_admin")
def download_backup():
    db_uri = current_app.config["SQLALCHEMY_DATABASE_URI"]
    if db_uri.startswith("sqlite:///"):
        db_path = db_uri.replace("sqlite:///", "", 1)
        if os.path.exists(db_path):
            log_audit("BACKUP", "Database", current_school_id(), "Downloaded SQLite backup")
            return send_file(db_path, as_attachment=True, download_name="vidyasetu_backup.db")
    flash("Direct file backup is available for SQLite databases; use pg_dump for PostgreSQL.", "info")
    return redirect(url_for("settings.index"))
