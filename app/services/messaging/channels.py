import html as html_lib
import re
import smtplib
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


def get_berry_gateway_status():
    if not Config.berry_whatsapp_live():
        return {"configured": False, "connected": False, "qr": None, "qr_data_url": None}
    try:
        headers = {
            "Authorization": f"Bearer {Config.BERRY_WHATSAPP_API_KEY}",
            "X-VidyaSetu-Internal": "1",
        }
        resp = requests.get(f"{Config.BERRY_WHATSAPP_URL}/api/status", headers=headers, timeout=4)
        if resp.status_code == 200:
            data = resp.json()
            data["configured"] = True
            data["qr_data_url"] = data.get("qr")
            return data
    except Exception as exc:
        return {"configured": True, "connected": False, "error": str(exc)[:180], "qr": None}
    return {"configured": True, "connected": False, "qr": None}


def send_whatsapp(school_id, to_phone, body, template_code="custom", recipient_name="", dedupe_key=""):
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
            body=body,
            status="Paused",
            provider_id="TOGGLE-OFF",
            dedupe_key=dedupe_key,
            error_message="WhatsApp notifications turned OFF in Settings.",
        )
        db.session.add(log)
        db.session.commit()
        return log, False

    status = "Mock Preview"
    provider_id = "MOCK-WA"
    error_message = ""

    if Config.berry_whatsapp_live():
        try:
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {Config.BERRY_WHATSAPP_API_KEY}",
                "X-VidyaSetu-Internal": "1",
            }
            resp = requests.post(
                f"{Config.BERRY_WHATSAPP_URL}/api/send",
                json={"to": normalized, "text": body},
                headers=headers,
                timeout=10,
            )
            data = resp.json() if resp.content else {}
            if resp.status_code in (200, 201) and data.get("success"):
                status = "Sent"
                provider_id = data.get("messageId", "BERRY-WA")
            else:
                status = "Failed"
                error_message = str(data.get("error", resp.text))[:400]
        except Exception as exc:
            status = "Failed"
            error_message = str(exc)[:400]
    elif Config.WHATSAPP_TOKEN and Config.WHATSAPP_PHONE_ID:
        try:
            url = f"https://graph.facebook.com/{Config.WHATSAPP_API_VERSION}/{Config.WHATSAPP_PHONE_ID}/messages"
            headers = {
                "Authorization": f"Bearer {Config.WHATSAPP_TOKEN}",
                "Content-Type": "application/json",
            }
            payload = {
                "messaging_product": "whatsapp",
                "to": normalized.replace("+", ""),
                "type": "text",
                "text": {"body": body},
            }
            resp = requests.post(url, json=payload, headers=headers, timeout=10)
            data = resp.json() if resp.content else {}
            if resp.status_code in (200, 201):
                status = "Sent"
                msgs = data.get("messages", [])
                provider_id = msgs[0].get("id", "META-WA") if msgs else "META-WA"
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
        body=body,
        status=status,
        provider_id=provider_id,
        dedupe_key=dedupe_key,
        error_message=error_message,
    )
    db.session.add(log)
    db.session.commit()
    return log, True


def _build_vidyasetu_email_html(subject: str, body: str) -> str:
    safe_subj = html_lib.escape(subject or "VidyaSetu Notification")
    safe_body = html_lib.escape(body or "").replace("\n", "<br>")
    return (
        "<div style='font-family:Inter,Arial,sans-serif;background:#F7F6F2;padding:24px;'>"
        "<div style='max-width:560px;margin:0 auto;background:#ffffff;border:1px solid #E5E7EB;border-radius:16px;overflow:hidden;'>"
        "<div style='background:#0D3B26;color:#ffffff;padding:18px 24px;font-weight:800;font-size:18px;'>VidyaSetu</div>"
        f"<div style='padding:24px;color:#111827;font-size:14px;line-height:1.6;'>"
        f"<h2 style='margin:0 0 12px;color:#0D3B26;font-size:16px;'>{safe_subj}</h2>"
        f"<p style='margin:0;'>{safe_body}</p></div>"
        "<div style='padding:12px 24px;background:#F9FAFB;border-top:1px solid #E5E7EB;color:#6B7280;font-size:11px;'>"
        "Sent via VidyaSetu • Powered by MailSetu API</div></div></div>"
    )


def send_email(school_id, to_email, subject, body, template_code="email_notice", recipient_name="", dedupe_key="", html_body=None):
    if not to_email:
        return None, False
    if dedupe_key:
        existing = MessageLog.query.filter_by(
            school_id=school_id, channel="Email", dedupe_key=dedupe_key
        ).first()
        if existing:
            return existing, False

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
                "html": html_body or _build_vidyasetu_email_html(subject, body),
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
            msg = MIMEText(body, "plain", "utf-8")
            msg["Subject"] = subject
            msg["From"] = Config.SMTP_FROM_EMAIL or Config.SMTP_USER
            msg["To"] = to_email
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
        body=f"[{subject}] {body}",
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
        body=body,
        status=status,
        provider_id=provider_id,
        dedupe_key=dedupe_key,
    )
    db.session.add(log)
    db.session.commit()
    return log, True
