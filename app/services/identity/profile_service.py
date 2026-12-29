import io
import os
import re
import secrets
from datetime import date, datetime, timedelta
from PIL import Image
from flask import current_app
from sqlalchemy import func
from app.core.runtime.extensions import db
from app.models import (
    OtpCode,
    Parent,
    ProfileAuditLog,
    Role,
    SchoolClass,
    Section,
    Staff,
    Student,
    StudentParent,
    User,
)
from app.services.messaging.channels import send_email
from app.services.messaging.otp_service import (
    request_email_otp,
    request_whatsapp_phone_otp,
    verify_email_otp,
    verify_whatsapp_phone_otp,
)
from app.services.system.audit_service import log_audit

MAX_PHOTO_BYTES = 2 * 1024 * 1024  # 2 MB
ALLOWED_IMAGE_FORMATS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}

BLOOD_GROUPS = ["", "A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]
GENDERS = ["", "Male", "Female", "Other"]

# Strict allow-lists for self-service profile edits (mass-assignment protection)
USER_SELF_PERSONAL_FIELDS = {
    "full_name",
    "dob",
    "gender",
    "blood_group",
    "father_name",
    "mother_name",
    "guardian_name",
    "previous_school",
}

USER_SELF_CONTACT_FIELDS = {
    "alternate_mobile",
    "address",
    "city",
    "pincode",
    "emergency_contact_name",
    "emergency_contact_number",
}

LOCKED_SELF_FIELDS = {
    "username",
    "roll_number",
    "admission_no",
    "gr_number",
    "class_id",
    "section_id",
    "role_id",
    "status",
    "is_active",
    "academic_year",
    "fee_structure",
}

FIELD_LABELS = {
    "full_name": "Full Name",
    "dob": "Date of Birth",
    "gender": "Gender",
    "blood_group": "Blood Group",
    "father_name": "Father Name",
    "mother_name": "Mother Name",
    "guardian_name": "Guardian Name",
    "previous_school": "Previous School",
    "phone": "Mobile / WhatsApp Number",
    "alternate_mobile": "Alternate Mobile Number",
    "address": "Residential Address",
    "city": "City",
    "pincode": "PIN Code",
    "emergency_contact_name": "Emergency Contact Name",
    "emergency_contact_number": "Emergency Contact Number",
    "email": "Email Address",
    "profile_photo": "Profile Photo",
    "username": "Username",
    "role": "Role",
    "is_active": "Account Status",
    "class_section": "Class & Section",
    "roll_number": "Roll Number",
    "admission_no": "Admission Number",
    "gr_number": "GR Number",
    "student_status": "Student Status",
}

# In-memory rate limiter for password change attempts (per user_id)
_PWD_FAILURES: dict[int, list[datetime]] = {}
PWD_MAX_FAILS = 5
PWD_WINDOW_MINUTES = 15


def _profile_upload_dir() -> str:
    d = os.path.join(current_app.static_folder, "uploads", "profiles")
    os.makedirs(d, exist_ok=True)
    return d


def _normalize_mobile_10(raw: str) -> str:
    val = (raw or "").strip()
    if not val:
        return ""
    digits = re.sub(r"\D+", "", val)
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits


def _is_valid_indian_mobile(digits: str) -> bool:
    return bool(re.fullmatch(r"[6-9]\d{9}", digits or ""))


def _parse_dob(raw: str) -> tuple[date | None, str | None]:
    val = (raw or "").strip()
    if not val:
        return None, None
    try:
        parsed = datetime.strptime(val, "%Y-%m-%d").date()
    except ValueError:
        return None, "Please enter a valid date of birth (YYYY-MM-DD)."
    if parsed > date.today():
        return None, "Date of birth cannot be in the future."
    if parsed < date(1920, 1, 1):
        return None, "Date of birth must be after 1920."
    return parsed, None


def _get_linked_records(user: User):
    student = Student.query.filter_by(user_id=user.id).first()
    parent = None
    if student:
        parent = student.primary_parent
    if not parent:
        parent = Parent.query.filter_by(user_id=user.id).first()
    staff = Staff.query.filter_by(user_id=user.id).first()
    return student, parent, staff


def get_user_profile_data(user: User, linked=None) -> dict:
    """Single source of truth view of a user's profile across User + Student/Parent/Staff."""
    student, parent, staff = linked if linked is not None else _get_linked_records(user)
    dob_val = user.dob or (student.dob if student else None) or (staff.dob if staff else None)
    gender_val = (user.gender or (student.gender if student else "") or "").strip()
    blood_val = (user.blood_group or (student.blood_group if student else "") or "").strip()
    phone_val = (
        user.phone
        or (parent.whatsapp_number if parent else "")
        or (staff.phone if staff else "")
        or ""
    ).strip()
    alt_mobile = (
        user.alternate_mobile
        or (student.alternate_mobile if student else "")
        or (parent.secondary_mobile if parent else "")
        or ""
    ).strip()
    address_val = (
        user.address
        or (student.address if student else "")
        or (parent.address if parent else "")
        or ""
    ).strip()
    city_val = (user.city or (student.city if student else "") or "").strip()
    pincode_val = (user.pincode or (student.pincode if student else "") or "").strip()
    father_val = (
        (student.father_name if student else "")
        or (parent.father_name if parent else "")
        or ""
    ).strip()
    mother_val = (
        (student.mother_name if student else "")
        or (parent.mother_name if parent else "")
        or ""
    ).strip()
    guardian_val = (
        user.guardian_name
        or (student.guardian_name if student else "")
        or (parent.guardian_name if parent else "")
        or ""
    ).strip()
    prev_school = (student.previous_school if student else "") or ""
    emg_name = (
        user.emergency_contact_name
        or (student.emergency_contact_name if student else "")
        or ""
    ).strip()
    emg_num = (
        user.emergency_contact_number
        or (student.emergency_contact_number if student else "")
        or ""
    ).strip()

    updated_by_label = ""
    if user.profile_updated_by_id:
        if user.profile_updated_by_id == user.id:
            updated_by_label = "user"
        else:
            actor = db.session.get(User, user.profile_updated_by_id)
            updated_by_label = actor.full_name if actor else "Admin"

    return {
        "user": user,
        "student": student,
        "parent": parent,
        "staff": staff,
        "full_name": (user.full_name or "").strip(),
        "dob": dob_val.strftime("%Y-%m-%d") if dob_val else "",
        "dob_obj": dob_val,
        "gender": gender_val,
        "blood_group": blood_val,
        "phone": phone_val,
        "alternate_mobile": alt_mobile,
        "address": address_val,
        "city": city_val,
        "pincode": pincode_val,
        "father_name": father_val,
        "mother_name": mother_val,
        "guardian_name": guardian_val,
        "previous_school": prev_school,
        "emergency_contact_name": emg_name,
        "emergency_contact_number": emg_num,
        "updated_by_label": updated_by_label,
    }


def validate_personal_form(form_data: dict, is_student: bool = False) -> tuple[dict, dict]:
    errors = {}
    cleaned = {}

    full_name = (form_data.get("full_name") or "").strip()
    if not full_name:
        errors["full_name"] = "Full name is required."
    elif len(full_name) < 2 or len(full_name) > 120:
        errors["full_name"] = "Full name must be between 2 and 120 characters."
    else:
        cleaned["full_name"] = full_name

    dob_obj, dob_err = _parse_dob(form_data.get("dob", ""))
    if dob_err:
        errors["dob"] = dob_err
    else:
        cleaned["dob"] = dob_obj

    gender = (form_data.get("gender") or "").strip()
    if gender not in GENDERS:
        errors["gender"] = "Please choose a valid gender option."
    else:
        cleaned["gender"] = gender

    blood = (form_data.get("blood_group") or "").strip().upper()
    if blood not in BLOOD_GROUPS:
        errors["blood_group"] = "Please select a valid blood group."
    else:
        cleaned["blood_group"] = blood

    guardian = (form_data.get("guardian_name") or "").strip()
    if len(guardian) > 120:
        errors["guardian_name"] = "Guardian name must be 120 characters or less."
    else:
        cleaned["guardian_name"] = guardian

    if is_student or "father_name" in form_data:
        father = (form_data.get("father_name") or "").strip()
        if len(father) > 120:
            errors["father_name"] = "Father name must be 120 characters or less."
        else:
            cleaned["father_name"] = father

    if is_student or "mother_name" in form_data:
        mother = (form_data.get("mother_name") or "").strip()
        if len(mother) > 120:
            errors["mother_name"] = "Mother name must be 120 characters or less."
        else:
            cleaned["mother_name"] = mother

    if is_student or "previous_school" in form_data:
        prev = (form_data.get("previous_school") or "").strip()
        if len(prev) > 200:
            errors["previous_school"] = "Previous school must be 200 characters or less."
        else:
            cleaned["previous_school"] = prev

    return cleaned, errors


def validate_contact_form(form_data: dict) -> tuple[dict, dict]:
    errors = {}
    cleaned = {}

    phone_raw = (form_data.get("phone") or "").strip()
    if phone_raw:
        digits = _normalize_mobile_10(phone_raw)
        if not _is_valid_indian_mobile(digits):
            errors["phone"] = "Enter a valid 10-digit Indian mobile number starting with 6-9."
        else:
            cleaned["phone"] = digits
    else:
        cleaned["phone"] = ""

    alt_raw = (form_data.get("alternate_mobile") or "").strip()
    if alt_raw:
        alt_digits = _normalize_mobile_10(alt_raw)
        if not _is_valid_indian_mobile(alt_digits):
            errors["alternate_mobile"] = "Enter a valid 10-digit Indian mobile number."
        else:
            cleaned["alternate_mobile"] = alt_digits
    else:
        cleaned["alternate_mobile"] = ""

    address = (form_data.get("address") or "").strip()
    if len(address) > 500:
        errors["address"] = "Address must be 500 characters or less."
    else:
        cleaned["address"] = address

    city = (form_data.get("city") or "").strip()
    if len(city) > 100:
        errors["city"] = "City must be 100 characters or less."
    else:
        cleaned["city"] = city

    pincode = (form_data.get("pincode") or "").strip()
    if pincode and not re.fullmatch(r"\d{6}", pincode):
        errors["pincode"] = "PIN code must be exactly 6 digits."
    else:
        cleaned["pincode"] = pincode

    emg_name = (form_data.get("emergency_contact_name") or "").strip()
    if len(emg_name) > 120:
        errors["emergency_contact_name"] = "Emergency contact name must be 120 characters or less."
    else:
        cleaned["emergency_contact_name"] = emg_name

    emg_raw = (form_data.get("emergency_contact_number") or "").strip()
    if emg_raw:
        emg_digits = _normalize_mobile_10(emg_raw)
        if not _is_valid_indian_mobile(emg_digits):
            errors["emergency_contact_number"] = "Enter a valid 10-digit Indian mobile number."
        else:
            cleaned["emergency_contact_number"] = emg_digits
    else:
        cleaned["emergency_contact_number"] = ""

    return cleaned, errors


def _fmt_val(v) -> str:
    if v is None:
        return ""
    if isinstance(v, date):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, bool):
        return "Active" if v else "Inactive"
    return str(v).strip()


def _log_change(logs: list, user_id: int, actor_id: int, field_key: str, old_v, new_v):
    o = _fmt_val(old_v)
    n = _fmt_val(new_v)
    if o != n:
        logs.append(
            ProfileAuditLog(
                user_id=user_id,
                changed_by_user_id=actor_id,
                field_name=FIELD_LABELS.get(field_key, field_key),
                old_value=o or "(empty)",
                new_value=n or "(empty)",
            )
        )


def save_profile_fields(
    target_user: User,
    actor_user: User,
    updates: dict,
    allow_locked: bool = False,
) -> tuple[bool, str, int]:
    """
    Atomically update User + linked Student/Parent/Staff in a single transaction,
    enforcing mass-assignment protection and recording ProfileAuditLog entries.
    Returns (ok, error_message, change_count).
    """
    allowed = USER_SELF_PERSONAL_FIELDS | USER_SELF_CONTACT_FIELDS
    if not allow_locked:
        # Strip any locked/unknown fields strictly on server
        safe_updates = {k: v for k, v in updates.items() if k in allowed}
    else:
        safe_updates = dict(updates)

    student, parent, staff = _get_linked_records(target_user)
    before = get_user_profile_data(target_user, linked=(student, parent, staff))
    logs: list[ProfileAuditLog] = []

    try:
        # Personal & Contact fields
        if "full_name" in safe_updates:
            new_name = safe_updates["full_name"]
            _log_change(logs, target_user.id, actor_user.id, "full_name", target_user.full_name, new_name)
            target_user.full_name = new_name
            if student:
                parts = new_name.split(" ", 1)
                student.first_name = parts[0][:100]
                student.last_name = (parts[1] if len(parts) > 1 else "")[:100]
            if staff:
                staff.full_name = new_name

        if "dob" in safe_updates:
            new_dob = safe_updates["dob"]
            _log_change(logs, target_user.id, actor_user.id, "dob", before["dob_obj"], new_dob)
            target_user.dob = new_dob
            if student:
                student.dob = new_dob
            if staff:
                staff.dob = new_dob

        if "gender" in safe_updates:
            new_g = safe_updates["gender"]
            _log_change(logs, target_user.id, actor_user.id, "gender", before["gender"], new_g)
            target_user.gender = new_g
            if student and new_g:
                student.gender = new_g

        if "blood_group" in safe_updates:
            new_bg = safe_updates["blood_group"]
            _log_change(logs, target_user.id, actor_user.id, "blood_group", before["blood_group"], new_bg)
            target_user.blood_group = new_bg
            if student:
                student.blood_group = new_bg

        if "phone" in safe_updates:
            new_ph = safe_updates["phone"]
            _log_change(logs, target_user.id, actor_user.id, "phone", before["phone"], new_ph)
            target_user.phone = new_ph
            if parent and new_ph:
                parent.whatsapp_number = new_ph
                parent.primary_mobile = new_ph
            if staff:
                staff.phone = new_ph

        if "alternate_mobile" in safe_updates:
            new_alt = safe_updates["alternate_mobile"]
            _log_change(logs, target_user.id, actor_user.id, "alternate_mobile", before["alternate_mobile"], new_alt)
            target_user.alternate_mobile = new_alt
            if student:
                student.alternate_mobile = new_alt
            if parent:
                parent.secondary_mobile = new_alt

        if "address" in safe_updates:
            new_addr = safe_updates["address"]
            _log_change(logs, target_user.id, actor_user.id, "address", before["address"], new_addr)
            target_user.address = new_addr
            if student:
                student.address = new_addr
            if parent:
                parent.address = new_addr

        if "city" in safe_updates:
            new_city = safe_updates["city"]
            _log_change(logs, target_user.id, actor_user.id, "city", before["city"], new_city)
            target_user.city = new_city
            if student:
                student.city = new_city

        if "pincode" in safe_updates:
            new_pin = safe_updates["pincode"]
            _log_change(logs, target_user.id, actor_user.id, "pincode", before["pincode"], new_pin)
            target_user.pincode = new_pin
            if student:
                student.pincode = new_pin

        if "father_name" in safe_updates:
            new_fn = safe_updates["father_name"]
            _log_change(logs, target_user.id, actor_user.id, "father_name", before["father_name"], new_fn)
            if student:
                student.father_name = new_fn
            if parent:
                parent.father_name = new_fn

        if "mother_name" in safe_updates:
            new_mn = safe_updates["mother_name"]
            _log_change(logs, target_user.id, actor_user.id, "mother_name", before["mother_name"], new_mn)
            if student:
                student.mother_name = new_mn
            if parent:
                parent.mother_name = new_mn

        if "guardian_name" in safe_updates:
            new_gn = safe_updates["guardian_name"]
            _log_change(logs, target_user.id, actor_user.id, "guardian_name", before["guardian_name"], new_gn)
            target_user.guardian_name = new_gn
            if student:
                student.guardian_name = new_gn
            if parent:
                parent.guardian_name = new_gn

        if "previous_school" in safe_updates and student:
            new_ps = safe_updates["previous_school"]
            _log_change(logs, target_user.id, actor_user.id, "previous_school", before["previous_school"], new_ps)
            student.previous_school = new_ps

        if "emergency_contact_name" in safe_updates:
            new_en = safe_updates["emergency_contact_name"]
            _log_change(logs, target_user.id, actor_user.id, "emergency_contact_name", before["emergency_contact_name"], new_en)
            target_user.emergency_contact_name = new_en
            if student:
                student.emergency_contact_name = new_en

        if "emergency_contact_number" in safe_updates:
            new_ep = safe_updates["emergency_contact_number"]
            _log_change(logs, target_user.id, actor_user.id, "emergency_contact_number", before["emergency_contact_number"], new_ep)
            target_user.emergency_contact_number = new_ep
            if student:
                student.emergency_contact_number = new_ep

        # Admin-only locked fields
        if allow_locked:
            if "username" in safe_updates and safe_updates["username"]:
                new_un = safe_updates["username"].strip().lower()
                if new_un != (target_user.username or "").lower():
                    exists = User.query.filter(
                        func.lower(User.username) == new_un, User.id != target_user.id
                    ).first()
                    if exists:
                        db.session.rollback()
                        return False, f"Username '{new_un}' is already taken.", 0
                    _log_change(logs, target_user.id, actor_user.id, "username", target_user.username, new_un)
                    target_user.username = new_un

            if "email" in safe_updates and safe_updates["email"]:
                new_em = safe_updates["email"].strip().lower()
                if new_em != (target_user.email or "").lower():
                    if "@" not in new_em:
                        db.session.rollback()
                        return False, "Invalid email address.", 0
                    exists = User.query.filter(
                        func.lower(User.email) == new_em, User.id != target_user.id
                    ).first()
                    if exists:
                        db.session.rollback()
                        return False, f"Email '{new_em}' is already in use.", 0
                    _log_change(logs, target_user.id, actor_user.id, "email", target_user.email, new_em)
                    target_user.email = new_em
                    target_user.pending_email = ""
                    if parent:
                        parent.email = new_em
                    if staff:
                        staff.email = new_em

            if "role_id" in safe_updates and safe_updates["role_id"]:
                new_role = db.session.get(Role, int(safe_updates["role_id"]))
                if new_role and new_role.id != target_user.role_id:
                    if new_role.slug == "super_admin" and actor_user.role_slug != "super_admin":
                        db.session.rollback()
                        return False, "Only a Super Admin can assign Super Admin role.", 0
                    old_rname = target_user.role.name if target_user.role else ""
                    _log_change(logs, target_user.id, actor_user.id, "role", old_rname, new_role.name)
                    target_user.role = new_role
                    target_user.role_id = new_role.id

            if "is_active" in safe_updates and target_user.id != actor_user.id:
                new_act = bool(safe_updates["is_active"])
                if new_act != target_user.is_active:
                    _log_change(logs, target_user.id, actor_user.id, "is_active", target_user.is_active, new_act)
                    target_user.is_active = new_act

            if student:
                old_cs = student.class_section
                cls_changed = False
                if "class_id" in safe_updates and safe_updates["class_id"]:
                    cid = int(safe_updates["class_id"])
                    cls_obj = SchoolClass.query.filter_by(id=cid, school_id=student.school_id).first()
                    if cls_obj and cls_obj.id != student.class_id:
                        student.class_id = cls_obj.id
                        student.school_class = cls_obj
                        cls_changed = True
                if "section_id" in safe_updates and safe_updates["section_id"]:
                    sec_id = int(safe_updates["section_id"])
                    sec_obj = Section.query.filter_by(
                        id=sec_id, school_id=student.school_id, class_id=student.class_id
                    ).first()
                    if sec_obj and sec_obj.id != student.section_id:
                        student.section_id = sec_obj.id
                        student.section = sec_obj
                        cls_changed = True
                elif cls_changed:
                    first_sec = Section.query.filter_by(
                        school_id=student.school_id, class_id=student.class_id
                    ).order_by(Section.name.asc()).first()
                    if first_sec:
                        student.section_id = first_sec.id
                        student.section = first_sec
                if cls_changed:
                    _log_change(logs, target_user.id, actor_user.id, "class_section", old_cs, student.class_section)

                if "roll_number" in safe_updates and safe_updates["roll_number"]:
                    new_roll = safe_updates["roll_number"].strip()
                    if new_roll != student.roll_number:
                        _log_change(logs, target_user.id, actor_user.id, "roll_number", student.roll_number, new_roll)
                        student.roll_number = new_roll

                if "admission_no" in safe_updates and safe_updates["admission_no"]:
                    new_adm = safe_updates["admission_no"].strip()
                    if new_adm != student.admission_no:
                        dup = Student.query.filter(
                            Student.admission_no == new_adm, Student.id != student.id
                        ).first()
                        if dup:
                            db.session.rollback()
                            return False, f"Admission number '{new_adm}' already exists.", 0
                        _log_change(logs, target_user.id, actor_user.id, "admission_no", student.admission_no, new_adm)
                        student.admission_no = new_adm

                if "gr_number" in safe_updates:
                    new_gr = (safe_updates["gr_number"] or "").strip()
                    if new_gr != (student.gr_number or ""):
                        _log_change(logs, target_user.id, actor_user.id, "gr_number", student.gr_number or "", new_gr)
                        student.gr_number = new_gr

                if "student_status" in safe_updates and safe_updates["student_status"]:
                    new_st = safe_updates["student_status"].strip()
                    if new_st in ("Active", "Transferred", "Alumni", "Inactive") and new_st != student.status:
                        _log_change(logs, target_user.id, actor_user.id, "student_status", student.status, new_st)
                        student.status = new_st

        if logs:
            target_user.profile_updated_at = datetime.utcnow()
            target_user.profile_updated_by_id = actor_user.id
            for entry in logs:
                db.session.add(entry)
            log_audit(
                "PROFILE_UPDATED",
                "User",
                target_user.id,
                f"Updated {len(logs)} profile field(s): {', '.join(e.field_name for e in logs[:6])}",
                school_id=target_user.school_id,
                commit=False,
            )
            db.session.commit()
        else:
            db.session.commit()
        return True, "", len(logs)
    except Exception:
        db.session.rollback()
        return False, "Could not save profile changes due to a database error. Please try again.", 0


def _delete_photo_file(filename: str):
    fn = os.path.basename((filename or "").strip())
    if not fn:
        return
    try:
        full_path = os.path.join(_profile_upload_dir(), fn)
        if os.path.isfile(full_path):
            os.remove(full_path)
    except OSError:
        pass


def _detect_magic_image_format(raw_bytes: bytes) -> str | None:
    if len(raw_bytes) < 12:
        return None
    if raw_bytes[:3] == b"\xff\xd8\xff":
        return "JPEG"
    if raw_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        return "PNG"
    if raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "WEBP"
    return None


def save_profile_photo(target_user: User, actor_user: User, file_storage) -> tuple[bool, str]:
    if not file_storage or not file_storage.filename:
        return False, "Please select an image file (JPG, PNG, or WebP) to upload."

    ext_lower = os.path.splitext(file_storage.filename)[1].lower()
    if ext_lower not in (".jpg", ".jpeg", ".png", ".webp"):
        return False, "Only JPG, PNG, and WebP images are allowed."

    raw = file_storage.read(MAX_PHOTO_BYTES + 1)
    if not raw:
        return False, "Uploaded file is empty."
    if len(raw) > MAX_PHOTO_BYTES:
        return False, "Profile photo must be 2 MB or smaller."

    magic_fmt = _detect_magic_image_format(raw)
    if not magic_fmt:
        return False, "Invalid image file. Only real JPG, PNG, or WebP images are accepted."

    try:
        img = Image.open(io.BytesIO(raw))
        img.verify()
        # Re-open and re-encode cleanly to strip any embedded scripts/EXIF
        img = Image.open(io.BytesIO(raw))
        if img.format not in ALLOWED_IMAGE_FORMATS or img.format != magic_fmt:
            return False, "Image format mismatch. Please upload a valid JPG, PNG, or WebP image."
        if img.width > 4096 or img.height > 4096:
            return False, "Image dimensions are too large (max 4096x4096)."
        img.thumbnail((600, 600))
        out_ext = ALLOWED_IMAGE_FORMATS[img.format]
        random_name = f"pf_{secrets.token_hex(16)}{out_ext}"
        dest = os.path.join(_profile_upload_dir(), random_name)
        save_kwargs = {}
        if img.format == "JPEG":
            if img.mode in ("RGBA", "P"):
                img = img.convert("RGB")
            save_kwargs = {"quality": 88, "optimize": True}
        elif img.format == "WEBP":
            save_kwargs = {"quality": 86}
        img.save(dest, format=img.format, **save_kwargs)
    except Exception:
        return False, "File could not be verified as a valid image. Please upload a real JPG, PNG, or WebP photo."

    old_photo = target_user.profile_photo or ""
    student = Student.query.filter_by(user_id=target_user.id).first()
    try:
        target_user.profile_photo = random_name
        target_user.profile_updated_at = datetime.utcnow()
        target_user.profile_updated_by_id = actor_user.id
        if student:
            student.photo_path = f"/static/uploads/profiles/{random_name}"
        db.session.add(
            ProfileAuditLog(
                user_id=target_user.id,
                changed_by_user_id=actor_user.id,
                field_name="Profile Photo",
                old_value="Photo set" if old_photo else "(none)",
                new_value="Updated photo",
            )
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        _delete_photo_file(random_name)
        return False, "Could not save profile photo. Please try again."

    if old_photo and old_photo != random_name:
        _delete_photo_file(old_photo)
    return True, "Profile photo updated successfully."


def remove_profile_photo(target_user: User, actor_user: User) -> tuple[bool, str]:
    old_photo = target_user.profile_photo or ""
    if not old_photo:
        return True, "No profile photo to remove."
    student = Student.query.filter_by(user_id=target_user.id).first()
    try:
        target_user.profile_photo = ""
        target_user.profile_updated_at = datetime.utcnow()
        target_user.profile_updated_by_id = actor_user.id
        if student:
            student.photo_path = ""
        db.session.add(
            ProfileAuditLog(
                user_id=target_user.id,
                changed_by_user_id=actor_user.id,
                field_name="Profile Photo",
                old_value="Photo set",
                new_value="(removed)",
            )
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        return False, "Could not remove profile photo. Please try again."
    _delete_photo_file(old_photo)
    return True, "Profile photo removed."


def request_profile_email_change(user: User, new_email: str) -> tuple[bool, str]:
    clean = (new_email or "").strip().lower()
    if not clean or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", clean):
        return False, "Please enter a valid new email address."
    if clean == (user.email or "").lower():
        return False, "The new email address is the same as your current email."
    if User.query.filter(func.lower(User.email) == clean, User.id != user.id).first():
        return False, "This email address is already registered to another account."

    # Expire any prior unused email_change OTPs for this email so resending never conflicts
    OtpCode.query.filter_by(phone=f"email:{clean}", purpose="email_change", used=False).update({"used": True})
    db.session.commit()

    sid = user.school_id or 1
    otp, err = request_email_otp(sid, clean, purpose="email_change", recipient_name=user.full_name)
    if err:
        return False, err

    try:
        user.pending_email = clean
        db.session.commit()
    except Exception:
        db.session.rollback()
        return False, "Could not initiate email change. Please try again."
    return True, f"A 6-digit verification OTP has been sent to {clean}. Your current email stays active until verified."


def verify_profile_email_change(user: User, otp_code: str) -> tuple[bool, str]:
    pending = (user.pending_email or "").strip().lower()
    if not pending:
        return False, "No pending email change found. Please request a new OTP."
    if User.query.filter(func.lower(User.email) == pending, User.id != user.id).first():
        user.pending_email = ""
        db.session.commit()
        return False, "This email address is no longer available."

    ok, msg = verify_email_otp(pending, "email_change", otp_code)
    if not ok:
        return False, msg

    old_email = user.email
    student, parent, staff = _get_linked_records(user)
    try:
        user.email = pending
        user.pending_email = ""
        user.email_verified = True
        user.profile_updated_at = datetime.utcnow()
        user.profile_updated_by_id = user.id
        if parent:
            parent.email = pending
        if staff:
            staff.email = pending
        db.session.add(
            ProfileAuditLog(
                user_id=user.id,
                changed_by_user_id=user.id,
                field_name="Email Address",
                old_value=old_email,
                new_value=pending,
            )
        )
        db.session.commit()
        log_audit("PROFILE_EMAIL_CHANGED", "User", user.id, f"{old_email} -> {pending}", school_id=user.school_id)
    except Exception:
        db.session.rollback()
        return False, "Could not update email address. Please try again."
    return True, f"Email address updated to {pending} successfully."


def _check_pwd_rate_limit(user_id: int) -> bool:
    cutoff = datetime.utcnow() - timedelta(minutes=PWD_WINDOW_MINUTES)
    recent = [t for t in _PWD_FAILURES.get(user_id, []) if t >= cutoff]
    _PWD_FAILURES[user_id] = recent
    return len(recent) >= PWD_MAX_FAILS


def _record_pwd_failure(user_id: int):
    _PWD_FAILURES.setdefault(user_id, []).append(datetime.utcnow())


def _clear_pwd_failures(user_id: int):
    _PWD_FAILURES.pop(user_id, None)


def change_user_password(
    user: User, current_password: str, new_password: str, confirm_password: str
) -> tuple[bool, dict, str]:
    """
    Validate and change password, bump session_version to invalidate other sessions,
    and send a MailSetu notification email. Never logs passwords.
    Returns (ok, field_errors, message).
    """
    if _check_pwd_rate_limit(user.id):
        return False, {"current_password": "Too many incorrect password attempts. Please wait 15 minutes."}, ""

    errors = {}
    if not current_password or not user.check_password(current_password):
        _record_pwd_failure(user.id)
        errors["current_password"] = "Current password is incorrect."
        return False, errors, ""

    if len(new_password or "") < 8 or not re.search(r"[A-Za-z]", new_password or "") or not re.search(r"\d", new_password or ""):
        errors["new_password"] = "New password must be at least 8 characters and include both letters and numbers."

    if new_password != confirm_password:
        errors["confirm_password"] = "Confirm password does not match the new password."

    if new_password == current_password:
        errors["new_password"] = "New password must be different from your current password."

    pwd_l = (new_password or "").lower()
    u_l = (getattr(user, "username", "") or "").strip().lower()
    e_val = (getattr(user, "email", "") or "").strip().lower()
    e_local = e_val.split("@", 1)[0] if "@" in e_val else ""
    if "new_password" not in errors and ((len(u_l) >= 3 and u_l in pwd_l) or (len(e_local) >= 3 and e_local in pwd_l)):
        errors["new_password"] = "Password cannot be the same as or contain your username or email."

    if errors:
        return False, errors, ""

    try:
        user.set_password(new_password)
        user.session_version = int(getattr(user, "session_version", 1) or 1) + 1
        user.profile_updated_at = datetime.utcnow()
        user.profile_updated_by_id = user.id
        db.session.add(
            ProfileAuditLog(
                user_id=user.id,
                changed_by_user_id=user.id,
                field_name="Password",
                old_value="(hidden)",
                new_value="Changed (other sessions signed out)",
            )
        )
        db.session.commit()
        _clear_pwd_failures(user.id)
        log_audit("PASSWORD_CHANGED", "User", user.id, "User changed account password", school_id=user.school_id)
    except Exception:
        db.session.rollback()
        return False, {}, "Could not update password. Please try again."

    # Notify via MailSetu email
    if user.email and "@" in user.email:
        try:
            send_email(
                school_id=user.school_id or 1,
                to_email=user.email,
                subject="VidyaSetu Security Alert — Password Changed",
                body=(
                    f"Hello {user.full_name},\n\n"
                    "Your VidyaSetu account password was just changed, and all other active sessions have been signed out. "
                    "If you did not make this change, please contact the school office immediately."
                ),
                template_code="password_changed",
                recipient_name=user.full_name,
            )
        except Exception:
            pass

    return True, {}, "Password updated successfully. All other active sessions have been signed out."


def request_profile_phone_change(user: User, new_phone: str, force_new: bool = False) -> tuple[bool, str]:
    digits = _normalize_mobile_10(new_phone)
    if not _is_valid_indian_mobile(digits):
        return False, "Please enter a valid 10-digit Indian mobile number (starting with 6-9)."
    current_digits = _normalize_mobile_10(user.phone or "")
    if digits == current_digits and bool(getattr(user, "phone_verified", False)):
        return False, "This mobile number is already verified on your account."

    # Check uniqueness across other users
    other = User.query.filter(User.id != user.id, User.phone.isnot(None), User.phone != "").all()
    for candidate in other:
        if _normalize_mobile_10(candidate.phone or "") == digits:
            return False, "This mobile number is already registered to another account."

    sid = user.school_id or 1
    otp, err = request_whatsapp_phone_otp(
        sid,
        digits,
        purpose="phone_change",
        recipient_name=user.full_name,
        force_new=force_new,
    )
    if err:
        return False, err

    try:
        user.pending_phone = digits
        db.session.commit()
    except Exception:
        db.session.rollback()
        return False, "Could not initiate WhatsApp number verification. Please try again."
    return True, f"A 6-digit OTP has been sent to +91 {digits} on WhatsApp. Your number updates only after verification."


def verify_profile_phone_change(user: User, otp_code: str) -> tuple[bool, str]:
    pending = _normalize_mobile_10(getattr(user, "pending_phone", "") or "")
    if not pending:
        return False, "No pending WhatsApp number verification found. Please request a new OTP."

    other = User.query.filter(User.id != user.id, User.phone.isnot(None), User.phone != "").all()
    for candidate in other:
        if _normalize_mobile_10(candidate.phone or "") == pending:
            user.pending_phone = ""
            db.session.commit()
            return False, "This mobile number is no longer available."

    ok, msg = verify_whatsapp_phone_otp(pending, "phone_change", otp_code)
    if not ok:
        return False, msg

    old_phone = (user.phone or "").strip() or "(empty)"
    student, parent, staff = _get_linked_records(user)
    try:
        user.phone = pending
        user.pending_phone = ""
        user.phone_verified = True
        user.profile_updated_at = datetime.utcnow()
        user.profile_updated_by_id = user.id
        if parent:
            parent.whatsapp_number = pending
            parent.primary_mobile = pending
        if staff:
            staff.phone = pending
        db.session.add(
            ProfileAuditLog(
                user_id=user.id,
                changed_by_user_id=user.id,
                field_name="Mobile / WhatsApp Number (OTP Verified)",
                old_value=old_phone,
                new_value=pending,
            )
        )
        db.session.commit()
        log_audit("PROFILE_PHONE_CHANGED", "User", user.id, f"{old_phone} -> {pending} (WhatsApp OTP)", school_id=user.school_id)
    except Exception:
        db.session.rollback()
        return False, "Could not update mobile number. Please try again."
    return True, f"WhatsApp number +91 {pending} verified and updated successfully."
