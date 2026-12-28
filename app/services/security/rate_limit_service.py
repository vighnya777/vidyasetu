from datetime import datetime, timedelta
from flask import request
from app.core.runtime.extensions import db
from app.models import AuthRateLimit, Student, User
from app.services.system.audit_service import log_audit

LOGIN_MAX_FAILURES = 5
LOGIN_LOCK_MINUTES = 15


def get_client_ip() -> str:
    try:
        fwd = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        return (fwd or request.remote_addr or "unknown")[:64]
    except RuntimeError:
        return "unknown"


def format_wait_time(seconds: int) -> str:
    secs = max(1, int(seconds or 1))
    mins, rem = divmod(secs, 60)
    if mins > 0 and rem > 0:
        return f"{mins}m {rem}s"
    if mins > 0:
        return f"{mins} minute{'s' if mins != 1 else ''}"
    return f"{rem} second{'s' if rem != 1 else ''}"


def _prune_old_entries(now: datetime):
    try:
        cutoff = now - timedelta(hours=2)
        AuthRateLimit.query.filter(AuthRateLimit.created_at < cutoff).delete(synchronize_session=False)
    except Exception:
        pass


def is_rate_limited(scope: str, key: str, limit: int = 5, window_minutes: int = 15) -> tuple[bool, int]:
    """DB-backed sliding window rate limit check (safe across multiple Gunicorn workers)."""
    now = datetime.utcnow()
    cutoff = now - timedelta(minutes=window_minutes)
    rows = (
        AuthRateLimit.query.filter(
            AuthRateLimit.scope == scope,
            AuthRateLimit.key == key,
            AuthRateLimit.created_at >= cutoff,
        )
        .order_by(AuthRateLimit.created_at.asc())
        .all()
    )
    if len(rows) >= limit:
        oldest_in_window = rows[-limit].created_at
        unlock_at = oldest_in_window + timedelta(minutes=window_minutes)
        rem = max(1, int((unlock_at - now).total_seconds()))
        return True, rem
    return False, 0


def record_rate_hit(scope: str, key: str, ip: str = "", commit: bool = True):
    now = datetime.utcnow()
    _prune_old_entries(now)
    db.session.add(
        AuthRateLimit(
            scope=scope[:40],
            key=key[:255],
            ip_address=(ip or get_client_ip())[:64],
            created_at=now,
        )
    )
    if commit:
        db.session.commit()


def clear_rate_hits(scope: str, key: str, commit: bool = False):
    AuthRateLimit.query.filter_by(scope=scope, key=key).delete(synchronize_session=False)
    if commit:
        db.session.commit()


def _login_keys(identifier: str, user: User | None, ip: str) -> tuple[str, str]:
    ident_low = (identifier or "").strip().lower()
    acct_key = f"uid:{user.id}" if user else f"ident:{ident_low}"
    ip_key = f"ip:{ip}:{ident_low}"
    return acct_key, ip_key


def check_login_lockout(identifier: str, user: User | None, ip: str = "") -> tuple[bool, int, str]:
    """
    Check if login is currently locked for this account or account+IP.
    Must be called BEFORE password verification so correct passwords are also blocked during lock.
    """
    now = datetime.utcnow()
    ip_addr = ip or get_client_ip()

    if user and getattr(user, "locked_until", None):
        if user.locked_until > now:
            rem = max(1, int((user.locked_until - now).total_seconds()))
            msg = f"Too many failed login attempts. Account locked — please wait {format_wait_time(rem)} before trying again."
            return True, rem, msg
        else:
            # Lockout naturally expired -> clear stale lock
            user.locked_until = None
            user.failed_login_count = 0
            acct_key, ip_key = _login_keys(identifier, user, ip_addr)
            clear_rate_hits("login_acct", acct_key, commit=False)
            clear_rate_hits("login_ip", ip_key, commit=False)
            db.session.commit()

    acct_key, ip_key = _login_keys(identifier, user, ip_addr)
    cutoff = now - timedelta(minutes=LOGIN_LOCK_MINUTES)
    rows = (
        AuthRateLimit.query.filter(
            AuthRateLimit.created_at >= cutoff,
            db.or_(
                db.and_(AuthRateLimit.scope == "login_acct", AuthRateLimit.key == acct_key),
                db.and_(AuthRateLimit.scope == "login_ip", AuthRateLimit.key == ip_key),
            ),
        )
        .order_by(AuthRateLimit.created_at.asc())
        .all()
    )
    acct_rows = [r for r in rows if r.scope == "login_acct"]
    ip_rows = [r for r in rows if r.scope == "login_ip"]
    if len(acct_rows) >= LOGIN_MAX_FAILURES or len(ip_rows) >= LOGIN_MAX_FAILURES:
        rem_acct = max(1, int(((acct_rows[0].created_at + timedelta(minutes=LOGIN_LOCK_MINUTES)) - now).total_seconds())) if len(acct_rows) >= LOGIN_MAX_FAILURES else 0
        rem_ip = max(1, int(((ip_rows[0].created_at + timedelta(minutes=LOGIN_LOCK_MINUTES)) - now).total_seconds())) if len(ip_rows) >= LOGIN_MAX_FAILURES else 0
        rem = max(rem_acct, rem_ip, 1)
        msg = f"Too many failed login attempts. Account locked — please wait {format_wait_time(rem)} before trying again."
        return True, rem, msg

    return False, 0, ""


def record_login_failure(identifier: str, user: User | None, ip: str = "") -> tuple[bool, int, str]:
    """Record a failed login attempt in DB + AuditLog, locking the account on the 5th failure."""
    now = datetime.utcnow()
    ip_addr = ip or get_client_ip()
    acct_key, ip_key = _login_keys(identifier, user, ip_addr)

    record_rate_hit("login_acct", acct_key, ip=ip_addr, commit=False)
    record_rate_hit("login_ip", ip_key, ip=ip_addr, commit=False)

    cutoff = now - timedelta(minutes=LOGIN_LOCK_MINUTES)
    db.session.flush()
    acct_fails = AuthRateLimit.query.filter(
        AuthRateLimit.scope == "login_acct",
        AuthRateLimit.key == acct_key,
        AuthRateLimit.created_at >= cutoff,
    ).count()
    ip_fails = AuthRateLimit.query.filter(
        AuthRateLimit.scope == "login_ip",
        AuthRateLimit.key == ip_key,
        AuthRateLimit.created_at >= cutoff,
    ).count()
    fail_count = max(acct_fails, ip_fails)

    now_locked = fail_count >= LOGIN_MAX_FAILURES
    if user:
        user.failed_login_count = fail_count
        if now_locked:
            user.locked_until = now + timedelta(minutes=LOGIN_LOCK_MINUTES)

    log_audit(
        "LOGIN_FAILED",
        "User",
        user.id if user else "",
        f"Failed password login for '{(identifier or '')[:80]}' (attempt {fail_count}/{LOGIN_MAX_FAILURES}, ip={ip_addr})",
        school_id=user.school_id if user else None,
        commit=False,
    )
    db.session.commit()

    if now_locked:
        rem = LOGIN_LOCK_MINUTES * 60
        msg = f"Too many failed login attempts. Account locked for {LOGIN_LOCK_MINUTES} minutes ({format_wait_time(rem)} remaining)."
        return True, rem, msg
    return False, 0, ""


def clear_login_failures(user: User | None, identifier: str = "", ip: str = "", commit: bool = False):
    ip_addr = ip or get_client_ip()
    has_prior_fails = bool(user and ((user.failed_login_count or 0) > 0 or user.locked_until is not None))
    if user and has_prior_fails:
        user.failed_login_count = 0
        user.locked_until = None
    # Skip 3 DELETE round-trips when user has zero failed attempts (normal fast login path)
    if has_prior_fails:
        conds = []
        if user:
            conds.append(db.and_(AuthRateLimit.scope == "login_acct", AuthRateLimit.key == f"uid:{user.id}"))
        if identifier:
            ident_low = identifier.strip().lower()
            conds.append(db.and_(AuthRateLimit.scope == "login_acct", AuthRateLimit.key == f"ident:{ident_low}"))
            conds.append(db.and_(AuthRateLimit.scope == "login_ip", AuthRateLimit.key == f"ip:{ip_addr}:{ident_low}"))
        if conds:
            AuthRateLimit.query.filter(db.or_(*conds)).delete(synchronize_session=False)
    if commit:
        db.session.commit()


def unlock_user_account(target_user: User, actor_user: User) -> None:
    """Admin action: immediately clear login lockout and all failed login counters for a user."""
    target_user.failed_login_count = 0
    target_user.locked_until = None

    keys_to_clear = {f"uid:{target_user.id}"}
    idents = set()
    if target_user.email:
        idents.add(target_user.email.strip().lower())
    if target_user.username:
        idents.add(target_user.username.strip().lower())
    if target_user.phone:
        idents.add(target_user.phone.strip().lower())
    st = Student.query.filter_by(user_id=target_user.id).first()
    if st and st.roll_number:
        idents.add(st.roll_number.strip().lower())

    for ident in idents:
        keys_to_clear.add(f"ident:{ident}")

    AuthRateLimit.query.filter(
        AuthRateLimit.scope == "login_acct",
        AuthRateLimit.key.in_(list(keys_to_clear)),
    ).delete(synchronize_session=False)

    for ident in idents:
        AuthRateLimit.query.filter(
            AuthRateLimit.scope == "login_ip",
            AuthRateLimit.key.like(f"%:{ident}"),
        ).delete(synchronize_session=False)

    log_audit(
        "ACCOUNT_UNLOCKED",
        "User",
        target_user.id,
        f"Admin {actor_user.full_name} unlocked login lockout for {target_user.email}",
        school_id=target_user.school_id,
        commit=False,
    )
    db.session.commit()
