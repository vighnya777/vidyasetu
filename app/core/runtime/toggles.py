import time
from app.core.runtime.extensions import db
from app.models import School, Setting

TOGGLE_GROUPS = [
    (
        "Core & Campus Modules",
        [
            ("enable_admissions", "Online Admissions & Enquiries"),
            ("enable_finance", "Fees, Invoices & Payments"),
            ("enable_exams", "Exams, Marks & Report Cards"),
            ("enable_attendance", "Daily Class Attendance"),
            ("enable_library", "Library Catalogue & Circulation"),
            ("enable_transport", "Transport Fleet & Routes"),
            ("enable_hostel", "Hostel Rooms & Allocations"),
            ("enable_payroll", "Staff Payroll & Payslips"),
            ("enable_hr", "HR & Recruitment"),
            ("enable_frontdesk", "Front Desk & Gate Passes"),
            ("enable_health_discipline", "Health & Discipline"),
            ("enable_events_houses", "Events & House Points"),
            ("enable_inventory", "Inventory & Fixed Assets"),
        ],
    ),
    (
        "Smart Suite Modules",
        [
            ("enable_qr_attendance", "QR / RFID / Biometric Attendance"),
            ("enable_ptm", "PTM Online Slot Booking"),
            ("enable_quizzes", "Online MCQ Exams & Auto-Grading"),
            ("enable_test_sessions", "Test Sessions (Multi-Section MCQ Exams)"),
            ("enable_lms", "Study Materials & Homework Submissions"),
            ("enable_at_risk", "At-Risk Progress Analytics"),
            ("enable_certificates", "Online TC / Bonafide Requests"),
            ("enable_transport_alerts", "Bus Pickup & Drop Alerts"),
            ("enable_activity_fees", "Canteen, Uniform & Picnic Fees"),
        ],
    ),
    (
        "Automations & Public Portals",
        [
            ("auto_email_notifications", "Master Email Notifications (MailSetu)"),
            ("auto_whatsapp_notifications", "Master WhatsApp Notifications"),
            ("whatsapp_email_bell_fallback", "WhatsApp Offline Fallback (Auto Email + Bell)"),
            ("auto_push_notifications", "In-App Bell Notifications"),
            ("auto_absence_alerts", "Daily Absence WhatsApp Alerts"),
            ("auto_fee_reminders", "Scheduled Fee Due Reminders"),
            ("auto_birthday_wishes", "Auto Student Birthday Wishes"),
            ("auto_public_results", "Public Website Result Portal"),
            ("auto_public_fee_pay", "Public Website Online Fee Payment"),
        ],
    ),
    (
        "Attendance & Check-In Controls",
        [
            ("enable_qr_student_attendance", "Student Rotating QR Attendance"),
            ("qr_attendance_location_check", "QR Attendance Campus Location Check"),
            ("enable_teacher_self_checkin", "Teacher Self Check-In (Button & QR)"),
            ("teacher_checkin_location_check", "Teacher Check-In Location Verification"),
        ],
    ),
]

_TOGGLE_CACHE = {}
_TOGGLE_TTL = 30.0

SCHOOL_MODEL_FLAGS = {"enable_library", "enable_transport", "enable_hostel", "enable_payroll"}


def all_toggle_keys():
    return [key for _, items in TOGGLE_GROUPS for key, _ in items]


def get_feature_toggles(school_id):
    if not school_id:
        return {k: True for k in all_toggle_keys()}
    now = time.monotonic()
    cached = _TOGGLE_CACHE.get(school_id)
    if cached and (now - cached[0]) < _TOGGLE_TTL:
        return dict(cached[1])
    default_false = {'qr_attendance_location_check', 'teacher_checkin_location_check', 'enable_test_sessions'}
    toggles = {k: (k not in default_false) for k in all_toggle_keys()}
    school = db.session.get(School, school_id)
    if school:
        for flag in SCHOOL_MODEL_FLAGS:
            toggles[flag] = bool(getattr(school, flag, True))
    rows = Setting.query.filter_by(school_id=school_id).all()
    for row in rows:
        if row.key in toggles:
            toggles[row.key] = str(row.value).lower() in ("1", "true", "on", "yes")
    _TOGGLE_CACHE[school_id] = (now, toggles)
    return dict(toggles)


def save_feature_toggles(school_id, form_data):
    school = db.session.get(School, school_id)
    for key in all_toggle_keys():
        enabled = key in form_data
        if school and key in SCHOOL_MODEL_FLAGS:
            setattr(school, key, enabled)
        row = Setting.query.filter_by(school_id=school_id, key=key).first()
        if not row:
            db.session.add(Setting(school_id=school_id, key=key, value="1" if enabled else "0"))
        else:
            row.value = "1" if enabled else "0"
    db.session.commit()
    _TOGGLE_CACHE.pop(school_id, None)


_FINE_RATE_CACHE = {}
_FINE_RATE_TTL = 60.0


def get_library_fine_rate(school_id):
    if not school_id:
        return 5.0
    now = time.monotonic()
    cached = _FINE_RATE_CACHE.get(school_id)
    if cached and (now - cached[0]) < _FINE_RATE_TTL:
        return cached[1]
    row = Setting.query.filter_by(school_id=school_id, key="library_fine_per_day").first()
    try:
        val = max(0.0, float(row.value)) if row else 5.0
    except Exception:
        val = 5.0
    _FINE_RATE_CACHE[school_id] = (now, val)
    return val


def save_library_fine_rate(school_id, rate):
    try:
        val = max(0.0, round(float(rate), 2))
    except Exception:
        val = 5.0
    row = Setting.query.filter_by(school_id=school_id, key="library_fine_per_day").first()
    if not row:
        db.session.add(Setting(school_id=school_id, key="library_fine_per_day", value=str(val)))
    else:
        row.value = str(val)
    db.session.commit()
    _FINE_RATE_CACHE.pop(school_id, None)
    return val
