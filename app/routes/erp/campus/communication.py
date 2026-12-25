from datetime import datetime
from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from flask_login import current_user
from app.core.runtime.extensions import db
from app.models import MessageLog, MessageTemplate, Notice, Parent, PtmBooking, PtmSlot, SchoolClass, Staff, Student
from app.services.system.audit_service import log_audit
from app.services.messaging.channels import send_whatsapp
from app.services.system.scheduler_jobs import send_birthday_wishes
from app.core.security.decorators import current_school_id, roles_required

communication_bp = Blueprint("communication", __name__, url_prefix="/admin/communication")


@communication_bp.route("/")
@roles_required("school_admin", "vice_principal", "teacher", "receptionist")
def index():
    sid = current_school_id()
    notices = Notice.query.filter_by(school_id=sid).order_by(Notice.created_at.desc()).all()
    templates = MessageTemplate.query.filter_by(school_id=sid).all()
    logs = MessageLog.query.filter_by(school_id=sid).order_by(MessageLog.created_at.desc()).limit(60).all()
    ptm_slots = PtmSlot.query.filter_by(school_id=sid).order_by(PtmSlot.slot_date.asc()).all()
    ptm_bookings = PtmBooking.query.filter_by(school_id=sid).order_by(PtmBooking.created_at.desc()).all()
    classes = SchoolClass.query.filter_by(school_id=sid).order_by(SchoolClass.numeric_order).all()
    return render_template(
        "admin/communication.html",
        notices=notices,
        templates=templates,
        logs=logs,
        ptm_slots=ptm_slots,
        ptm_bookings=ptm_bookings,
        classes=classes,
    )


@communication_bp.route("/notice/send", methods=["POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def send_notice():
    sid = current_school_id()
    title = request.form.get("title", "").strip()
    content = request.form.get("content", "").strip()
    category = request.form.get("category", "General")
    audience = request.form.get("audience", "All Parents")
    target_class_id = request.form.get("target_class_id", type=int)
    is_public = bool(request.form.get("is_public"))

    notice = Notice(
        school_id=sid,
        title=title,
        content=content,
        category=category,
        audience=audience,
        target_class_id=target_class_id if audience == "Class" else None,
        is_public=is_public,
        sent_at=datetime.utcnow(),
        created_by=current_user.id,
    )
    db.session.add(notice)
    db.session.flush()

    recipients = []
    if audience == "All Parents":
        recipients = [(p.whatsapp_number, p.father_name or "Parent") for p in Parent.query.filter_by(school_id=sid).all()]
    elif audience == "Class" and target_class_id:
        for st in Student.query.filter_by(school_id=sid, class_id=target_class_id, status="Active").all():
            if st.primary_parent:
                recipients.append((st.primary_parent.whatsapp_number, st.primary_parent.father_name or "Parent"))
    elif audience == "Staff":
        recipients = [(m.phone, m.full_name) for m in Staff.query.filter_by(school_id=sid, status="Active").all() if m.phone]

    seen_phones = set()
    delivered = 0
    for phone, name in recipients:
        if not phone or phone in seen_phones:
            continue
        seen_phones.add(phone)
        _, created = send_whatsapp(
            sid,
            phone,
            f"[{category.upper()} NOTICE] {title}\n{content}\n- {g.school.name} (Powered by VidyaSetu)",
            template_code="notice_broadcast",
            recipient_name=name,
            dedupe_key=f"notice-{notice.id}-{phone}",
        )
        if created:
            delivered += 1

    notice.recipients_count = delivered
    db.session.commit()
    log_audit("BROADCAST_NOTICE", "Notice", notice.id, f"Sent '{title}' to {delivered} recipients")
    flash(f"Notice '{title}' published and logged for {delivered} recipients.", "success")
    return redirect(url_for("communication.index"))


@communication_bp.route("/ptm/add", methods=["POST"])
@roles_required("school_admin", "vice_principal")
def add_ptm_slot():
    sid = current_school_id()
    slot = PtmSlot(
        school_id=sid,
        title=request.form.get("title", "Parent-Teacher Meeting").strip(),
        slot_date=datetime.strptime(request.form.get("slot_date"), "%Y-%m-%d").date(),
        start_time=request.form.get("start_time", "10:00 AM"),
        end_time=request.form.get("end_time", "12:00 PM"),
        class_id=request.form.get("class_id", type=int),
        max_bookings=request.form.get("max_bookings", 15, type=int),
    )
    db.session.add(slot)
    db.session.commit()
    flash("PTM slot created.", "success")
    return redirect(url_for("communication.index"))


@communication_bp.route("/log/<int:log_id>/retry", methods=["POST"])
@roles_required("school_admin", "vice_principal")
def retry_log(log_id):
    sid = current_school_id()
    lg = MessageLog.query.filter_by(id=log_id, school_id=sid).first_or_404()
    send_whatsapp(sid, lg.to_address, lg.body, template_code=lg.template_code, recipient_name=lg.recipient_name)
    flash(f"Retried message to {lg.to_address}.", "info")
    return redirect(url_for("communication.index"))


@communication_bp.route("/birthdays/trigger", methods=["POST"])
@roles_required("school_admin", "vice_principal")
def trigger_birthdays():
    sent = send_birthday_wishes(current_school_id())
    flash(f"Birthday wishes job completed: {sent} messages logged.", "success")
    return redirect(url_for("communication.index"))
