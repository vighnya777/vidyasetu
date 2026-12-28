import json
from app.core.runtime.cache import cache_delete, cache_get, cache_set
from app.core.runtime.extensions import db
from app.models import Setting

RBAC_ROLES = [
    ("school_admin", "Campus Admin"),
    ("teacher", "Teacher"),
    ("accountant", "Accountant"),
    ("librarian", "Librarian"),
    ("receptionist", "Receptionist"),
]

RBAC_MODULES = [
    ("admissions", "Admissions & Enquiries"),
    ("students", "Students Directory"),
    ("academics", "Classes, Timetable & LMS"),
    ("attendance", "Attendance & QR / RFID"),
    ("exams", "Exams, MCQ & At-Risk"),
    ("ptm", "PTM Online Slots"),
    ("finance", "Fees, Payroll & Activity Fees"),
    ("communication", "Notices & WhatsApp"),
    ("certificates", "TC & Bonafide Requests"),
    ("library", "Library Catalogue"),
    ("transport", "Transport & Bus Alerts"),
    ("hostel_hr", "Hostel, HR, Health & Events"),
    ("frontdesk", "Front Desk & Gate"),
    ("inventory_reports", "Inventory & Reports Hub"),
    ("settings", "Settings & RBAC Control"),
]

ALL_MODULE_KEYS = [m[0] for m in RBAC_MODULES]

DEFAULT_ROLE_PERMISSIONS = {
    "school_admin": set(ALL_MODULE_KEYS),
    "vice_principal": {
        "admissions", "students", "academics", "attendance", "exams", "ptm",
        "communication", "certificates", "library", "transport", "hostel_hr",
    },
    "teacher": {"students", "academics", "attendance", "exams", "ptm", "communication"},
    "accountant": {"students", "finance", "inventory_reports"},
    "librarian": {"students", "library"},
    "receptionist": {"admissions", "students", "attendance", "communication", "certificates", "frontdesk"},
    "transport_manager": {"transport"},
}

ENDPOINT_TO_MODULE = {
    "admissions": "admissions",
    "students": "students",
    "academics": "academics",
    "attendance": "attendance",
    "exams": "exams",
    "official_results": "exams",
    "finance": "finance",
    "communication": "communication",
    "settings": "settings",
    "smart.qr_attendance": "attendance",
    "smart.ptm": "ptm",
    "smart.quizzes": "exams",
    "smart.lms": "academics",
    "smart.at_risk": "exams",
    "smart.certificates": "certificates",
    "smart.transport_alerts": "transport",
    "smart.activity_fees": "finance",
    "operations.library": "library",
    "operations.transport": "transport",
    "operations.hostel": "hostel_hr",
    "operations.hr": "hostel_hr",
    "operations.health_discipline": "hostel_hr",
    "operations.events_houses": "hostel_hr",
    "operations.frontdesk": "frontdesk",
    "operations.inventory": "inventory_reports",
    "operations.reports": "inventory_reports",
}


def module_for_endpoint(endpoint):
    if not endpoint:
        return None
    if endpoint in ENDPOINT_TO_MODULE:
        return ENDPOINT_TO_MODULE[endpoint]
    bp = endpoint.split(".")[0]
    if bp in ENDPOINT_TO_MODULE:
        return ENDPOINT_TO_MODULE[bp]
    for prefix, mod in ENDPOINT_TO_MODULE.items():
        if "." in prefix and endpoint.startswith(prefix):
            return mod
    return None


def _default_matrix():
    matrix = {}
    for role_slug, _ in RBAC_ROLES:
        allowed = DEFAULT_ROLE_PERMISSIONS.get(role_slug, set())
        matrix[role_slug] = {m: (m in allowed) for m in ALL_MODULE_KEYS}
    return matrix


def get_rbac_matrix(school_id):
    if not school_id:
        return _default_matrix()
    cached = cache_get(f'rbac_matrix:{school_id}')
    if cached is not None:
        return cached
    matrix = _default_matrix()
    row = Setting.query.filter_by(school_id=school_id, key="rbac_matrix").first()
    if not row or not row.value:
        cache_set(f"rbac_matrix:{school_id}", matrix, ttl_seconds=60.0)
        return matrix
    try:
        stored = json.loads(row.value)
        for role_slug, _ in RBAC_ROLES:
            if isinstance(stored.get(role_slug), dict):
                for m in ALL_MODULE_KEYS:
                    if m in stored[role_slug]:
                        matrix[role_slug][m] = bool(stored[role_slug][m])
    except Exception:
        pass
    matrix["school_admin"]["settings"] = True
    cache_set(f"rbac_matrix:{school_id}", matrix, ttl_seconds=60.0)
    return matrix


def save_rbac_matrix(school_id, form_data):
    matrix = {}
    for role_slug, _ in RBAC_ROLES:
        matrix[role_slug] = {}
        for m in ALL_MODULE_KEYS:
            field = f"rbac__{role_slug}__{m}"
            matrix[role_slug][m] = field in form_data
    matrix["school_admin"]["settings"] = True
    payload = json.dumps(matrix)
    row = Setting.query.filter_by(school_id=school_id, key="rbac_matrix").first()
    if not row:
        db.session.add(Setting(school_id=school_id, key="rbac_matrix", value=payload))
    else:
        row.value = payload
    db.session.commit()
    cache_delete(f'rbac_matrix:{school_id}')
    return matrix


def reset_rbac_matrix(school_id):
    row = Setting.query.filter_by(school_id=school_id, key="rbac_matrix").first()
    if row:
        db.session.delete(row)
        db.session.commit()
    cache_delete(f'rbac_matrix:{school_id}')
    return _default_matrix()


def user_can(user, module_key, school_id=None):
    if not user or not getattr(user, "is_authenticated", False):
        return False
    role_slug = getattr(user, "role_slug", "")
    if role_slug == "super_admin":
        return True
    sid = school_id or getattr(user, "school_id", None)
    matrix = get_rbac_matrix(sid)
    if role_slug in matrix:
        return bool(matrix[role_slug].get(module_key, False))
    return module_key in DEFAULT_ROLE_PERMISSIONS.get(role_slug, set())
