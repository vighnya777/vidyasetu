from flask import request
from flask_login import current_user
from app.core.runtime.extensions import db
from app.models import AuditLog


def log_audit(action: str, entity: str, entity_id="", details="", school_id=None, commit: bool = True):
    uid = current_user.id if current_user and current_user.is_authenticated else None
    uname = current_user.full_name if current_user and current_user.is_authenticated else "System"
    sid = school_id or (current_user.school_id if current_user and current_user.is_authenticated else None)
    ip = ""
    try:
        fwd = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        ip = (fwd or request.remote_addr or "")[:60]
    except RuntimeError:
        pass
    entry = AuditLog(
        school_id=sid,
        user_id=uid,
        user_name=uname,
        action=action,
        entity=entity,
        entity_id=str(entity_id or ""),
        details=str(details or "")[:500],
        ip_address=ip,
    )
    db.session.add(entry)
    if commit:
        db.session.commit()
    return entry
