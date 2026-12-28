from datetime import datetime
from app.core.runtime.extensions import db
from app.models import Notice
from app.services.messaging.channels import send_email, send_whatsapp


def dispatch_publish_notifications(school, session_obj, base_url: str = "") -> dict:
    """Send in-app class notice, student WhatsApp (link only, zero marks), and student email on result publication."""
    sent = {"in_app": False, "whatsapp": 0, "email": 0}
    if not school or not session_obj:
        return sent

    clean_base = (base_url or "").rstrip("/")
    portal_link = f"{clean_base}/student/results/{session_obj.id}" if clean_base else f"/student/results/{session_obj.id}"

    # 1. In-app notice targeted to that class
    if session_obj.notify_in_app:
        db.session.add(Notice(
            school_id=school.id,
            title=f"Official Result Announced — {session_obj.name}",
            content=(
                f"Results for {session_obj.name} ({session_obj.academic_year}) have been officially published. "
                f"Students of {session_obj.class_label} can view their marksheet and download the A4 report card PDF inside their VidyaSetu login."
            ),
            category="Results",
            audience=f"Class {session_obj.class_label}",
            target_class_id=session_obj.class_id,
            is_public=bool(session_obj.public_lookup_enabled),
            sent_at=datetime.utcnow(),
            recipients_count=len(session_obj.records),
        ))
        sent["in_app"] = True

    # 2. Student WhatsApp (STRICTLY link only — zero marks in WhatsApp text!) & Student Email
    for rec in session_obj.records:
        st = rec.student
        if not st:
            continue
        stu_phone = (
            (st.user.phone if getattr(st, "user", None) and getattr(st.user, "phone", "") else "")
            or getattr(st, "alternate_mobile", "")
            or ""
        ).strip()
        if session_obj.notify_whatsapp and stu_phone:
            wa_body = (
                f"Official Result Announced ({school.name}): {session_obj.name} results for {session_obj.class_label} are now published. "
                f"Sign in to VidyaSetu to view your official report card: {portal_link}"
            )
            try:
                send_whatsapp(
                    school.id,
                    stu_phone,
                    wa_body,
                    template_code="official_result_published",
                    recipient_name=st.full_name,
                    dedupe_key=f"official-res-{session_obj.id}-{st.id}",
                    async_send=True,
                )
                sent["whatsapp"] += 1
            except Exception:
                pass

        if session_obj.notify_email:
            to_email = (st.user.email if getattr(st, "user", None) and getattr(st.user, "email", "") else "").strip()
            if to_email and "@" in to_email and not to_email.endswith(".local"):
                try:
                    send_email(
                        school.id,
                        to_email,
                        f"Official Result Announced — {session_obj.name}",
                        (
                            f"Dear {st.full_name},\n\n"
                            f"The official results for {session_obj.name} ({session_obj.academic_year}) are now published on VidyaSetu.\n\n"
                            f"View your official marksheet and download the verified A4 Report Card PDF:\n{portal_link}\n\n"
                            f"Regards,\n{school.name}"
                        ),
                        template_code="official_result_published",
                        recipient_name=st.full_name,
                        dedupe_key=f"official-res-email-{session_obj.id}-{st.id}",
                        async_send=True,
                    )
                    sent["email"] += 1
                except Exception:
                    pass

    return sent
