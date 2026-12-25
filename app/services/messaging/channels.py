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
    tcode = (template_code or "").lower()
    subj_low = (subject or "").lower()

    # Detect 6-digit OTP for dedicated verification strip
    otp_match = re.search(r"\b(\d{6})\b", raw_body)
    is_otp = bool(otp_match) and (
        "otp" in tcode or "otp" in subj_low or "otp" in raw_body.lower()
    )

    if is_otp:
        badge_label = "SECURITY VERIFICATION"
        badge_bg = "#065F46"
        badge_fg = "#ECFDF5"
        accent_color = "#059669"
    elif tcode == "admission_approved":
        badge_label = "ADMISSION APPROVED"
        badge_bg = "#065F46"
        badge_fg = "#D1FAE5"
        accent_color = "#059669"
    elif tcode == "admission_rejected":
        badge_label = "ADMISSION UPDATE"
        badge_bg = "#991B1B"
        badge_fg = "#FEE2E2"
        accent_color = "#DC2626"
    elif "result" in tcode or "result" in subj_low:
        badge_label = "RESULT PUBLISHED"
        badge_bg = "#92400E"
        badge_fg = "#FEF3C7"
        accent_color = "#D97706"
    elif "fee" in tcode or "receipt" in tcode or "upi" in tcode or "payment" in subj_low:
        badge_label = "FEE &amp; PAYMENT"
        badge_bg = "#065F46"
        badge_fg = "#D1FAE5"
        accent_color = "#059669"
    elif "admission" in tcode or "admission" in subj_low:
        badge_label = "ADMISSIONS DESK"
        badge_bg = "#92400E"
        badge_fg = "#FEF3C7"
        accent_color = "#D97706"
    else:
        badge_label = "OFFICIAL NOTIFICATION"
        badge_bg = "#065F46"
        badge_fg = "#ECFDF5"
        accent_color = "#059669"

    # Format body into clean editorial paragraphs (skip duplicate greeting if already in body)
    body_blocks = [blk.strip() for blk in re.split(r"\n\s*\n", raw_body) if blk.strip()]
    has_greeting = bool(body_blocks and re.match(r"^(dear|hello|hi)\b", body_blocks[0], re.IGNORECASE))
    greeting_html = ""
    if not has_greeting:
        greeting_label = f"Hello {safe_name}," if safe_name and "@" not in safe_name else "Hello,"
        greeting_html = (
            f"<p style='margin:0 0 16px;font-size:15px;line-height:1.6;color:#111827;font-weight:700;'>"
            f"{greeting_label}</p>"
        )

    paragraphs_html = []
    for blk in body_blocks:
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        # Render multi-line "Key: Value" detail blocks as a clean borderless hairline list
        kv_lines = [ln for ln in lines if ":" in ln and len(ln.split(":", 1)[0]) <= 28 and not ln.lower().startswith(("http", "dear ", "hello "))]
        if len(lines) >= 2 and len(kv_lines) == len(lines):
            rows = []
            for ln in lines:
                k, v = ln.split(":", 1)
                rows.append(
                    "<tr>"
                    f"<td style='padding:10px 12px 10px 0;border-bottom:1px solid #E5E7EB;font-size:13px;font-weight:600;color:#6B7280;white-space:nowrap;vertical-align:top;'>{html_lib.escape(k.strip())}</td>"
                    f"<td style='padding:10px 0;border-bottom:1px solid #E5E7EB;font-size:14px;font-weight:700;color:#0D3B26;text-align:right;vertical-align:top;'>{html_lib.escape(v.strip())}</td>"
                    "</tr>"
                )
            paragraphs_html.append(
                "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='margin:18px 0 22px;border-top:1px solid #E5E7EB;'>"
                + "".join(rows)
                + "</table>"
            )
        else:
            safe_blk = html_lib.escape(blk).replace("\n", "<br>")
            paragraphs_html.append(
                f"<p style='margin:0 0 16px;font-size:15px;line-height:1.72;color:#374151;'>{safe_blk}</p>"
            )

    body_html = "".join(paragraphs_html)

    # Full-width left-accented OTP strip (clean, no outer dashed box card)
    otp_strip_html = ""
    if is_otp:
        otp_digits = otp_match.group(1)
        spaced_digits = "&nbsp;".join(list(otp_digits))
        otp_strip_html = (
            "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='margin:24px 0 26px;'>"
            "<tr><td style='background:#F0FDF4;border-left:4px solid #059669;padding:22px 24px;'>"
            "<div style='font-size:11px;font-weight:800;letter-spacing:1.8px;text-transform:uppercase;color:#047857;margin-bottom:10px;'>"
            "One-Time Verification Code</div>"
            f"<div style='font-family:Consolas,Courier New,monospace;font-size:36px;font-weight:800;letter-spacing:4px;color:#0D3B26;line-height:1.15;'>{spaced_digits}</div>"
            "<div style='font-size:12px;color:#4B5563;margin-top:10px;line-height:1.5;'>"
            "Valid for <strong style='color:#0D3B26;'>10 minutes</strong> &bull; Never share this verification code with anyone."
            "</div>"
            "</td></tr></table>"
        )

    # Full-page edge-to-edge layout — ZERO outer card, ZERO side gutters, ZERO outer border-radius
    return (
        "<!DOCTYPE html>"
        "<html lang='en'>"
        "<head>"
        "<meta charset='UTF-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1.0'>"
        "<meta name='color-scheme' content='light'>"
        "<meta name='supported-color-schemes' content='light'>"
        f"<title>{safe_subj}</title>"
        "</head>"
        "<body style='margin:0;padding:0;width:100%;background-color:#FFFFFF;"
        "font-family:Inter,-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,Helvetica,Arial,sans-serif;"
        "-webkit-font-smoothing:antialiased;-webkit-text-size-adjust:100%;'>"
        # 1. FULL-BLEED FOREST EMERALD MASTHEAD
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='width:100%;background-color:#0D3B26;'>"
        "<tr><td align='center' style='padding:0;'>"
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='max-width:680px;width:100%;margin:0 auto;'>"
        "<tr><td style='padding:22px 24px;'>"
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0'><tr>"
        "<td align='left' valign='middle'>"
        "<span style='display:inline-block;vertical-align:middle;width:36px;height:36px;line-height:36px;text-align:center;"
        "border-radius:8px;background:#10B981;color:#FFFFFF;font-weight:800;font-size:18px;margin-right:10px;'>V</span>"
        "<span style='display:inline-block;vertical-align:middle;'>"
        "<span style='display:block;font-size:19px;font-weight:800;color:#FFFFFF;letter-spacing:-0.3px;line-height:1.15;'>VidyaSetu</span>"
        "<span style='display:block;font-size:11px;color:#A7F3D0;letter-spacing:0.3px;'>Smart School. Brighter Future.</span>"
        "</span></td>"
        "<td align='right' valign='middle'>"
        f"<span style='display:inline-block;padding:5px 11px;border-radius:4px;background:{badge_bg};color:{badge_fg};"
        f"border:1px solid rgba(255,255,255,0.18);font-size:10px;font-weight:800;letter-spacing:1.1px;'>{badge_label}</span>"
        "</td></tr></table>"
        "</td></tr></table>"
        "</td></tr>"
        # Full-bleed Emerald-to-Amber accent stripe
        "<tr><td style='height:4px;line-height:4px;font-size:4px;background:linear-gradient(90deg,#059669 0%,#10B981 55%,#F59E0B 100%);'>&nbsp;</td></tr>"
        "</table>"
        # 2. FULL-BLEED EDITORIAL BODY (NO OUTER CARD)
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='width:100%;background-color:#FFFFFF;'>"
        "<tr><td align='center' style='padding:0;'>"
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='max-width:680px;width:100%;margin:0 auto;'>"
        "<tr><td style='padding:32px 24px 28px;'>"
        f"<div style='font-size:11px;font-weight:800;letter-spacing:1.4px;text-transform:uppercase;color:{accent_color};margin-bottom:8px;'>{badge_label}</div>"
        f"<h1 style='margin:0 0 20px;font-size:24px;line-height:1.28;font-weight:800;color:#0D3B26;letter-spacing:-0.4px;'>{safe_subj}</h1>"
        f"{greeting_html}"
        f"{body_html}"
        f"{otp_strip_html}"
        # Minimal editorial security notice (borderless, left accent only)
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='margin-top:28px;border-top:1px solid #E5E7EB;'>"
        "<tr><td style='padding:18px 0 0;'>"
        "<div style='border-left:3px solid #F59E0B;padding-left:14px;'>"
        "<div style='font-size:12px;font-weight:700;color:#0D3B26;margin-bottom:3px;'>Security &amp; Privacy Notice</div>"
        "<div style='font-size:12px;line-height:1.6;color:#6B7280;'>"
        "If you did not request this email, you can safely ignore it. VidyaSetu staff will never call or message you asking for your OTP or password."
        "</div></div>"
        "</td></tr></table>"
        "</td></tr></table>"
        "</td></tr></table>"
        # 3. FULL-BLEED INSTITUTIONAL FOOTER BAND
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='width:100%;background-color:#F7F6F2;border-top:1px solid #E5E7EB;'>"
        "<tr><td align='center' style='padding:0;'>"
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='max-width:680px;width:100%;margin:0 auto;'>"
        "<tr><td style='padding:20px 24px 28px;'>"
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0'><tr>"
        "<td align='left' style='font-size:12px;color:#4B5563;'>"
        "<strong style='color:#0D3B26;'>VidyaSetu School &amp; College ERP</strong> &bull; Academic Session 2026&ndash;27"
        "</td>"
        "<td align='right' style='font-size:11px;color:#6B7280;'>Delivered via MailSetu</td>"
        "</tr></table>"
        "<div style='margin-top:10px;font-size:11px;line-height:1.5;color:#9CA3AF;'>"
        "Automated transactional email from VidyaSetu. Please do not reply directly to this message."
        "</div>"
        "</td></tr></table>"
        "</td></tr></table>"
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
