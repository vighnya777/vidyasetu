from datetime import datetime
from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from flask_login import current_user
from app.core.runtime.extensions import db
from app.core.security.decorators import current_school_id, roles_required
from app.models import InAppNotification, MessageLog, MessageTemplate, Notice, SchoolClass, Staff, Student, User
from app.services.messaging.channels import send_email, send_whatsapp, send_whatsapp_with_fallback
from app.services.system.audit_service import log_audit

communication_bp = Blueprint("communication", __name__, url_prefix="/admin/communication")

AUDIENCE_OPTIONS = [
    ("Test (Admin/QA Only)", "Test (Admin/QA Only) — Safe Preview"),
    ("Staff", "Staff & Faculty Only"),
    ("Class", "Specific Class"),
    ("All Students", "All Active Students"),
    ("Public", "Public Campus Notice Board"),
]


def _deliver_notice(sid: int, notice: Notice):
    """Deliver a published notice to the selected audience via WhatsApp + Email/Bell fallback (zero Parent table)."""
    notified = 0
    aud = (notice.audience or "Test (Admin/QA Only)").strip()
    body = f"[{g.school.name}] {notice.category} Notice: {notice.title}\n{notice.content}"

    if aud == "Test (Admin/QA Only)":
        send_whatsapp_with_fallback(
            sid,
            current_user.phone or "",
            body,
            template_code="notice_test",
            recipient_name=current_user.full_name,
            fallback_email=current_user.email,
            fallback_user_id=current_user.id,
            fallback_subject=f"[TEST NOTICE] {notice.title}",
            fallback_link="/admin/communication/",
        )
        return 1

    if aud == "Staff":
        staff_rows = Staff.query.filter_by(school_id=sid, status="Active").all()
        for stf in staff_rows:
            send_whatsapp_with_fallback(
                sid,
                stf.phone or "",
                body,
                template_code="notice_staff",
                recipient_name=stf.full_name,
                fallback_email=stf.email or "",
                fallback_user_id=stf.user_id,
                fallback_subject=f"Staff Notice: {notice.title}",
                fallback_link="/admin/communication/",
            )
            notified += 1
        return notified

    # Student-facing audiences (Class, All Students, Public)
    q = Student.query.filter_by(school_id=sid, status="Active")
    if aud == "Class" and notice.target_class_id:
        q = q.filter_by(class_id=notice.target_class_id)
    students = q.all()
    for st in students:
        st_phone = st.phone or ""
        st_email = st.email or (st.user.email if st.user else "")
        send_whatsapp_with_fallback(
            sid,
            st_phone,
            body,
            template_code="notice_broadcast",
            recipient_name=st.full_name,
            fallback_email=st_email,
            fallback_user_id=st.user_id,
            fallback_subject=f"Campus Notice: {notice.title}",
            fallback_link="/student/#notifications",
        )
        notified += 1
    return notified


@communication_bp.route("/")
@roles_required("school_admin", "vice_principal", "teacher", "receptionist")
def index():
    sid = current_school_id()
    notices = Notice.query.filter_by(school_id=sid).order_by(Notice.created_at.desc()).limit(50).all()
    templates = MessageTemplate.query.filter_by(school_id=sid).all()
    logs = MessageLog.query.filter_by(school_id=sid).order_by(MessageLog.created_at.desc()).limit(40).all()
    classes = SchoolClass.query.filter_by(school_id=sid, is_archived=False).order_by(SchoolClass.numeric_order, SchoolClass.name).all()
    class_map = {c.id: c.name for c in classes}
    return render_template(
        "admin/communication.html",
        notices=notices,
        templates=templates,
        logs=logs,
        classes=classes,
        class_map=class_map,
        audience_options=AUDIENCE_OPTIONS,
    )


@communication_bp.route("/notices", methods=["POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def send_notice():
    sid = current_school_id()
    action = (request.form.get("action") or "create").strip()

    if action == "delete":
        nid = request.form.get("notice_id", type=int)
        notice = Notice.query.filter_by(id=nid, school_id=sid).first()
        if notice:
            title = notice.title
            db.session.delete(notice)
            db.session.commit()
            log_audit("delete_notice", "Notice", nid, f"Deleted notice '{title}'")
            flash(f"Notice '{title}' deleted.", "info")
        return redirect(url_for("communication.index"))

    if action == "publish_existing":
        nid = request.form.get("notice_id", type=int)
        notice = Notice.query.filter_by(id=nid, school_id=sid).first()
        if notice:
            notice.status = "Published"
            notice.sent_at = datetime.utcnow()
            notice.is_public = (notice.audience == "Public")
            notified = _deliver_notice(sid, notice)
            notice.recipients_count = notified
            db.session.commit()
            log_audit("publish_notice", "Notice", notice.id, f"Published notice '{notice.title}' to {notice.audience} ({notified} recipients)")
            flash(f"Notice '{notice.title}' published to {notice.audience} ({notified} recipient(s)).", "success")
        return redirect(url_for("communication.index"))

    title = request.form.get("title", "").strip()
    content = request.form.get("content", "").strip()
    category = request.form.get("category", "General").strip()
    audience = request.form.get("audience", "Test (Admin/QA Only)").strip() or "Test (Admin/QA Only)"
    target_class_id = request.form.get("target_class_id", type=int) or None
    save_mode = (request.form.get("save_mode") or "draft").strip().lower()
    is_draft = save_mode == "draft"

    if not title or not content:
        flash("Notice title and message are required.", "danger")
        return redirect(url_for("communication.index"))

    if action == "edit":
        nid = request.form.get("notice_id", type=int)
        notice = Notice.query.filter_by(id=nid, school_id=sid).first()
        if not notice:
            flash("Notice not found.", "danger")
            return redirect(url_for("communication.index"))
        notice.title = title
        notice.content = content
        notice.category = category
        notice.audience = audience
        notice.target_class_id = target_class_id if audience == "Class" else None
        if not is_draft:
            notice.status = "Published"
            notice.sent_at = datetime.utcnow()
            notice.is_public = (audience == "Public")
            notice.recipients_count = _deliver_notice(sid, notice)
            db.session.commit()
            log_audit("edit_publish_notice", "Notice", notice.id, f"Updated & published '{title}' to {audience}")
            flash(f"Notice '{title}' updated and published to {audience} ({notice.recipients_count} recipient(s)).", "success")
        else:
            notice.status = "Draft"
            notice.is_public = False
            db.session.commit()
            log_audit("edit_notice_draft", "Notice", notice.id, f"Updated draft notice '{title}'")
            flash(f"Notice '{title}' saved as Draft.", "info")
        return redirect(url_for("communication.index"))

    # Create new notice (Draft or Published)
    notice = Notice(
        school_id=sid,
        title=title,
        content=content,
        category=category,
        audience=audience,
        target_class_id=target_class_id if audience == "Class" else None,
        is_public=(not is_draft and audience == "Public"),
        status="Draft" if is_draft else "Published",
        sent_at=None if is_draft else datetime.utcnow(),
        created_by=current_user.id,
    )
    db.session.add(notice)
    db.session.flush()

    if is_draft:
        notice.recipients_count = 0
        db.session.commit()
        log_audit("create_notice_draft", "Notice", notice.id, f"Saved draft notice '{title}' (audience: {audience})")
        flash(f"Notice '{title}' saved as Draft. Review or test before broadcasting.", "info")
    else:
        notified = _deliver_notice(sid, notice)
        notice.recipients_count = notified
        db.session.commit()
        log_audit("publish_notice", "Notice", notice.id, f"Published notice '{title}' to {audience} ({notified} recipients)")
        flash(f"Notice '{title}' published to {audience} ({notified} recipient(s)).", "success")
    return redirect(url_for("communication.index"))


@communication_bp.route("/whatsapp/send", methods=["POST"])
@roles_required("school_admin", "vice_principal", "teacher", "accountant")
def send_direct_whatsapp():
    sid = current_school_id()
    phone = request.form.get("phone", "").strip()
    recipient = request.form.get("recipient_name", "Student").strip()
    body = request.form.get("body", "").strip()
    if phone and body:
        log, _ = send_whatsapp(sid, phone, body, template_code="direct_message", recipient_name=recipient)
        log_audit("send_whatsapp", "MessageLog", log.id, f"Direct WhatsApp to {phone}")
        flash(f"WhatsApp message logged ({log.status}) for {phone}.", "success")
    return redirect(url_for("communication.index"))
