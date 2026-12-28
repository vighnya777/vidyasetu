from flask import Flask, Response, abort, flash, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.middleware.proxy_fix import ProxyFix
from flask_login import current_user, logout_user
from app.core.config.settings import Config
from app.core.security.decorators import ADMIN_ROLES
from app.core.runtime.extensions import csrf, db, login_manager, scheduler
from app.core.security.rbac import module_for_endpoint, user_can
from app.core.runtime.toggles import get_feature_toggles
from app.models import School, User


def get_ist_greeting(ist_hour=None):
    """Return time-appropriate greeting for Asia/Kolkata (IST) hour."""
    from datetime import datetime, timedelta
    if ist_hour is None:
        ist_hour = (datetime.utcnow() + timedelta(hours=5, minutes=30)).hour
    if 5 <= ist_hour < 12:
        return "Good morning"
    if 12 <= ist_hour < 17:
        return "Good afternoon"
    if 17 <= ist_hour < 21:
        return "Good evening"
    return "Welcome back"


def create_app(config_class=Config):
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.from_object(config_class)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)

    @login_manager.user_loader
    def load_user(user_id):
        from sqlalchemy.orm import joinedload
        return User.query.options(joinedload(User.role)).filter_by(id=int(user_id)).first()

    @app.before_request
    def block_public_js_routes():
        p = (request.path or "").lower()
        if p.endswith(".js") or "/whatsapp_gateway" in p or p.startswith("/api/"):
            abort(404)

    @app.before_request
    def load_active_school():
        if request.endpoint == "static" or (request.path or "").startswith("/static/") or request.path == "/favicon.ico":
            return
        sid = None
        if current_user.is_authenticated and current_user.role_slug == "super_admin":
            sid = session.get("active_school_id") or current_user.school_id
        elif current_user.is_authenticated and current_user.school_id:
            sid = current_user.school_id
        else:
            sid = session.get("active_school_id")
        from app.core.runtime.cache import cache_get, cache_set
        ckey = f"active_school:{sid or 'default'}"
        cached_sid = cache_get(ckey)
        if cached_sid:
            school = db.session.get(School, cached_sid)
        else:
            school = db.session.get(School, sid) if sid else None
            if not school:
                school = School.query.filter_by(is_active=True).order_by(School.id.asc()).first()
            if school:
                cache_set(ckey, school.id, ttl_seconds=120.0)
        g.school = school

    @app.before_request
    def enforce_session_version():
        if request.endpoint == "static" or (request.path or "").startswith(("/static/", "/favicon.ico", "/auth/logout")):
            return
        if not current_user.is_authenticated:
            return
        cur_sv = int(getattr(current_user, "session_version", 1) or 1)
        sess_sv = session.get("sv")
        if sess_sv is not None and int(sess_sv) != cur_sv:
            logout_user()
            session.clear()
            flash("Your password was changed on another device. Please sign in again.", "warning")
            return redirect(url_for("auth.login"))
        if sess_sv is None:
            session["sv"] = cur_sv

    @app.before_request
    def enforce_user_ban():
        if request.endpoint == "static" or (request.path or "").startswith(("/static/", "/favicon.ico", "/auth/logout")):
            return
        if not current_user.is_authenticated:
            return
        if getattr(current_user, "is_banned", False):
            from datetime import datetime, timedelta
            if current_user.banned_until and current_user.banned_until <= datetime.utcnow():
                current_user.is_banned = False
                current_user.banned_until = None
                current_user.ban_reason = ""
                current_user.banned_at = None
                db.session.commit()
                return
            reason = current_user.ban_reason or "Policy violation"
            if current_user.banned_until:
                until_str = (current_user.banned_until + timedelta(hours=5, minutes=30)).strftime("%d %b %Y, %I:%M %p IST")
                msg = f"Your account is temporarily suspended until {until_str}. Reason: {reason}"
            else:
                msg = f"Your account has been permanently suspended. Reason: {reason}"
            logout_user()
            session.clear()
            flash(msg, "danger")
            return redirect(url_for("auth.login"))

    @app.before_request
    def enforce_privilege_and_rbac():
        path = request.path or ""
        if not path.startswith(("/admin", "/superadmin", "/teacher")):
            return
        if not current_user.is_authenticated:
            flash("Please sign in with an authorized staff or admin account to continue.", "info")
            return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
        if current_user.role_slug not in ADMIN_ROLES:
            abort(403)
        if not session.get("privileged_verified"):
            flash("Privilege verification required. Verify your security OTP to continue.", "warning")
            return redirect(url_for("auth.elevate"))
        if current_user.role_slug == "super_admin":
            return
        mod = module_for_endpoint(request.endpoint)
        if mod:
            sid = g.school.id if getattr(g, "school", None) else current_user.school_id
            if not user_can(current_user, mod, sid):
                flash("Access denied: your role does not have permission for this module.", "danger")
                abort(403)

    @app.after_request
    def apply_security_headers(response):
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if (request.path or "").startswith(("/student/quiz/", "/admin/smart/qr-attendance")):
            response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=(self)")
        else:
            response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; frame-ancestors 'self';",
        )
        if request.path.startswith("/static/"):
            response.headers["Cache-Control"] = "public, max-age=86400"
        elif request.path.startswith(("/admin", "/auth", "/parent", "/student", "/teacher", "/superadmin", "/profile")):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        return response

    @app.template_filter("format_math")
    def format_math_filter(text):
        import re
        s = str(text or "")
        s = re.sub(r"\bsqrt\(([^)]+)\)", lambda m: f"√({m.group(1)})" if len(m.group(1)) > 1 else f"√{m.group(1)}", s)
        s = re.sub(r"\bpi\b", "π", s)
        s = re.sub(r"\btriangle\s+([A-Z]{3})\b", r"△\1", s)
        s = s.replace(" || ", " ∥ ")
        s = re.sub(r"\^2\b", "²", s)
        s = re.sub(r"\^3\b", "³", s)
        s = s.replace("^2", "²").replace("^3", "³").replace("^4", "⁴").replace("^5", "⁵")
        s = s.replace("a1/a2", "a₁/a₂").replace("b1/b2", "b₁/b₂").replace("c1/c2", "c₁/c₂")
        return s

    def _to_ist_dt(val):
        import re
        from datetime import datetime, timedelta
        if val is None or val == "":
            return None
        if isinstance(val, str):
            raw = val.strip()
            if not raw:
                return None
            # Already formatted in IST — do not shift twice
            if raw.upper().endswith(" IST"):
                return None
            # Handle ISO/UTC strings like "2026-12-27 10:15:00 UTC", "2026-12-27T10:15:00Z", etc.
            cleaned = re.sub(r"\s*(UTC|GMT)$", "", raw, flags=re.IGNORECASE).strip()
            cleaned = cleaned.replace("Z", "").replace("z", "")
            if "+" in cleaned:
                cleaned = cleaned.split("+")[0].strip()
            for fmt in (
                "%Y-%m-%dT%H:%M:%S.%f",
                "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%d %H:%M:%S.%f",
                "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%dT%H:%M",
                "%Y-%m-%d %H:%M",
            ):
                try:
                    val = datetime.strptime(cleaned, fmt)
                    break
                except ValueError:
                    continue
            else:
                return None
        if hasattr(val, "hour"):
            return val + timedelta(hours=5, minutes=30)
        return val

    @app.template_filter("ist_dt")
    def ist_dt_filter(val, fmt="%d %b %Y, %I:%M %p IST"):
        dt = _to_ist_dt(val)
        if dt is None:
            return "—" if not val else str(val)
        try:
            return dt.strftime(fmt)
        except Exception:
            return str(val)

    @app.template_filter("ist_short")
    def ist_short_filter(val):
        dt = _to_ist_dt(val)
        if dt is None:
            return "—" if not val else str(val)
        return dt.strftime("%d %b, %I:%M %p IST")

    @app.template_filter("ist_time")
    def ist_time_filter(val):
        dt = _to_ist_dt(val)
        if dt is None:
            return "—" if not val else str(val)
        return dt.strftime("%I:%M %p IST")

    @app.template_filter("redact_otp")
    def redact_otp_filter(text, template_code=""):
        import re
        s = str(text or "")
        tc = str(template_code or "").lower()
        if "otp" in tc or "otp" in s.lower() or "verification code" in s.lower():
            return re.sub(r"\b\d{4,8}\b", "••••••", s)
        return s

    def _get_unread_notifs():
        if not getattr(current_user, "is_authenticated", False):
            return 0
        try:
            from app.services.messaging.notification_service import get_unread_count
            return get_unread_count(current_user.id)
        except Exception:
            try:
                db.session.rollback()
            except Exception:
                pass
            return 0

    @app.context_processor
    def inject_globals():
        school = getattr(g, "school", None)
        sid = school.id if school else None
        is_staff = bool(getattr(current_user, 'is_authenticated', False)) and getattr(current_user, 'role_slug', '') in ADMIN_ROLES
        return {
            "school": school,
            "toggles": get_feature_toggles(sid),
            "can": lambda mod: user_can(current_user, mod, sid),
            "is_staff_user": is_staff,
            "privileged_verified": bool(session.get("privileged_verified")),
            "mock_mode": not Config.whatsapp_live(),
            "whatsapp_live": Config.whatsapp_live(),
            "upi_gateway_live": Config.upi_gateway_live(),
            "ist_greeting": get_ist_greeting(),
            "unread_notifications_count": _get_unread_notifs(),
        }

    from app.routes.public.site.views import public_bp
    from app.routes.public.auth.views import auth_bp
    from app.routes.public.portals.views import portals_bp
    from app.routes.public.profile.views import profile_bp
    from app.routes.admin.overview.dashboard import dashboard_bp
    from app.routes.admin.enrollment.admissions import admissions_bp
    from app.routes.admin.enrollment.students import students_bp
    from app.routes.admin.academics.academics import academics_bp
    from app.routes.admin.academics.attendance import attendance_bp
    from app.routes.erp.finance.finance import finance_bp
    from app.routes.erp.academics.exams import exams_bp
    from app.routes.erp.campus.communication import communication_bp
    from app.routes.erp.campus.operations import operations_bp
    from app.routes.erp.governance.settings import settings_bp
    from app.routes.erp.governance.superadmin import superadmin_bp
    from app.routes.erp.governance.users import users_bp
    from app.routes.erp.smart.smart_suite import smart_bp
    from app.routes.erp.results import official_results_bp
    from app.routes.public.results import public_results_bp

    for bp in (
        public_bp,
        auth_bp,
        portals_bp,
        profile_bp,
        dashboard_bp,
        admissions_bp,
        students_bp,
        academics_bp,
        attendance_bp,
        finance_bp,
        exams_bp,
        communication_bp,
        operations_bp,
        settings_bp,
        superadmin_bp,
        users_bp,
        smart_bp,
        official_results_bp,
        public_results_bp,
    ):
        app.register_blueprint(bp)

    from app.core.runtime.bootstrap import ensure_database_ready
    ensure_database_ready(app)

    if app.config.get("ENABLE_SCHEDULER") and not app.config.get("TESTING") and not scheduler.running:
        from app.services.system.scheduler_jobs import run_all_daily_automations
        scheduler.add_job(
            func=run_all_daily_automations,
            args=[app],
            trigger="cron",
            hour=10,
            minute=0,
            id="vidyasetu_daily_automations",
            replace_existing=True,
        )
        def _keepwarm_db(flask_app):
            from sqlalchemy import text as _sqlt
            with flask_app.app_context():
                try:
                    db.session.execute(_sqlt("SELECT 1"))
                except Exception:
                    db.session.rollback()

        scheduler.add_job(
            func=_keepwarm_db,
            args=[app],
            trigger="interval",
            minutes=4,
            id="vidyasetu_db_keepwarm",
            replace_existing=True,
        )
        scheduler.start()


    @app.route("/healthz")
    def healthz():
        import time as _t
        from sqlalchemy import text as _sqlt
        _t0 = _t.perf_counter()
        try:
            db.session.execute(_sqlt("SELECT 1"))
            ms = round((_t.perf_counter() - _t0) * 1000, 1)
            return jsonify({"ok": True, "db": "warm", "ms": ms}), 200
        except Exception as exc:
            return jsonify({"ok": False, "error": str(exc)}), 503

    @app.route("/favicon.ico")
    def favicon():
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
            '<rect width="64" height="64" rx="14" fill="#0D3B26"/>'
            '<circle cx="32" cy="24" r="9" fill="#F59E0B"/>'
            '<rect x="14" y="34" width="17" height="14" rx="2" fill="#FFFFFF"/>'
            '<rect x="33" y="34" width="17" height="14" rx="2" fill="#FFFFFF"/>'
            '</svg>'
        )
        return Response(svg, mimetype="image/svg+xml")

    def _render_error_page(code: int, err):
        import secrets as _sec
        error_id = f"VS-{_sec.token_hex(4).upper()}" if code >= 500 else None
        if code >= 500:
            app.logger.exception(
                "[%s] Unhandled %s error on %s (user=%s): %s",
                error_id, code, request.path, getattr(current_user, "id", None), err
            )
            try:
                db.session.rollback()
            except Exception:
                pass
        is_quiz_api = request.path.startswith("/student/quiz/") and request.method == "POST" and any(
            request.path.endswith(sfx) for sfx in ("/start", "/save-progress", "/proctor-event")
        )
        if is_quiz_api and code >= 400:
            app.logger.warning(
                "MCQ API HTTP %s on %s (user=%s, ip=%s, reason=%s)",
                code,
                request.path,
                getattr(current_user, "id", None),
                request.remote_addr,
                getattr(err, "description", str(err)),
            )
        wants_json = (
            is_quiz_api
            or request.is_json
            or request.path.startswith("/webhooks/")
            or request.path.endswith("/status")
            or (request.accept_mimetypes.accept_json and not request.accept_mimetypes.accept_html)
        )
        if wants_json:
            return jsonify({
                "ok": False,
                "error": getattr(err, "description", None) or getattr(err, "name", f"HTTP {code}"),
                "code": code,
            }), code
        try:
            return render_template(f"errors/{code}.html", error=err, error_id=error_id), code
        except Exception:
            return f"<h1>HTTP {code}</h1><p><a href='/'>Back to VidyaSetu</a></p>", code

    for _err_code in (400, 401, 403, 404, 405, 429, 500, 503):
        app.register_error_handler(_err_code, lambda e, c=_err_code: _render_error_page(c, e))

    return app
