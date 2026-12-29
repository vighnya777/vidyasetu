import secrets
from datetime import datetime, timedelta
from app.core.config.settings import Config
from app.core.runtime.extensions import db
from app.models import OtpCode
from app.services.messaging.channels import normalize_indian_mobile, send_email, send_whatsapp


def _mask_email(email: str) -> str:
    if email and "@" in email:
        local, domain = email.split("@", 1)
        return f"{local[:2]}***@{domain}"
    return "your registered email"


def _mask_contact(phone: str, email: str, whatsapp_sent: bool = False, email_sent: bool = False) -> str:
    parts = []
    norm = normalize_indian_mobile(phone)
    if whatsapp_sent and norm:
        parts.append(f"+91 ******{norm[-4:]}")
    if email_sent and email and "@" in email:
        parts.append(_mask_email(email))
    if not parts:
        if email and "@" in email:
            parts.append(_mask_email(email))
        elif norm:
            parts.append(f"+91 ******{norm[-4:]}")
    return " & ".join(parts) or "Registered Contact"


def request_email_otp(school_id: int, email: str, purpose: str = "email_verify", recipient_name: str = "User", force_new: bool = False):
    clean_email = (email or "").strip().lower()
    if not clean_email or "@" not in clean_email:
        return None, "Please enter a valid email address."

    key = f"email:{clean_email}"
    now = datetime.utcnow()
    active_existing = (
        OtpCode.query.filter(
            OtpCode.phone == key,
            OtpCode.purpose == purpose,
            OtpCode.used.is_(False),
            OtpCode.expires_at > now,
            OtpCode.attempts < 5,
        )
        .order_by(OtpCode.id.desc())
        .first()
    )
    if active_existing and not force_new:
        return active_existing, None
    if active_existing and force_new:
        elapsed = (now - (active_existing.created_at or now)).total_seconds()
        if elapsed < 45:
            wait_s = max(1, int(45 - elapsed))
            return None, f"Please wait {wait_s} seconds before requesting a new OTP."
        # Expire previous unused OTPs only when explicitly resending
        OtpCode.query.filter_by(phone=key, purpose=purpose, used=False).update({"used": True})

    since = now - timedelta(minutes=15)
    recent_count = OtpCode.query.filter(
        OtpCode.phone == key,
        OtpCode.purpose == purpose,
        OtpCode.created_at >= since,
    ).count()
    if recent_count >= 5:
        return None, "Too many OTP requests. Please wait 15 minutes before trying again."

    code = f"{secrets.randbelow(900000) + 100000}"
    otp = OtpCode(
        school_id=school_id,
        phone=key,
        purpose=purpose,
        code=code,
        expires_at=datetime.utcnow() + timedelta(minutes=10),
    )
    db.session.add(otp)
    db.session.commit()

    label = purpose.replace("_", " ").title()
    send_email(
        school_id=school_id,
        to_email=clean_email,
        subject=f"VidyaSetu Verification OTP — {label}",
        body=f"Your VidyaSetu 6-digit verification OTP for {label} is {code}. Valid for 10 minutes. Do not share this code with anyone.",
        template_code=f"otp_{purpose}",
        recipient_name=recipient_name or clean_email,
    )
    return otp, None


def verify_email_otp(email: str, purpose: str, code: str) -> tuple[bool, str]:
    clean_email = (email or "").strip().lower()
    if not clean_email or "@" not in clean_email:
        return False, "Invalid email address."
    key = f"email:{clean_email}"
    otp = (
        OtpCode.query.filter_by(phone=key, purpose=purpose, used=False)
        .order_by(OtpCode.id.desc())
        .first()
    )
    if not otp:
        return False, "No active OTP found. Please request a new OTP."
    if otp.expires_at < datetime.utcnow():
        return False, "OTP has expired. Please request a new OTP."
    if otp.attempts >= 5:
        return False, "Maximum OTP attempts exceeded. Please request a new OTP."
    if otp.code != str(code or "").strip():
        otp.attempts += 1
        db.session.commit()
        return False, "Incorrect OTP. Please try again."

    otp.used = True
    db.session.commit()
    return True, "Verified"


def request_otp(school_id: int, phone: str, purpose: str, fallback_email: str = "", recipient_name: str = "User", force_new: bool = False):
    """
    Real production OTP delivery:
    - If target is an email, or mobile number is missing/invalid, or WhatsApp gateway is unavailable
      and a fallback_email exists -> automatically delivers 6-digit OTP via MailSetu Email.
    - Otherwise delivers via WhatsApp (and also mirrors to fallback_email if present).
    """
    raw = (phone or "").strip()
    if "@" in raw:
        return request_email_otp(school_id, raw, purpose=purpose, recipient_name=recipient_name, force_new=force_new)

    normalized = normalize_indian_mobile(raw)
    clean_fallback = (fallback_email or "").strip().lower()

    if not normalized:
        if clean_fallback and "@" in clean_fallback:
            return request_email_otp(school_id, clean_fallback, purpose=purpose, recipient_name=recipient_name, force_new=force_new)
        return None, "Mobile number not available. Please provide your registered email address to receive the OTP."

    # If WhatsApp gateway is not connected/live and user has an email, automatically deliver via Email
    if not Config.whatsapp_live() and clean_fallback and "@" in clean_fallback:
        return request_email_otp(school_id, clean_fallback, purpose=purpose, recipient_name=recipient_name, force_new=force_new)

    now = datetime.utcnow()
    active_existing = (
        OtpCode.query.filter(
            OtpCode.phone == normalized,
            OtpCode.purpose == purpose,
            OtpCode.used.is_(False),
            OtpCode.expires_at > now,
            OtpCode.attempts < 5,
        )
        .order_by(OtpCode.id.desc())
        .first()
    )
    if active_existing and not force_new:
        return active_existing, None
    if active_existing and force_new:
        elapsed = (now - (active_existing.created_at or now)).total_seconds()
        if elapsed < 45:
            wait_s = max(1, int(45 - elapsed))
            return None, f"Please wait {wait_s} seconds before requesting a new OTP."
        OtpCode.query.filter_by(phone=normalized, purpose=purpose, used=False).update({"used": True})

    since = now - timedelta(minutes=15)
    recent_count = OtpCode.query.filter(
        OtpCode.phone == normalized,
        OtpCode.purpose == purpose,
        OtpCode.created_at >= since,
    ).count()
    if recent_count >= 5:
        return None, "Too many OTP requests. Please wait 15 minutes before trying again."

    code = f"{secrets.randbelow(900000) + 100000}"
    otp = OtpCode(
        school_id=school_id,
        phone=normalized,
        purpose=purpose,
        code=code,
        expires_at=datetime.utcnow() + timedelta(minutes=10),
    )
    db.session.add(otp)
    db.session.commit()

    body = f"Your VidyaSetu verification OTP for {purpose.replace('_', ' ')} is {code}. Valid for 10 minutes. Do not share with anyone."
    send_whatsapp(
        school_id=school_id,
        to_phone=normalized,
        body=body,
        template_code="otp_verification",
        recipient_name=recipient_name,
    )
    if clean_fallback and "@" in clean_fallback:
        send_email(
            school_id=school_id,
            to_email=clean_fallback,
            subject="VidyaSetu Verification OTP",
            body=body,
            template_code="otp_verification",
            recipient_name=recipient_name,
        )
    return otp, None


def verify_otp(phone: str, purpose: str, code: str, fallback_email: str = "") -> tuple[bool, str]:
    raw = (phone or "").strip()
    if "@" in raw:
        return verify_email_otp(raw, purpose, code)
    normalized = normalize_indian_mobile(raw)
    clean_fallback = (fallback_email or "").strip().lower()
    if not normalized:
        if clean_fallback and "@" in clean_fallback:
            return verify_email_otp(clean_fallback, purpose, code)
        return False, "Invalid mobile number or email."
    otp = (
        OtpCode.query.filter_by(phone=normalized, purpose=purpose, used=False)
        .order_by(OtpCode.id.desc())
        .first()
    )
    if not otp and clean_fallback and "@" in clean_fallback:
        return verify_email_otp(clean_fallback, purpose, code)
    if not otp:
        return False, "No active OTP found. Please request a new OTP."
    if otp.expires_at < datetime.utcnow():
        return False, "OTP has expired. Please request a new OTP."
    if otp.attempts >= 5:
        return False, "Maximum OTP attempts exceeded. Please request a new OTP."
    if otp.code != str(code or "").strip():
        otp.attempts += 1
        db.session.commit()
        return False, "Incorrect OTP. Please try again."

    otp.used = True
    db.session.commit()
    return True, "Verified"


def request_privilege_otp(school_id: int, user, force_new: bool = False):
    """
    Real production 2FA OTP for Admin / Staff Dashboard elevation.
    Automatically delivers to Email via MailSetu whenever mobile number is unavailable or WhatsApp is offline.
    """
    key = f"user:{user.id}"
    now = datetime.utcnow()
    active_existing = (
        OtpCode.query.filter(
            OtpCode.phone == key,
            OtpCode.purpose == "privilege_elevation",
            OtpCode.used.is_(False),
            OtpCode.expires_at > now,
            OtpCode.attempts < 5,
        )
        .order_by(OtpCode.id.desc())
        .first()
    )
    if active_existing and not force_new:
        return active_existing, _mask_contact(user.verified_phone, user.email, email_sent=bool(user.email)), None
    if active_existing and force_new:
        elapsed = (now - (active_existing.created_at or now)).total_seconds()
        if elapsed < 45:
            wait_s = max(1, int(45 - elapsed))
            return None, _mask_contact(user.verified_phone, user.email), f"Please wait {wait_s} seconds before requesting a new OTP."
        OtpCode.query.filter_by(phone=key, purpose="privilege_elevation", used=False).update({"used": True})

    since = now - timedelta(minutes=15)
    recent_count = OtpCode.query.filter(
        OtpCode.phone == key,
        OtpCode.purpose == "privilege_elevation",
        OtpCode.created_at >= since,
    ).count()
    if recent_count >= 5:
        return None, _mask_contact(user.verified_phone, user.email), "Too many OTP requests. Please wait 15 minutes."

    norm = normalize_indian_mobile(user.verified_phone)
    has_email = bool(user.email and "@" in user.email)
    if not norm and not has_email:
        return None, "No contact configured", "No mobile number or email is linked to your account. Contact Super Admin."

    code = f"{secrets.randbelow(900000) + 100000}"
    otp = OtpCode(
        school_id=school_id,
        phone=key,
        purpose="privilege_elevation",
        code=code,
        expires_at=datetime.utcnow() + timedelta(minutes=10),
    )
    db.session.add(otp)
    db.session.commit()

    body = f"Your VidyaSetu security OTP to open {user.role.name if user.role else 'Staff'} Dashboard is {code}. Valid for 10 minutes. Never share this code."
    wa_sent = False
    email_sent = False
    if norm and Config.whatsapp_live():
        send_whatsapp(
            school_id=school_id,
            to_phone=norm,
            body=body,
            template_code="privilege_otp",
            recipient_name=user.full_name,
        )
        wa_sent = True
    if has_email:
        send_email(
            school_id=school_id,
            to_email=user.email,
            subject="VidyaSetu Admin Security OTP",
            body=body,
            template_code="privilege_otp",
            recipient_name=user.full_name,
        )
        email_sent = True
    return otp, _mask_contact(user.verified_phone, user.email, whatsapp_sent=wa_sent, email_sent=email_sent), None


def verify_privilege_otp(user, code: str) -> tuple[bool, str]:
    key = f"user:{user.id}"
    otp = (
        OtpCode.query.filter_by(phone=key, purpose="privilege_elevation", used=False)
        .order_by(OtpCode.id.desc())
        .first()
    )
    if not otp:
        return False, "No active OTP found. Please request a new OTP."
    if otp.expires_at < datetime.utcnow():
        return False, "OTP has expired. Please request a new OTP."
    if otp.attempts >= 5:
        return False, "Maximum OTP attempts exceeded. Please request a new OTP."
    if otp.code != str(code or "").strip():
        otp.attempts += 1
        db.session.commit()
        return False, "Incorrect OTP. Please try again."

    otp.used = True
    db.session.commit()
    return True, "Verified"


def request_whatsapp_phone_otp(
    school_id: int,
    phone: str,
    purpose: str = "phone_change",
    recipient_name: str = "User",
    force_new: bool = False,
):
    """
    Strictly deliver a 6-digit OTP via WhatsApp ONLY (no email fallback) so fake or
    non-WhatsApp mobile numbers can never be verified.
    """
    normalized = normalize_indian_mobile(phone)
    if not normalized:
        return None, "Please enter a valid 10-digit Indian mobile number (starting with 6-9)."

    if not Config.whatsapp_live():
        return None, "WhatsApp verification gateway is currently offline. Please try again later."

    key = f"wa:{normalized}"
    now = datetime.utcnow()
    active_existing = (
        OtpCode.query.filter(
            OtpCode.phone == key,
            OtpCode.purpose == purpose,
            OtpCode.used.is_(False),
            OtpCode.expires_at > now,
            OtpCode.attempts < 5,
        )
        .order_by(OtpCode.id.desc())
        .first()
    )
    if active_existing and force_new:
        elapsed = (now - (active_existing.created_at or now)).total_seconds()
        if elapsed < 45:
            wait_s = max(1, int(45 - elapsed))
            return None, f"Please wait {wait_s} seconds before requesting a new WhatsApp OTP."
        OtpCode.query.filter_by(phone=key, purpose=purpose, used=False).update({"used": True})
    elif active_existing and not force_new:
        OtpCode.query.filter_by(phone=key, purpose=purpose, used=False).update({"used": True})

    since = now - timedelta(minutes=15)
    recent_count = OtpCode.query.filter(
        OtpCode.phone == key,
        OtpCode.purpose == purpose,
        OtpCode.created_at >= since,
    ).count()
    if recent_count >= 5:
        return None, "Too many WhatsApp OTP requests. Please wait 15 minutes before trying again."

    code = f"{secrets.randbelow(900000) + 100000}"
    otp = OtpCode(
        school_id=school_id,
        phone=key,
        purpose=purpose,
        code=code,
        expires_at=datetime.utcnow() + timedelta(minutes=10),
    )
    db.session.add(otp)
    db.session.commit()

    body = (
        f"VidyaSetu Security OTP: *{code}*\n\n"
        f"Use this 6-digit code to verify your WhatsApp number on VidyaSetu. "
        f"Valid for 10 minutes. Do not share this code with anyone."
    )
    msg_log, ok = send_whatsapp(
        school_id=school_id,
        to_phone=normalized,
        body=body,
        template_code=f"otp_{purpose}",
        recipient_name=recipient_name or normalized,
        async_send=False,
    )
    if not ok or (msg_log and getattr(msg_log, "status", "") == "Failed"):
        otp.used = True
        db.session.commit()
        return None, "Could not deliver WhatsApp OTP to this number. Please check that it is an active WhatsApp number and try again."

    return otp, None


def verify_whatsapp_phone_otp(phone: str, purpose: str, code: str) -> tuple[bool, str]:
    normalized = normalize_indian_mobile(phone)
    if not normalized:
        return False, "Invalid mobile number."
    key = f"wa:{normalized}"
    otp = (
        OtpCode.query.filter_by(phone=key, purpose=purpose, used=False)
        .order_by(OtpCode.id.desc())
        .first()
    )
    if not otp:
        return False, "No active WhatsApp OTP found. Please request a new OTP."
    if otp.expires_at < datetime.utcnow():
        return False, "WhatsApp OTP has expired. Please request a new OTP."
    if otp.attempts >= 5:
        return False, "Maximum OTP attempts exceeded. Please request a new OTP."
    if otp.code != str(code or "").strip():
        otp.attempts += 1
        db.session.commit()
        return False, "Incorrect WhatsApp OTP. Please try again."

    otp.used = True
    db.session.commit()
    return True, "Verified"
