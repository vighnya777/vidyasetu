import html as html_lib
import re
import smtplib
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


def _build_vidyasetu_email_html(
    subject: str,
    body: str,
    recipient_name: str = "",
    template_code: str = "email_notice",
) -> str:
    safe_subj = html_lib.escape(subject or "VidyaSetu Notification")
    safe_name = html_lib.escape((recipient_name or "").strip())
    raw_body = str(body or "").strip()
    safe_body = html_lib.escape(raw_body).replace("\n", "<br>")

    # Detect 6-digit OTP to render a dedicated high-contrast OTP Vault Card
    otp_match = re.search(r"\b(\d{6})\b", raw_body)
    is_otp = bool(otp_match) and (
        "otp" in (template_code or "").lower()
        or "otp" in (subject or "").lower()
        or "otp" in raw_body.lower()
    )

    if is_otp:
        badge_label = "SECURITY VERIFICATION"
        badge_bg = "#ECFDF5"
        badge_fg = "#065F46"
    elif (template_code or "").lower() == "admission_approved":
        badge_label = "ADMISSION APPROVED"
        badge_bg = "#D1FAE5"
        badge_fg = "#065F46"
    elif (template_code or "").lower() == "admission_rejected":
        badge_label = "ADMISSION UPDATE"
        badge_bg = "#FEE2E2"
        badge_fg = "#991B1B"
    elif "admission" in (template_code or "").lower() or "admission" in (subject or "").lower():
        badge_label = "ADMISSIONS DESK"
        badge_bg = "#FEF3C7"
        badge_fg = "#92400E"
    else:
        badge_label = "OFFICIAL NOTIFICATION"
        badge_bg = "#ECFDF5"
        badge_fg = "#065F46"

    greeting_html = (
        f"<p style='margin:0 0 14px;font-size:15px;color:#374151;font-weight:600;'>Hello {safe_name},</p>"
        if safe_name and "@" not in safe_name
        else "<p style='margin:0 0 14px;font-size:15px;color:#374151;font-weight:600;'>Hello,</p>"
    )

    otp_card_html = ""
    if is_otp:
        otp_digits = otp_match.group(1)
        otp_card_html = (
            "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='margin:24px 0;'>"
            "<tr><td align='center' style='background:#F0FDF4;border:2px dashed #10B981;border-radius:16px;padding:24px 16px;'>"
            "<div style='font-size:11px;font-weight:700;letter-spacing:1.8px;text-transform:uppercase;color:#047857;margin-bottom:10px;'>"
            "One-Time Verification Code</div>"
            f"<div style='font-family:Courier New,Consolas,monospace;font-size:38px;font-weight:800;letter-spacing:10px;color:#0D3B26;line-height:1.1;'>{otp_digits}</div>"
            "<div style='font-size:12px;color:#6B7280;margin-top:10px;'>Valid for <strong>10 minutes</strong> • Do not share this code with anyone</div>"
            "</td></tr></table>"
        )

    return (
        "<!DOCTYPE html>"
        "<html lang='en'>"
        "<head>"
        "<meta charset='UTF-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1.0'>"
        f"<title>{safe_subj}</title>"
        "</head>"
        "<body style='margin:0;padding:0;width:100%;min-height:100vh;background-color:#EEF3EF;"
        "font-family:Inter,-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,Helvetica,Arial,sans-serif;-webkit-font-smoothing:antialiased;'>"
        # Full-page outer wrapper table
        "<table role='presentation' width='100%' height='100%' cellpadding='0' cellspacing='0' "
        "style='width:100%;min-height:100vh;background-color:#EEF3EF;background-image:linear-gradient(180deg,#0D3B26 0%,#0D3B26 190px,#EEF3EF 190px,#EEF3EF 100%);'>"
        "<tr><td align='center' valign='top' style='padding:36px 20px 48px;'>"
        # Full-width centered container (up to 680px)
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='max-width:680px;width:100%;margin:0 auto;'>"
        # Top Brand Bar above main card
        "<tr><td style='padding:0 4px 18px;'>"
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0'><tr>"
        "<td align='left' valign='middle'>"
        "<span style='display:inline-block;vertical-align:middle;width:36px;height:36px;line-height:36px;text-align:center;"
        "border-radius:10px;background:#10B981;color:#ffffff;font-weight:800;font-size:18px;margin-right:10px;'>V</span>"
        "<span style='display:inline-block;vertical-align:middle;'>"
        "<span style='display:block;font-size:20px;font-weight:800;color:#ffffff;letter-spacing:-0.3px;line-height:1.1;'>VidyaSetu</span>"
        "<span style='display:block;font-size:11px;color:#A7F3D0;letter-spacing:0.3px;'>Smart School. Brighter Future.</span>"
        "</span></td>"
        "<td align='right' valign='middle'>"
        f"<span style='display:inline-block;padding:6px 12px;border-radius:999px;background:{badge_bg};color:{badge_fg};"
        f"font-size:10px;font-weight:800;letter-spacing:1px;'>{badge_label}</span>"
        "</td></tr></table></td></tr>"
        # Main Elevated White Card
        "<tr><td style='background:#ffffff;border-radius:22px;border:1px solid #D1FAE5;"
        "box-shadow:0 18px 40px rgba(13,59,38,0.12);overflow:hidden;'>"
        # Top Emerald Accent Bar
        "<div style='height:5px;background:linear-gradient(90deg,#0D3B26 0%,#059669 60%,#F59E0B 100%);'></div>"
        # Card Body
        "<div style='padding:36px 36px 28px;'>"
        f"<h1 style='margin:0 0 18px;font-size:22px;line-height:1.3;font-weight:800;color:#0D3B26;letter-spacing:-0.3px;'>{safe_subj}</h1>"
        f"{greeting_html}"
        f"<p style='margin:0;font-size:15px;line-height:1.7;color:#374151;'>{safe_body}</p>"
        f"{otp_card_html}"
        # Security Advisory Box
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='margin-top:26px;'>"
        "<tr><td style='background:#F7F6F2;border:1px solid #E5E7EB;border-radius:14px;padding:14px 18px;'>"
        "<div style='font-size:12px;font-weight:700;color:#0D3B26;margin-bottom:4px;'>Security &amp; Privacy Notice</div>"
        "<div style='font-size:12px;line-height:1.55;color:#6B7280;'>"
        "If you did not request this message, you can safely ignore it. VidyaSetu staff will never call or message you asking for your OTP or password."
        "</div></td></tr></table>"
        "</div>"
        # Card Footer
        "<div style='padding:18px 36px;background:#F9FAFB;border-top:1px solid #E5E7EB;'>"
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0'><tr>"
        "<td align='left' style='font-size:11px;color:#6B7280;'>"
        "<strong style='color:#0D3B26;'>VidyaSetu School &amp; College ERP</strong> • Academic Session 2026–27"
        "</td>"
        "<td align='right' style='font-size:11px;color:#6B7280;'>Delivered via MailSetu</td>"
        "</tr></table></div>"
        "</td></tr>"
        # Outer Sub-Footer
        "<tr><td align='center' style='padding:20px 12px 0;font-size:11px;color:#6B7280;'>"
        "Automated transactional email from VidyaSetu • Please do not reply directly to this address."
        "</td></tr>"
        "</table></td></tr></table>"
        "</body></html>"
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
