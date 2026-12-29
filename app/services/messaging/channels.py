import html as html_lib
import re
import smtplib
import threading
import time
import uuid
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from urllib.parse import urlparse
import requests
from app.core.config.settings import Config
from app.core.runtime.extensions import db
from app.core.runtime.toggles import get_feature_toggles
from app.models import MessageLog

_WA_STATUS_CACHE = {"ts": 0.0, "key": "", "data": None}
_WA_STATUS_TTL_SEC = 15.0
_WA_EVENT_ID_RE = re.compile(r"[^A-Za-z0-9_.:-]")


def normalize_indian_mobile(phone: str) -> str:
    digits = re.sub(r"\D", "", str(phone or ""))
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) != 10 or digits[0] not in "6789":
        return ""
    return f"+91{digits}"


def _is_loopback_gateway(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return host in ("127.0.0.1", "localhost", "::1")


def _prefer_shraddha_protocol() -> bool:
    mode = (getattr(Config, "WHATSAPP_GATEWAY_MODE", "auto") or "auto").lower()
    if mode == "shraddha":
        return True
    if mode == "local":
        return False
    send_path = (getattr(Config, "WHATSAPP_GATEWAY_SEND_PATH", "") or "").strip()
    if "ambai" in send_path.lower():
        return True
    return not _is_loopback_gateway(Config.WHATSAPP_GATEWAY_URL)


def _make_wa_event_id(log_id=None, dedupe_key: str = "") -> str:
    """Build a Shraddha-compliant idempotency event_id matching ^[A-Za-z0-9_.:-]{1,160}$."""
    raw = str(dedupe_key or "").strip()
    if raw:
        cleaned = _WA_EVENT_ID_RE.sub("_", raw)[:150]
        if cleaned:
            return f"vs-{cleaned}"[:160]
    if log_id:
        return f"vs-msg-{log_id}"
    return f"vs-{uuid.uuid4().hex[:20]}"


def _is_otp_message(template_code: str = "", body: str = "") -> bool:
    tc = str(template_code or "").lower()
    b = str(body or "").lower()
    return ("otp" in tc) or ("otp" in b) or ("verification code" in b)


def _post_whatsapp_gateway(normalized: str, body: str, event_id: str, timeout: int = 20):
    """
    Send a WhatsApp message supporting both:
    - Shraddha hosted gateway: POST /api/ambai/send-message {"to", "message", "event_id"}
    - Local bundled gateway:   POST /api/send               {"to", "text"}
    Returns (status, provider_id, error_message).
    """
    base_url = Config.WHATSAPP_GATEWAY_URL
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {Config.WHATSAPP_GATEWAY_API_KEY}",
        "X-VidyaSetu-Internal": "1",
    }
    custom_path = (getattr(Config, "WHATSAPP_GATEWAY_SEND_PATH", "") or "").strip()
    prefer_shraddha = _prefer_shraddha_protocol()

    if custom_path:
        path = custom_path if custom_path.startswith("/") else f"/{custom_path}"
        attempts = [
            (
                path,
                {"to": normalized, "message": str(body or "")[:4000], "event_id": event_id}
                if "ambai" in path.lower()
                else {"to": normalized, "text": str(body or "")[:4000]},
            )
        ]
    elif prefer_shraddha:
        attempts = [
            ("/api/ambai/send-message", {"to": normalized, "message": str(body or "")[:4000], "event_id": event_id}),
            ("/api/send", {"to": normalized, "text": str(body or "")[:4000]}),
        ]
    else:
        attempts = [
            ("/api/send", {"to": normalized, "text": str(body or "")[:4000]}),
            ("/api/ambai/send-message", {"to": normalized, "message": str(body or "")[:4000], "event_id": event_id}),
        ]

    last_err = ""
    for idx, (path, payload) in enumerate(attempts):
        try:
            resp = requests.post(
                f"{base_url}{path}",
                json=payload,
                headers=headers,
                timeout=timeout,
            )
        except Exception as exc:
            return "Failed", "WA-GW", str(exc)[:400]

        if resp.status_code == 404 and idx + 1 < len(attempts):
            continue

        try:
            data = resp.json() if resp.content else {}
        except Exception:
            data = {}

        if resp.status_code in (200, 201) and data.get("success"):
            pid = str(data.get("event_id") or data.get("messageId") or event_id or "WA-GW")[:120]
            return "Sent", pid, ""

        err_text = str(data.get("error") or resp.text or f"HTTP {resp.status_code}")[:400]
        err_low = err_text.lower()
        if resp.status_code == 503 and ("unknown outcome" in err_low or "outcome is unknown" in err_low or "automatic retry is paused" in err_low):
            return "Failed (Unknown Outcome)", "WA-UNKNOWN", err_text
        if resp.status_code == 503 and "not connected" in err_low:
            return "Queued (Gateway Offline)", "WA-OFFLINE", err_text
        last_err = err_text
        return "Failed", "WA-GW", last_err

    return "Failed", "WA-GW", last_err or "WhatsApp gateway endpoint returned 404."


def get_whatsapp_gateway_status(force_refresh: bool = False):
    if not Config.whatsapp_live():
        return {"configured": False, "connected": False, "mode": "Not Configured", "qr": None, "qr_data_url": None}

    cache_key = f"{Config.WHATSAPP_GATEWAY_URL}|{len(Config.WHATSAPP_GATEWAY_API_KEY)}"
    now = time.monotonic()
    if (
        not force_refresh
        and _WA_STATUS_CACHE["data"] is not None
        and _WA_STATUS_CACHE["key"] == cache_key
        and (now - _WA_STATUS_CACHE["ts"]) < _WA_STATUS_TTL_SEC
    ):
        return dict(_WA_STATUS_CACHE["data"])

    headers = {
        "Authorization": f"Bearer {Config.WHATSAPP_GATEWAY_API_KEY}",
        "X-VidyaSetu-Internal": "1",
    }
    result = {"configured": True, "connected": False, "mode": "Offline", "qr": None, "qr_data_url": None}
    try:
        # 1. Try standard /api/status (local gateway or bearer-enabled status endpoint)
        resp = requests.get(f"{Config.WHATSAPP_GATEWAY_URL}/api/status", headers=headers, timeout=4)
        if resp.status_code == 200:
            data = resp.json() if resp.content else {}
            is_conn = bool(data.get("connected") or data.get("whatsappConnected"))
            qr_url = data.get("qrDataUrl") or data.get("qr")
            result = {
                **data,
                "configured": True,
                "connected": is_conn,
                "mode": "Connected" if is_conn else "Waiting for QR",
                "qr": qr_url,
                "qr_data_url": qr_url,
            }
        elif resp.status_code == 401:
            # 2. Shraddha protects /api/status with dashboard session cookie;
            #    verify /healthz + Bearer token auth on /api/ambai/send-message with empty {}.
            hz = requests.get(f"{Config.WHATSAPP_GATEWAY_URL}/healthz", timeout=4)
            if hz.status_code == 200:
                probe = requests.post(
                    f"{Config.WHATSAPP_GATEWAY_URL}/api/ambai/send-message",
                    json={},
                    headers={**headers, "Content-Type": "application/json"},
                    timeout=5,
                )
                try:
                    pdata = probe.json() if probe.content else {}
                except Exception:
                    pdata = {}
                if probe.status_code == 400:
                    # Passed 503/426/401 auth gates and reached payload validation => Token valid!
                    result = {
                        "configured": True,
                        "connected": True,
                        "mode": "Shraddha API",
                        "message": "Shraddha WhatsApp gateway is online and Bearer token verified.",
                        "qr": None,
                        "qr_data_url": None,
                    }
                elif probe.status_code == 401:
                    result = {
                        "configured": True,
                        "connected": False,
                        "mode": "Auth Error",
                        "error": "Bearer token rejected (401 Unauthorized). Check WHATSAPP_GATEWAY_API_KEY.",
                        "qr": None,
                        "qr_data_url": None,
                    }
                else:
                    result = {
                        "configured": True,
                        "connected": False,
                        "mode": f"HTTP {probe.status_code}",
                        "error": str(pdata.get("error") or probe.text or f"HTTP {probe.status_code}")[:180],
                        "qr": None,
                        "qr_data_url": None,
                    }
            else:
                result["error"] = f"Gateway health check returned HTTP {hz.status_code}."
        else:
            result["error"] = f"Gateway status returned HTTP {resp.status_code}."
    except Exception as exc:
        result = {"configured": True, "connected": False, "mode": "Offline", "error": str(exc)[:180], "qr": None, "qr_data_url": None}

    _WA_STATUS_CACHE["ts"] = now
    _WA_STATUS_CACHE["key"] = cache_key
    _WA_STATUS_CACHE["data"] = dict(result)
    return result


def _safe_log_body(body: str, template_code: str = "") -> str:
    s = str(body or "")
    if _is_otp_message(template_code, s):
        return re.sub(r"\b\d{4,8}\b", "••••••", s)
    return s


def _trigger_fallback_channels(
    school_id,
    body,
    template_code="custom",
    recipient_name="",
    dedupe_key="",
    fallback_email="",
    fallback_user_id=None,
    fallback_subject="Campus Notification",
    fallback_link="/student/",
    async_send=True,
):
    toggles = get_feature_toggles(school_id)
    if not toggles.get("whatsapp_email_bell_fallback", True):
        return []
    fallbacks_used = []
    if fallback_email and toggles.get("auto_email_notifications", True):
        send_email(
            school_id,
            fallback_email,
            fallback_subject,
            body,
            template_code=template_code,
            recipient_name=recipient_name,
            dedupe_key=f"{dedupe_key}:email" if dedupe_key else "",
            async_send=async_send,
        )
        fallbacks_used.append("Email")
    if fallback_user_id and toggles.get("auto_push_notifications", True):
        try:
            from app.models.campus.communication import InAppNotification
            db.session.add(
                InAppNotification(
                    school_id=school_id,
                    user_id=int(fallback_user_id),
                    category=template_code or "general",
                    title=str(fallback_subject or "Campus Notification")[:180],
                    body=str(body or "")[:1000],
                    link_url=fallback_link or "/student/",
                )
            )
            db.session.commit()
            fallbacks_used.append("Bell")
        except Exception:
            db.session.rollback()
    return fallbacks_used


def _dispatch_whatsapp_bg(app_obj, log_id, normalized, body, event_id, fallback_ctx=None):
    with app_obj.app_context():
        status, provider_id, error_message = _post_whatsapp_gateway(
            normalized, body, event_id=event_id, timeout=20
        )
        try:
            row = db.session.get(MessageLog, log_id)
            if row:
                row.status = status
                row.provider_id = provider_id
                row.error_message = error_message
                db.session.commit()
        except Exception:
            db.session.rollback()

        if status != "Sent" and fallback_ctx:
            try:
                _trigger_fallback_channels(**fallback_ctx, async_send=False)
            except Exception:
                db.session.rollback()


def send_whatsapp(
    school_id,
    to_phone,
    body,
    template_code="custom",
    recipient_name="",
    dedupe_key="",
    async_send=True,
    _fallback_ctx=None,
):
    normalized = normalize_indian_mobile(to_phone) or str(to_phone or "").strip()
    if dedupe_key:
        existing = MessageLog.query.filter_by(
            school_id=school_id, channel="WhatsApp", dedupe_key=dedupe_key
        ).first()
        if existing:
            return existing, False

    # Block WhatsApp messages/OTPs to any user account whose mobile number is not yet OTP-verified
    # (allow otp_phone_change so users can verify their existing/new number via WhatsApp OTP)
    if not str(template_code or "").startswith("otp_phone_"):
        try:
            from app.models import User as _WaUser
            _d10 = normalized[-10:] if len(normalized) >= 10 else normalized
            _matched_users = _WaUser.query.filter(
                _WaUser.phone.in_([normalized, _d10, f"+91{_d10}", f"91{_d10}"])
            ).all()
            if _matched_users and not any(bool(getattr(_mu, "phone_verified", False)) for _mu in _matched_users):
                _skip_log = MessageLog(
                    school_id=school_id,
                    channel="WhatsApp",
                    recipient_name=recipient_name or "",
                    to_address=normalized,
                    template_code=template_code,
                    body="Skipped: recipient WhatsApp number not verified via OTP",
                    status="Skipped",
                    provider_id="UNVERIFIED-PHONE",
                    dedupe_key=dedupe_key or "",
                )
                db.session.add(_skip_log)
                db.session.commit()
                return _skip_log, False
        except Exception:
            pass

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
            event_id = _make_wa_event_id(log_id=log.id, dedupe_key=dedupe_key)
            app_obj = current_app._get_current_object()
            threading.Thread(
                target=_dispatch_whatsapp_bg,
                args=(app_obj, log.id, normalized, body, event_id, _fallback_ctx),
                daemon=True,
            ).start()
            return log, True

    if Config.whatsapp_live():
        event_id = _make_wa_event_id(dedupe_key=dedupe_key)
        status, provider_id, error_message = _post_whatsapp_gateway(
            normalized, body, event_id=event_id, timeout=20
        )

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


def _retryable_whatsapp_query(school_id: int):
    """Retry only offline-queued or retryable failed non-OTP WhatsApp rows (never in-flight Queued or Unknown Outcome)."""
    return MessageLog.query.filter(
        MessageLog.school_id == school_id,
        MessageLog.channel == "WhatsApp",
        MessageLog.status.in_(["Queued (Gateway Offline)", "Failed"]),
        ~MessageLog.template_code.ilike("%otp%"),
        ~MessageLog.body.contains("••••••"),
    )


def flush_queued_whatsapp(school_id: int, limit: int = 25):
    """Retry queued/offline non-OTP WhatsApp messages once the gateway is connected."""
    gw = get_whatsapp_gateway_status(force_refresh=True)
    if not gw.get("connected"):
        queued_cnt = _retryable_whatsapp_query(school_id).count()
        return {
            "connected": False,
            "sent": 0,
            "failed": 0,
            "remaining": queued_cnt,
            "reason": gw.get("error") or "WhatsApp gateway is still offline. Connect WHATSAPP_GATEWAY_URL first.",
        }

    pending = (
        _retryable_whatsapp_query(school_id)
        .order_by(MessageLog.created_at.asc())
        .limit(limit)
        .all()
    )
    sent = 0
    failed = 0
    for row in pending:
        if _is_otp_message(row.template_code, row.body):
            row.status = "Expired (OTP)"
            row.error_message = "OTP messages are never retried from queue."
            continue
        event_id = _make_wa_event_id(log_id=row.id, dedupe_key=row.dedupe_key)
        status, provider_id, error_message = _post_whatsapp_gateway(
            row.to_address, row.body, event_id=event_id, timeout=20
        )
        row.status = status
        row.provider_id = provider_id
        row.error_message = error_message
        if status == "Sent":
            sent += 1
        else:
            failed += 1
    db.session.commit()
    remaining = _retryable_whatsapp_query(school_id).count()
    return {"connected": True, "sent": sent, "failed": failed, "remaining": remaining, "reason": ""}


def send_whatsapp_with_fallback(
    school_id,
    to_phone,
    body,
    template_code="custom",
    recipient_name="",
    dedupe_key="",
    fallback_email="",
    fallback_user_id=None,
    fallback_subject="Campus Notification",
    fallback_link="/student/",
    async_send=True,
):
    """Send WhatsApp (queueing if offline) and automatically fall back to Email + In-App Bell only if WhatsApp fails/offline."""
    fallback_ctx = {
        "school_id": school_id,
        "body": body,
        "template_code": template_code,
        "recipient_name": recipient_name,
        "dedupe_key": dedupe_key,
        "fallback_email": fallback_email,
        "fallback_user_id": fallback_user_id,
        "fallback_subject": fallback_subject,
        "fallback_link": fallback_link,
    }
    wa_log, created = (None, False)
    if to_phone:
        wa_log, created = send_whatsapp(
            school_id,
            to_phone,
            body,
            template_code=template_code,
            recipient_name=recipient_name,
            dedupe_key=dedupe_key,
            async_send=async_send,
            _fallback_ctx=fallback_ctx if async_send else None,
        )
    # If async dispatch is in flight (status == "Queued"), fallback will fire in _dispatch_whatsapp_bg ONLY on failure.
    wa_delivered_or_pending = bool(wa_log and wa_log.status in ("Sent", "Delivered", "Read", "Queued"))
    fallbacks_used = []
    if not wa_delivered_or_pending:
        fallbacks_used = _trigger_fallback_channels(**fallback_ctx, async_send=async_send)
    return wa_log, fallbacks_used
