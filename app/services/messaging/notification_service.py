from datetime import datetime
from flask import g
from app.core.runtime.extensions import db
from app.core.runtime.toggles import get_feature_toggles
from app.models import InAppNotification, Student, User


def notify_user(school_id, user_id, category, title, body="", link_url="", send_email_copy=False):
    """Create an in-app notification for a single user (and optional email copy if enabled)."""
    if not school_id or not user_id:
        return None
    toggles = get_feature_toggles(school_id)
    notif = None
    if toggles.get("auto_push_notifications", True):
        notif = InAppNotification(
            school_id=school_id,
            user_id=user_id,
            category=(category or "general")[:40],
            title=(title or "Notification")[:180],
            body=(body or "").strip(),
            link_url=(link_url or "")[:255],
            is_read=False,
        )
        db.session.add(notif)
        db.session.commit()

    if send_email_copy and toggles.get("auto_email_notifications", True):
        try:
            u = db.session.get(User, user_id)
            if u and u.email:
                from app.services.messaging.channels import send_email
                send_email(
                    school_id,
                    u.email,
                    title,
                    body or title,
                    template_code=f"notif_{category}",
                    recipient_name=u.full_name,
                )
        except Exception:
            pass
    return notif


def notify_class_students(school_id, class_id, category, title, body="", link_url="", send_email_copy=False):
    """Batch-create in-app notifications for all active students in a class."""
    if not school_id or not class_id:
        return 0
    toggles = get_feature_toggles(school_id)
    students = Student.query.filter_by(school_id=school_id, class_id=class_id, status="Active").all()
    user_ids = list({s.user_id for s in students if s.user_id})
    if not user_ids:
        return 0
    if toggles.get("auto_push_notifications", True):
        rows = [
            InAppNotification(
                school_id=school_id,
                user_id=uid,
                category=(category or "general")[:40],
                title=(title or "Notification")[:180],
                body=(body or "").strip(),
                link_url=(link_url or "")[:255],
                is_read=False,
            )
            for uid in user_ids
        ]
        db.session.bulk_save_objects(rows)
        db.session.commit()
    if send_email_copy and toggles.get("auto_email_notifications", True):
        try:
            from app.services.messaging.channels import send_email
            users = User.query.filter(User.id.in_(user_ids)).all()
            for u in users:
                if u.email:
                    send_email(
                        school_id,
                        u.email,
                        title,
                        body or title,
                        template_code=f"notif_{category}",
                        recipient_name=u.full_name,
                    )
        except Exception:
            pass
    return len(user_ids)


def notify_school_students(school_id, category, title, body="", link_url=""):
    """Batch-create in-app notifications for all active students in a school."""
    if not school_id:
        return 0
    toggles = get_feature_toggles(school_id)
    if not toggles.get("auto_push_notifications", True):
        return 0
    students = Student.query.filter_by(school_id=school_id, status="Active").all()
    user_ids = list({s.user_id for s in students if s.user_id})
    if not user_ids:
        return 0
    rows = [
        InAppNotification(
            school_id=school_id,
            user_id=uid,
            category=(category or "general")[:40],
            title=(title or "Notification")[:180],
            body=(body or "").strip(),
            link_url=(link_url or "")[:255],
            is_read=False,
        )
        for uid in user_ids
    ]
    db.session.bulk_save_objects(rows)
    db.session.commit()
    return len(user_ids)


_UNREAD_TTL_CACHE = {}
_UNREAD_TTL = 15.0


def invalidate_unread_cache(user_id=None):
    if user_id is None:
        _UNREAD_TTL_CACHE.clear()
    else:
        _UNREAD_TTL_CACHE.pop(user_id, None)


def get_unread_count(user_id):
    if not user_id:
        return 0
    cached = getattr(g, "_vs_unread_notif_count", None)
    if cached is not None:
        return cached
    import time as _t
    now = _t.monotonic()
    hit = _UNREAD_TTL_CACHE.get(user_id)
    if hit and (now - hit[0]) < _UNREAD_TTL:
        g._vs_unread_notif_count = hit[1]
        return hit[1]
    try:
        cnt = InAppNotification.query.filter_by(user_id=user_id, is_read=False).count()
    except Exception:
        cnt = 0
    _UNREAD_TTL_CACHE[user_id] = (now, cnt)
    g._vs_unread_notif_count = cnt
    return cnt
