import io
import json
import os
import shutil
import subprocess
from datetime import date, datetime
from decimal import Decimal
from flask import Blueprint, current_app, flash, g, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy import inspect, text
from app.core.config.settings import Config
from app.core.runtime.extensions import db
from app.core.runtime.toggles import (
    TOGGLE_GROUPS,
    get_feature_toggles,
    get_library_fine_rate,
    save_feature_toggles,
    save_library_fine_rate,
)
from app.core.security.decorators import current_school_id, roles_required
from app.core.security.rbac import (
    RBAC_MODULES,
    RBAC_ROLES,
    get_rbac_matrix,
    reset_rbac_matrix,
    save_rbac_matrix,
)
from app.models import AuditLog, MessageLog, Role, School, Setting, User
from app.services.messaging.channels import (
    flush_queued_whatsapp,
    get_whatsapp_gateway_status,
    send_email,
    send_whatsapp,
)
from app.services.system.audit_service import log_audit

settings_bp = Blueprint("settings", __name__, url_prefix="/admin/settings")


def _detect_db_engine():
    uri = (current_app.config.get("SQLALCHEMY_DATABASE_URI") or "").strip()
    if uri.startswith("postgresql://") or uri.startswith("postgres://"):
        return ("PostgreSQL (Neon / Managed)", True)
    return ("SQLite (Local File)", False)


def _get_setting_val(school_id: int, key: str, default: str = "") -> str:
    row = Setting.query.filter_by(school_id=school_id, key=key).first()
    return row.value if row and row.value is not None else default


def _set_setting_val(school_id: int, key: str, value: str):
    row = Setting.query.filter_by(school_id=school_id, key=key).first()
    if not row:
        db.session.add(Setting(school_id=school_id, key=key, value=str(value)))
    else:
        row.value = str(value)


def _json_default(obj):
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, bytes):
        return f"<bytes:{len(obj)}>"
    return str(obj)


@settings_bp.route("/", methods=["GET", "POST"])
@roles_required("school_admin")
def index():
    sid = current_school_id()
    school = db.session.get(School, sid)

    if request.method == "POST":
        action = request.form.get("action")
        if action == "update_toggles":
            save_feature_toggles(sid, request.form)
            log_audit("update_toggles", "Setting", sid, "Updated Master ON/OFF Feature Switches")
            flash("All Master ON/OFF switches saved successfully!", "success")
        elif action == "update_rbac":
            save_rbac_matrix(sid, request.form)
            log_audit("update_rbac", "Setting", sid, "Updated RBAC role permissions matrix")
            flash("Role-Based Access Control (RBAC) permissions updated!", "success")
        elif action == "reset_rbac":
            reset_rbac_matrix(sid)
            log_audit("reset_rbac", "Setting", sid, "Reset RBAC matrix to defaults")
            flash("RBAC permissions reset to default roles.", "info")
        elif action == "update_profile":
            school.name = request.form.get("name", school.name).strip()
            school.tagline = request.form.get("tagline", school.tagline).strip()
            school.address = request.form.get("address", school.address).strip()
            school.phone = request.form.get("phone", school.phone).strip()
            school.email = request.form.get("email", school.email).strip()
            school.theme_color = request.form.get("theme_color", school.theme_color).strip() or "#059669"
            school.sidebar_color = request.form.get("sidebar_color", school.sidebar_color).strip() or "#0D3B26"
            school.academic_year_label = request.form.get("academic_year_label", school.academic_year_label).strip()
            school.timings = request.form.get("timings", school.timings).strip()
            fine_rate_raw = request.form.get("library_fine_per_day")
            if fine_rate_raw is not None and fine_rate_raw != "":
                save_library_fine_rate(sid, fine_rate_raw)
            db.session.commit()
            log_audit("update_settings", "School", sid, "Updated campus profile & branding")
            flash("Campus settings saved.", "success")
        elif action == "add_user":
            email = request.form.get("email", "").strip().lower()
            full_name = request.form.get("full_name", "").strip()
            phone = request.form.get("phone", "").strip()
            role_id = request.form.get("role_id", type=int)
            password = request.form.get("password", "vidyasetu123").strip()
            if email and full_name and role_id and not User.query.filter_by(email=email).first():
                u = User(school_id=sid, role_id=role_id, full_name=full_name, email=email, phone=phone)
                u.set_password(password)
                db.session.add(u)
                db.session.commit()
                log_audit("create_user", "User", u.id, f"Created staff user {email}")
                flash(f"Staff user {full_name} created.", "success")
            else:
                flash("Could not create user (email may already exist).", "danger")
        elif action == "test_whatsapp":
            phone = request.form.get("test_phone", "").strip() or school.phone
            log, _ = send_whatsapp(
                sid,
                phone,
                f"VidyaSetu Test Alert from {school.name}: WhatsApp gateway connection check.",
                template_code="test_alert",
                recipient_name="Admin Test",
                async_send=False,
            )
            if log and log.status == "Sent":
                flash(f"Test WhatsApp delivered to {phone}!", "success")
            else:
                flash(f"Test WhatsApp queued ({log.status if log else 'Offline'}). Connect WhatsApp gateway to flush.", "warning")
        elif action == "retry_whatsapp_queue":
            res = flush_queued_whatsapp(sid)
            log_audit("retry_whatsapp_queue", "MessageLog", sid, f"Sent={res['sent']}, Failed={res['failed']}, Remaining={res['remaining']}")
            if not res["connected"]:
                flash(res["reason"], "warning")
            elif res["sent"] > 0:
                flash(f"Flushed {res['sent']} queued WhatsApp message(s). {res['remaining']} remaining.", "success")
            else:
                flash(f"WhatsApp gateway connected. No queued messages sent ({res['remaining']} remaining).", "info")
        elif action == "check_whatsapp_status":
            st = get_whatsapp_gateway_status()
            if st.get("connected"):
                flash("WhatsApp gateway is ONLINE and ready to deliver messages.", "success")
            else:
                flash(f"WhatsApp gateway is OFFLINE ({st.get('error') or 'not configured / QR not scanned'}). Email & Bell fallback stays active.", "warning")
        elif action == "test_email":
            email_to = request.form.get("test_email", "").strip() or school.email
            send_email(
                sid,
                email_to,
                f"VidyaSetu Test Email — {school.name}",
                f"Hello,\n\nThis is a live MailSetu email test from {school.name} (VidyaSetu Campus ERP).\n\nIf you received this message, your transactional email delivery is active.",
                template_code="test_email",
                recipient_name=current_user.full_name,
            )
            flash(f"Test email triggered via MailSetu to {email_to}!", "success")
        return redirect(url_for("settings.index"))

    users = User.query.filter_by(school_id=sid).order_by(User.created_at.desc()).all()
    roles = Role.query.filter_by(school_id=sid).all()
    audits = AuditLog.query.filter_by(school_id=sid).order_by(AuditLog.created_at.desc()).limit(30).all()
    wa_status = get_whatsapp_gateway_status()
    wa_queued_count = MessageLog.query.filter(
        MessageLog.school_id == sid,
        MessageLog.channel == "WhatsApp",
        MessageLog.status.in_(["Queued (Gateway Offline)", "Queued", "Failed"]),
    ).count()
    wa_recent_logs = (
        MessageLog.query.filter_by(school_id=sid, channel="WhatsApp")
        .order_by(MessageLog.created_at.desc())
        .limit(10)
        .all()
    )
    db_engine_label, db_is_postgres = _detect_db_engine()
    last_backup_at = _get_setting_val(sid, "last_backup_at", "")
    last_backup_format = _get_setting_val(sid, "last_backup_format", "")
    last_backup_by = _get_setting_val(sid, "last_backup_by", "")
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
        audits=audits,
        whatsapp_status=wa_status,
        wa_queued_count=wa_queued_count,
        wa_recent_logs=wa_recent_logs,
        db_engine_label=db_engine_label,
        db_is_postgres=db_is_postgres,
        last_backup_at=last_backup_at,
        last_backup_format=last_backup_format,
        last_backup_by=last_backup_by,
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
    sid = current_school_id()
    uri = (current_app.config.get("SQLALCHEMY_DATABASE_URI") or "").strip()
    fmt = (request.args.get("format") or "auto").strip().lower()
    stamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
    now_label = datetime.utcnow().strftime("%d %b %Y %H:%M UTC")
    is_pg = uri.startswith("postgresql://") or uri.startswith("postgres://") or uri.startswith("postgresql+")

    def _sql_literal(v):
        if v is None:
            return "NULL"
        if isinstance(v, bool):
            return "TRUE" if v else "FALSE"
        if isinstance(v, (int, float, Decimal)):
            return str(v)
        if isinstance(v, (datetime, date)):
            return "'" + v.isoformat().replace("'", "''") + "'"
        if isinstance(v, bytes):
            return "'\\x" + v.hex() + "'"
        return "'" + str(v).replace("'", "''") + "'"

    try:
        # 1. SQLite native .db download (unless JSON or SQL explicitly requested)
        if uri.startswith("sqlite:///") and fmt not in ("json", "sql"):
            db_path = uri.replace("sqlite:///", "", 1)
            if os.path.exists(db_path):
                with open(db_path, "rb") as fh:
                    raw_bytes = fh.read()
                if not raw_bytes:
                    raise RuntimeError("SQLite database file is empty.")
                _set_setting_val(sid, "last_backup_at", now_label)
                _set_setting_val(sid, "last_backup_format", "SQLite (.db)")
                _set_setting_val(sid, "last_backup_by", current_user.full_name)
                db.session.commit()
                log_audit("download_backup", "Database", sid, f"Downloaded SQLite (.db) backup ({len(raw_bytes)} bytes)")
                return send_file(
                    io.BytesIO(raw_bytes),
                    mimetype="application/x-sqlite3",
                    as_attachment=True,
                    download_name=f"vidyasetu-sqlite-backup-{stamp}.db",
                )

        # 2. PostgreSQL SQL export (.sql) — tries pg_dump first (15s timeout), falls back to clean pure-Python SQL dump
        if is_pg and fmt != "json":
            pg_uri = uri.replace("postgresql+psycopg2://", "postgresql://", 1).replace("postgresql+psycopg://", "postgresql://", 1)
            if pg_uri.startswith("postgres://"):
                pg_uri = "postgresql://" + pg_uri[len("postgres://"):]
            pg_dump_bin = shutil.which("pg_dump")
            sql_bytes = None
            dump_mode = "PostgreSQL Logical SQL Dump (.sql)"
            if pg_dump_bin:
                try:
                    env = os.environ.copy()
                    env["PGCONNECT_TIMEOUT"] = "8"
                    proc = subprocess.run(
                        [pg_dump_bin, "--no-owner", "--no-privileges", "--clean", "--if-exists", pg_uri],
                        capture_output=True,
                        timeout=15,
                        check=False,
                        env=env,
                    )
                    if proc.returncode == 0 and proc.stdout and len(proc.stdout) > 32:
                        sql_bytes = proc.stdout
                        dump_mode = "PostgreSQL pg_dump (.sql)"
                except Exception:
                    sql_bytes = None

            if not sql_bytes:
                # Pure-Python PostgreSQL logical SQL dump (works on Neon even without pg_dump or across PG versions)
                insp = inspect(db.engine)
                table_names = sorted(insp.get_table_names())
                lines = [
                    "-- VidyaSetu Campus ERP PostgreSQL Logical Backup",
                    f"-- Exported At (UTC): {datetime.utcnow().isoformat()}Z",
                    f"-- Exported By: {current_user.email}",
                    f"-- Tables: {len(table_names)}",
                    "BEGIN;",
                    "",
                ]
                total_rows = 0
                with db.engine.connect() as conn:
                    for tbl in table_names:
                        try:
                            res = conn.execute(text(f'SELECT * FROM "{tbl}"'))
                            cols = list(res.keys())
                            rows = res.fetchall()
                            if not rows:
                                continue
                            col_list = ", ".join(f'"{c}"' for c in cols)
                            lines.append(f'-- Table: "{tbl}" ({len(rows)} rows)')
                            for row in rows:
                                vals = []
                                for c, val in zip(cols, row):
                                    if tbl == "users" and c == "password_hash":
                                        vals.append(_sql_literal("***REDACTED***"))
                                    else:
                                        vals.append(_sql_literal(val))
                                lines.append(f'INSERT INTO "{tbl}" ({col_list}) VALUES ({", ".join(vals)}) ON CONFLICT DO NOTHING;')
                                total_rows += 1
                            lines.append("")
                        except Exception:
                            continue
                lines.append("COMMIT;")
                sql_bytes = ("\n".join(lines) + "\n").encode("utf-8")
                dump_mode = f"PostgreSQL SQL Dump (.sql, {total_rows} rows)"

            if not sql_bytes or len(sql_bytes) < 20:
                raise RuntimeError("Generated SQL dump was empty.")

            _set_setting_val(sid, "last_backup_at", now_label)
            _set_setting_val(sid, "last_backup_format", dump_mode)
            _set_setting_val(sid, "last_backup_by", current_user.full_name)
            db.session.commit()
            log_audit("download_backup", "Database", sid, f"Downloaded {dump_mode} ({len(sql_bytes)} bytes)")
            return send_file(
                io.BytesIO(sql_bytes),
                mimetype="application/sql",
                as_attachment=True,
                download_name=f"vidyasetu-postgres-backup-{stamp}.sql",
            )

        # 3. Portable logical JSON snapshot (works on Neon PostgreSQL & SQLite)
        insp = inspect(db.engine)
        table_names = sorted(insp.get_table_names())
        snapshot = {
            "application": "VidyaSetu Campus ERP",
            "exported_at_utc": datetime.utcnow().isoformat() + "Z",
            "exported_by": current_user.email,
            "engine": "postgresql" if is_pg else "sqlite",
            "table_count": len(table_names),
            "tables": {},
        }
        total_rows = 0
        with db.engine.connect() as conn:
            for tbl in table_names:
                try:
                    res = conn.execute(text(f'SELECT * FROM "{tbl}"'))
                    cols = list(res.keys())
                    rows = [dict(zip(cols, r)) for r in res.fetchall()]
                    if tbl == "users":
                        for r in rows:
                            if "password_hash" in r:
                                r["password_hash"] = "***REDACTED***"
                    snapshot["tables"][tbl] = rows
                    total_rows += len(rows)
                except Exception:
                    snapshot["tables"][tbl] = []

        snapshot["total_rows"] = total_rows
        payload = json.dumps(snapshot, default=_json_default, indent=2).encode("utf-8")
        if not payload or len(payload) < 20:
            raise RuntimeError("Generated JSON snapshot was empty.")

        fmt_label = "PostgreSQL Logical Snapshot (.json)" if is_pg else "Logical Snapshot (.json)"
        _set_setting_val(sid, "last_backup_at", now_label)
        _set_setting_val(sid, "last_backup_format", fmt_label)
        _set_setting_val(sid, "last_backup_by", current_user.full_name)
        db.session.commit()
        log_audit("download_backup", "Database", sid, f"Downloaded {fmt_label} ({len(table_names)} tables, {total_rows} rows)")
        return send_file(
            io.BytesIO(payload),
            mimetype="application/json",
            as_attachment=True,
            download_name=f"vidyasetu-{snapshot['engine']}-backup-{stamp}.json",
        )
    except Exception as exc:
        db.session.rollback()
        current_app.logger.exception("Database backup failed: %s", exc)
        flash(f"Database backup failed (Last Backup timestamp not updated): {exc}", "danger")
        return redirect(url_for("settings.index"))
