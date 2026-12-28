import html as html_lib
import re
import smtplib
import threading
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import requests
from app.core.config.settings import Config
from app.core.runtime.extensions import db
from app.core.runtime.toggles import get_feature_toggles
from app.models import MessageLog


def normalize_indian_mobile(phone: str) -> str:
    digits = re.sub(r"\D", "", str(phone or ""))
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) != 10 or digits[0] not in "6789":
        return ""
    return f"+91{digits}"


def get_whatsapp_gateway_status():
    if not Config.whatsapp_live():
        return {"configured": False, "connected": False, "qr": None, "qr_data_url": None}
    try:
        headers = {
            "Authorization": f"Bearer {Config.WHATSAPP_GATEWAY_API_KEY}",
            "X-VidyaSetu-Internal": "1",
        }
        resp = requests.get(f"{Config.WHATSAPP_GATEWAY_URL}/api/status", headers=headers, timeout=4)
        if resp.status_code == 200:
            data = resp.json()
            data["configured"] = True
            data["qr_data_url"] = data.get("qr")
            return data
    except Exception as exc:
        return {"configured": True, "connected": False, "error": str(exc)[:180], "qr": None}
    return {"configured": True, "connected": False, "qr": None}


def _safe_log_body(body: str, template_code: str = "") -> str:
    s = str(body or "")
    tc = str(template_code or "").lower()
    if "otp" in tc or "otp" in s.lower() or "verification code" in s.lower():
        return re.sub(r"\b\d{4,8}\b", "••••••", s)
    return s


def _dispatch_whatsapp_bg(app_obj, log_id, normalized, body):
    with app_obj.app_context():
        status = "Failed"
        provider_id = "WA-GW"
        error_message = ""
        try:
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {Config.WHATSAPP_GATEWAY_API_KEY}",
                "X-VidyaSetu-Internal": "1",
            }
            resp = requests.post(
                f"{Config.WHATSAPP_GATEWAY_URL}/api/send",
                json={"to": normalized, "text": body},
                headers=headers,
                timeout=8,
            )
            data = resp.json() if resp.content else {}
            if resp.status_code in (200, 201) and data.get("success"):
                status = "Sent"
                provider_id = data.get("messageId", "WA-GW")
            else:
                status = "Failed"
                error_message = str(data.get("error", resp.text))[:400]
        except Exception as exc:
            status = "Failed"
            error_message = str(exc)[:400]
        try:
            row = db.session.get(MessageLog, log_id)
            if row:
                row.status = status
                row.provider_id = provider_id
                row.error_message = error_message
                db.session.commit()
        except Exception:
            db.session.rollback()


def send_whatsapp(school_id, to_phone, body, template_code="custom", recipient_name="", dedupe_key="", async_send=True):
    normalized = normalize_indian_mobile(to_phone) or str(to_phone or "").strip()
    if dedupe_key:
        existing = MessageLog.query.filter_by(
            school_id=school_id, channel="WhatsApp", dedupe_key=dedupe_key
        ).first()
        if existing:
            return existing, False

    if school_id and not get_feature_toggles(school_id).get("auto_whatsapp_notifications", True):
        log = MessageLog(
            school_id=school_id,
            channel="WhatsApp",
            recipient_name=recipient_name,
            to_address=normalized,
            template_code=template_code,
            body=_safe_log_body(body, template_code),
            status="Paused",
            provider_id="TOGGLE-OFF",
            dedupe_key=dedupe_key,
            error_message="WhatsApp notifications turned OFF in Settings.",
        )
        db.session.add(log)
        db.session.commit()
        return log, False

    status = "Queued (Gateway Offline)"
    provider_id = "WA-OFFLINE"
    error_message = "WhatsApp gateway is offline — message queued locally and NOT delivered to phone."

    if async_send and Config.whatsapp_live():
        from flask import current_app, has_app_context
        if has_app_context() and not current_app.config.get("TESTING"):
            log = MessageLog(
                school_id=school_id,
                channel="WhatsApp",
                recipient_name=recipient_name,
                to_address=normalized,
                template_code=template_code,
                body=_safe_log_body(body, template_code),
                status="Queued",
                provider_id="ASYNC-WA",
                dedupe_key=dedupe_key,
                error_message="",
            )
            db.session.add(log)
            db.session.commit()
            app_obj = current_app._get_current_object()
            threading.Thread(
                target=_dispatch_whatsapp_bg,
                args=(app_obj, log.id, normalized, body),
                daemon=True,
            ).start()
            return log, True

    if Config.whatsapp_live():
        try:
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {Config.WHATSAPP_GATEWAY_API_KEY}",
                "X-VidyaSetu-Internal": "1",
            }
            resp = requests.post(
                f"{Config.WHATSAPP_GATEWAY_URL}/api/send",
                json={"to": normalized, "text": body},
                headers=headers,
                timeout=10,
            )
            data = resp.json() if resp.content else {}
            if resp.status_code in (200, 201) and data.get("success"):
                status = "Sent"
                provider_id = data.get("messageId", "WA-GW")
            else:
                status = "Failed"
                error_message = str(data.get("error", resp.text))[:400]
        except Exception as exc:
            status = "Failed"
            error_message = str(exc)[:400]

    log = MessageLog(
        school_id=school_id,
        channel="WhatsApp",
        recipient_name=recipient_name,
        to_address=normalized,
        template_code=template_code,
        body=_safe_log_body(body, template_code),
        status=status,
        provider_id=provider_id,
        dedupe_key=dedupe_key,
        error_message=error_message,
    )
    db.session.add(log)
    db.session.commit()
    return log, True


def _parse_email_blocks(raw_body: str):
    """Split raw email body into structured paragraphs and key-value rows."""
    blocks = []
    for blk in re.split(r"\n\s*\n", raw_body or ""):
        blk = blk.strip()
        if not blk:
            continue
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        kv_lines = [
            ln for ln in lines
            if ":" in ln and len(ln.split(":", 1)[0]) <= 28 and not ln.lower().startswith(("http", "dear ", "hello "))
        ]
        if len(lines) >= 2 and len(kv_lines) == len(lines):
            rows = []
            for ln in lines:
                k, v = ln.split(":", 1)
                rows.append({"key": k.strip(), "value": v.strip()})
            blocks.append({"type": "kv", "rows": rows})
        else:
            blocks.append({"type": "text", "lines": lines})
    return blocks


def _build_vidyasetu_email_html(
    subject: str,
    body: str,
    recipient_name: str = "",
    template_code: str = "email_notice",
) -> str:
    """Render the matching full-page Jinja2 email template from app/templates/email/."""
    import os
    from flask import current_app, has_app_context
    from jinja2 import Environment, FileSystemLoader, select_autoescape

    clean_subject = (subject or "VidyaSetu Notification").strip()
    clean_name = (recipient_name or "").strip()
    raw_body = str(body or "").strip()
    tcode = (template_code or "").lower()
    subj_low = clean_subject.lower()

    preheader = re.sub(r"\s+", " ", raw_body)[:130]

    otp_match = re.search(r"\b(\d{6})\b", raw_body)
    is_otp = bool(otp_match) and (
        "otp" in tcode or "otp" in subj_low or "otp" in raw_body.lower()
    )

    if is_otp:
        tpl_name = "email/otp_verification.html"
        badge_label = "SECURITY VERIFICATION"
        badge_bg = "#065F46"
        badge_fg = "#ECFDF5"
        accent_color = "#059669"
    elif tcode == "admission_approved":
        tpl_name = "email/admission_approved.html"
        badge_label = "ADMISSION APPROVED"
        badge_bg = "#065F46"
        badge_fg = "#D1FAE5"
        accent_color = "#059669"
    elif tcode == "admission_rejected":
        tpl_name = "email/admission_rejected.html"
        badge_label = "ADMISSION UPDATE"
        badge_bg = "#991B1B"
        badge_fg = "#FEE2E2"
        accent_color = "#DC2626"
    elif "admission" in tcode or "admission" in subj_low:
        tpl_name = "email/admission_received.html"
        badge_label = "ADMISSIONS DESK"
        badge_bg = "#92400E"
        badge_fg = "#FEF3C7"
        accent_color = "#D97706"
    elif "result" in tcode or "result" in subj_low:
        tpl_name = "email/result_published.html"
        badge_label = "RESULT PUBLISHED"
        badge_bg = "#92400E"
        badge_fg = "#FEF3C7"
        accent_color = "#D97706"
    elif "fee" in tcode or "receipt" in tcode or "upi" in tcode or "payment" in subj_low:
        tpl_name = "email/fee_receipt.html"
        badge_label = "FEE & PAYMENT"
        badge_bg = "#065F46"
        badge_fg = "#D1FAE5"
        accent_color = "#059669"
    else:
        tpl_name = "email/general_notification.html"
        badge_label = "OFFICIAL NOTIFICATION"
        badge_bg = "#065F46"
        badge_fg = "#ECFDF5"
        accent_color = "#059669"

    content_blocks = _parse_email_blocks(raw_body)
    first_line = (
        content_blocks[0]["lines"][0]
        if content_blocks and content_blocks[0]["type"] == "text" and content_blocks[0]["lines"]
        else ""
    )
    has_greeting = bool(re.match(r"^(dear|hello|hi)\b", first_line, re.IGNORECASE))
    greeting = "" if has_greeting else (f"Hello {clean_name}," if clean_name and "@" not in clean_name else "Hello,")

    ctx = {
        "subject": clean_subject,
        "preheader": preheader,
        "greeting": greeting,
        "content_blocks": content_blocks,
        "otp_digits": list(otp_match.group(1)) if is_otp else [],
        "badge_label": badge_label,
        "badge_bg": badge_bg,
        "badge_fg": badge_fg,
        "accent_color": accent_color,
    }

    if has_app_context():
        return current_app.jinja_env.get_template(tpl_name).render(**ctx)

    templates_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "templates"))
    env = Environment(loader=FileSystemLoader(templates_dir), autoescape=select_autoescape(["html", "xml"]))
    return env.get_template(tpl_name).render(**ctx)


def _dispatch_email_bg(app_obj, log_id, to_email, subject, body, rendered_html):
    with app_obj.app_context():
        status = "Failed"
        provider_id = "MAILSETU-LIVE"
        error_message = ""
        try:
            if Config.mailsetu_live():
                url = f"{Config.MAILSETU_API_URL}/v1/emails/send"
                headers = {
                    "Authorization": f"Bearer {Config.MAILSETU_API_KEY}",
                    "Content-Type": "application/json",
                }
                send_mode = "smtp" if (Config.MAILSETU_SEND_MODE == "smtp" and Config.MAILSETU_SMTP_ID) else "platform"
                payload = {
                    "send_mode": send_mode,
                    "to": [to_email] if isinstance(to_email, str) else list(to_email),
                    "subject": str(subject)[:998],
                    "text": body,
                    "html": rendered_html,
                }
                if send_mode == "smtp":
                    payload["smtp_id"] = int(Config.MAILSETU_SMTP_ID)
                    if Config.MAILSETU_FROM_EMAIL:
                        payload["from"] = Config.MAILSETU_FROM_EMAIL
                elif Config.MAILSETU_FROM_EMAIL:
                    payload["from"] = Config.MAILSETU_FROM_EMAIL
                resp = requests.post(url, json=payload, headers=headers, timeout=8)
                data = resp.json() if resp.content else {}
                if resp.status_code in (200, 201, 202):
                    status = "Sent"
                    provider_id = str(data.get("message_id") or data.get("status") or "MAILSETU-LIVE")[:120]
                else:
                    status = "Failed"
                    error_message = str(data.get("detail") or data.get("error") or resp.text)[:400]
            elif Config.smtp_live():
                msg = MIMEMultipart("alternative")
                msg["Subject"] = subject
                msg["From"] = Config.SMTP_FROM_EMAIL or Config.SMTP_USER
                msg["To"] = to_email
                msg.attach(MIMEText(body, "plain", "utf-8"))
                msg.attach(MIMEText(rendered_html, "html", "utf-8"))
                with smtplib.SMTP(Config.SMTP_HOST, Config.SMTP_PORT, timeout=8) as server:
                    server.starttls()
                    server.login(Config.SMTP_USER, Config.SMTP_PASSWORD)
                    server.send_message(msg)
                status = "Sent"
                provider_id = "SMTP-LIVE"
        except Exception as exc:
            status = "Failed"
            error_message = str(exc)[:400]
        try:
            row = db.session.get(MessageLog, log_id)
            if row:
                row.status = status
                row.provider_id = provider_id
                row.error_message = error_message
                db.session.commit()
        except Exception:
            db.session.rollback()


def send_email(school_id, to_email, subject, body, template_code="email_notice", recipient_name="", dedupe_key="", html_body=None, async_send=True):
    if not to_email:
        return None, False
    if dedupe_key:
        existing = MessageLog.query.filter_by(
            school_id=school_id, channel="Email", dedupe_key=dedupe_key
        ).first()
        if existing:
            return existing, False

    if async_send and (Config.mailsetu_live() or Config.smtp_live()):
        from flask import current_app, has_app_context
        if has_app_context() and not current_app.config.get("TESTING"):
            rendered_html = html_body or _build_vidyasetu_email_html(
                subject, body, recipient_name=recipient_name, template_code=template_code
            )
            log = MessageLog(
                school_id=school_id,
                channel="Email",
                recipient_name=recipient_name,
                to_address=to_email if isinstance(to_email, str) else ", ".join(to_email),
                template_code=template_code,
                body=_safe_log_body(f"[{subject}] {body}", template_code),
                status="Queued",
                provider_id="ASYNC-MAILSETU" if Config.mailsetu_live() else "ASYNC-SMTP",
                dedupe_key=dedupe_key,
                error_message="",
            )
            db.session.add(log)
            db.session.commit()
            app_obj = current_app._get_current_object()
            threading.Thread(
                target=_dispatch_email_bg,
                args=(app_obj, log.id, to_email, subject, body, rendered_html),
                daemon=True,
            ).start()
            return log, True

    status = "Mock Preview"
    provider_id = "MOCK-MAILSETU"
    error_message = ""

    if Config.mailsetu_live():
        try:
            url = f"{Config.MAILSETU_API_URL}/v1/emails/send"
            headers = {
                "Authorization": f"Bearer {Config.MAILSETU_API_KEY}",
                "Content-Type": "application/json",
            }
            send_mode = "smtp" if (Config.MAILSETU_SEND_MODE == "smtp" and Config.MAILSETU_SMTP_ID) else "platform"
            payload = {
                "send_mode": send_mode,
                "to": [to_email] if isinstance(to_email, str) else list(to_email),
                "subject": str(subject)[:998],
                "text": body,
                "html": html_body or _build_vidyasetu_email_html(subject, body, recipient_name=recipient_name, template_code=template_code),
            }
            if send_mode == "smtp":
                payload["smtp_id"] = int(Config.MAILSETU_SMTP_ID)
                if Config.MAILSETU_FROM_EMAIL:
                    payload["from"] = Config.MAILSETU_FROM_EMAIL
            elif Config.MAILSETU_FROM_EMAIL:
                payload["from"] = Config.MAILSETU_FROM_EMAIL

            resp = requests.post(url, json=payload, headers=headers, timeout=12)
            data = resp.json() if resp.content else {}
            if resp.status_code in (200, 201, 202):
                status = "Sent"
                provider_id = str(data.get("message_id") or data.get("status") or "MAILSETU-LIVE")[:120]
            else:
                status = "Failed"
                error_message = str(data.get("detail") or data.get("error") or resp.text)[:400]
        except Exception as exc:
            status = "Failed"
            error_message = str(exc)[:400]
    elif Config.smtp_live():
        try:
            rendered_html = html_body or _build_vidyasetu_email_html(subject, body, recipient_name=recipient_name, template_code=template_code)
            msg = MIMEMultipart("alternative")
            msg["Subject"] = subject
            msg["From"] = Config.SMTP_FROM_EMAIL or Config.SMTP_USER
            msg["To"] = to_email
            msg.attach(MIMEText(body, "plain", "utf-8"))
            msg.attach(MIMEText(rendered_html, "html", "utf-8"))
            with smtplib.SMTP(Config.SMTP_HOST, Config.SMTP_PORT, timeout=10) as server:
                server.starttls()
                server.login(Config.SMTP_USER, Config.SMTP_PASSWORD)
                server.send_message(msg)
            status = "Sent"
            provider_id = "SMTP-LIVE"
        except Exception as exc:
            status = "Failed"
            error_message = str(exc)[:400]

    log = MessageLog(
        school_id=school_id,
        channel="Email",
        recipient_name=recipient_name,
        to_address=to_email if isinstance(to_email, str) else ", ".join(to_email),
        template_code=template_code,
        body=_safe_log_body(f"[{subject}] {body}", template_code),
        status=status,
        provider_id=provider_id,
        dedupe_key=dedupe_key,
        error_message=error_message,
    )
    db.session.add(log)
    db.session.commit()
    return log, True


def send_sms(school_id, to_phone, body, template_code="sms_notice", recipient_name="", dedupe_key=""):
    normalized = normalize_indian_mobile(to_phone) or str(to_phone or "").strip()
    if dedupe_key:
        existing = MessageLog.query.filter_by(
            school_id=school_id, channel="SMS", dedupe_key=dedupe_key
        ).first()
        if existing:
            return existing, False

    status = "Sent" if Config.sms_live() else "Mock Preview"
    provider_id = f"SMS-{Config.SMS_PROVIDER}" if Config.sms_live() else "MOCK-SMS"
    log = MessageLog(
        school_id=school_id,
        channel="SMS",
        recipient_name=recipient_name,
        to_address=normalized,
        template_code=template_code,
        body=_safe_log_body(body, template_code),
        status=status,
        provider_id=provider_id,
        dedupe_key=dedupe_key,
    )
    db.session.add(log)
    db.session.commit()
    return log, True
