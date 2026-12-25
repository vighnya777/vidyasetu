import secrets
from datetime import datetime, timedelta
from app.core.config.settings import Config
from app.core.runtime.extensions import db
from app.models import OtpCode
from app.services.messaging.channels import normalize_indian_mobile, send_email, send_whatsapp


def request_otp(school_id: int, phone: str, purpose: str):
    normalized = normalize_indian_mobile(phone)
    if not normalized:
        return None, "Please enter a valid 10-digit Indian mobile number (+91)."

    since = datetime.utcnow() - timedelta(minutes=15)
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

    send_whatsapp(
        school_id=school_id,
        to_phone=normalized,
        body=f"Your VidyaSetu verification OTP for {purpose.replace('_', ' ')} is {code}. Valid for 10 minutes. Do not share with anyone.",
        template_code="otp_verification",
        recipient_name="Parent",
    )
    return otp, None


def verify_otp(phone: str, purpose: str, code: str) -> tuple[bool, str]:
    normalized = normalize_indian_mobile(phone)
    if not normalized:
        return False, "Invalid mobile number."
    otp = (
        OtpCode.query.filter_by(phone=normalized, purpose=purpose, used=False)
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


def _mask_contact(phone: str, email: str) -> str:
    parts = []
    norm = normalize_indian_mobile(phone)
    if norm:
        parts.append(f"+91 ******{norm[-4:]}")
    if email and "@" in email:
        local, domain = email.split("@", 1)
        parts.append(f"{local[:2]}***@{domain}")
    return " & ".join(parts) or "Registered Contact"


def request_privilege_otp(school_id: int, user):
    key = f"user:{user.id}"
    since = datetime.utcnow() - timedelta(minutes=15)
    recent_count = OtpCode.query.filter(
        OtpCode.phone == key,
        OtpCode.purpose == "privilege_elevation",
        OtpCode.created_at >= since,
    ).count()
    if recent_count >= 5:
        return None, _mask_contact(user.phone, user.email), "Too many OTP requests. Please wait 15 minutes."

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

    body = f"Your VidyaSetu security OTP to open {user.role.name if user.role else 'Staff'} Dashboard is {code}. Valid for 10 minutes."
    norm = normalize_indian_mobile(user.phone)
    if norm:
        send_whatsapp(
            school_id=school_id,
            to_phone=norm,
            body=body,
            template_code="privilege_otp",
            recipient_name=user.full_name,
        )
    if user.email:
        send_email(
            school_id=school_id,
            to_email=user.email,
            subject="VidyaSetu Privilege Verification OTP",
            body=body,
            template_code="privilege_otp",
            recipient_name=user.full_name,
        )
    return otp, _mask_contact(user.phone, user.email), None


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


def is_mock_otp_mode() -> bool:
    return not Config.whatsapp_live()
