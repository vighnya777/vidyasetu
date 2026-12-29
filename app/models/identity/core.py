from datetime import datetime, date
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from app.core.runtime.extensions import db


class TimestampMixin:
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(
        db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )


class School(TimestampMixin, db.Model):
    __tablename__ = "schools"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    slug = db.Column(db.String(100), unique=True, nullable=False, index=True)
    tagline = db.Column(db.String(255), default="Smart School. Brighter Future.")
    logo_path = db.Column(db.String(255), default="")
    address = db.Column(db.Text, default="")
    phone = db.Column(db.String(30), default="")
    email = db.Column(db.String(120), default="")
    website = db.Column(db.String(200), default="")
    theme_color = db.Column(db.String(20), default="#059669")  # Emerald Green
    sidebar_color = db.Column(db.String(20), default="#0D3B26")  # Deep Forest Green
    academic_year_label = db.Column(db.String(30), default="2026-27")
    working_days = db.Column(db.String(100), default="Mon-Sat")
    timings = db.Column(db.String(100), default="08:00 AM - 02:00 PM")
    plan_name = db.Column(db.String(50), default="Enterprise")
    plan_expiry = db.Column(db.Date, default=lambda: date(2027, 3, 31))
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    # SaaS Feature toggles
    enable_hostel = db.Column(db.Boolean, default=True)
    enable_transport = db.Column(db.Boolean, default=True)
    enable_library = db.Column(db.Boolean, default=True)
    enable_payroll = db.Column(db.Boolean, default=True)


class Role(TimestampMixin, db.Model):
    __tablename__ = "roles"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=True, index=True)
    name = db.Column(db.String(60), nullable=False, index=True)
    slug = db.Column(db.String(60), nullable=False, index=True)
    description = db.Column(db.String(255), default="")


class Permission(TimestampMixin, db.Model):
    __tablename__ = "permissions"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(80), unique=True, nullable=False, index=True)
    module = db.Column(db.String(60), nullable=False)
    description = db.Column(db.String(255), default="")


class RolePermission(TimestampMixin, db.Model):
    __tablename__ = "role_permissions"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    role_id = db.Column(db.Integer, db.ForeignKey("roles.id"), nullable=False, index=True)
    permission_id = db.Column(db.Integer, db.ForeignKey("permissions.id"), nullable=False, index=True)
    allowed = db.Column(db.Boolean, default=True, nullable=False)


class User(UserMixin, TimestampMixin, db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=True, index=True)
    role_id = db.Column(db.Integer, db.ForeignKey("roles.id"), nullable=False, index=True)
    full_name = db.Column(db.String(150), nullable=False)
    username = db.Column(db.String(80), unique=True, nullable=True, index=True)
    email = db.Column(db.String(150), unique=True, nullable=False, index=True)
    phone = db.Column(db.String(20), index=True, default="")
    password_hash = db.Column(db.String(255), nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    email_verified = db.Column(db.Boolean, default=True, nullable=False)
    last_login_at = db.Column(db.DateTime, nullable=True)
    profile_photo = db.Column(db.String(255), default="")
    dob = db.Column(db.Date, nullable=True)
    gender = db.Column(db.String(20), default="")
    alternate_mobile = db.Column(db.String(20), default="")
    address = db.Column(db.Text, default="")
    city = db.Column(db.String(100), default="")
    pincode = db.Column(db.String(12), default="")
    blood_group = db.Column(db.String(10), default="")
    emergency_contact_name = db.Column(db.String(150), default="")
    emergency_contact_number = db.Column(db.String(20), default="")
    guardian_name = db.Column(db.String(150), default="")
    pending_email = db.Column(db.String(150), default="")
    pending_phone = db.Column(db.String(20), default="")
    phone_verified = db.Column(db.Boolean, default=False, nullable=False)
    profile_updated_at = db.Column(db.DateTime, nullable=True)
    profile_updated_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    session_version = db.Column(db.Integer, default=1, nullable=False)
    is_banned = db.Column(db.Boolean, default=False, nullable=False)
    banned_until = db.Column(db.DateTime, nullable=True)
    ban_reason = db.Column(db.String(255), default="")
    banned_at = db.Column(db.DateTime, nullable=True)
    banned_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    failed_login_count = db.Column(db.Integer, default=0, nullable=False)
    locked_until = db.Column(db.DateTime, nullable=True)

    role = db.relationship("Role", lazy="joined")
    school = db.relationship("School", lazy="joined")

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def verified_phone(self) -> str:
        """Return phone number only if verified via WhatsApp OTP; otherwise empty string."""
        if getattr(self, "phone_verified", False) and (self.phone or "").strip():
            return (self.phone or "").strip()
        return ""

    @property
    def role_slug(self):
        return self.role.slug if self.role else ""

    @property
    def initials(self) -> str:
        parts = [p for p in (self.full_name or "U").strip().split() if p]
        if len(parts) >= 2:
            return (parts[0][0] + parts[-1][0]).upper()
        return (parts[0][:2] if parts else "US").upper()

    @property
    def photo_url(self) -> str:
        fn = (self.profile_photo or "").strip()
        if not fn:
            return ""
        if fn.startswith(("http://", "https://")):
            return fn
        import os
        from flask import current_app
        try:
            fp = os.path.join(current_app.static_folder, "uploads", "profiles", fn)
            if not os.path.isfile(fp):
                return ""
            mtime = int(os.path.getmtime(fp))
            return f"/static/uploads/profiles/{fn}?t={mtime}"
        except Exception:
            return f"/static/uploads/profiles/{fn}"


    def is_currently_locked(self) -> bool:
        if not self.locked_until:
            return False
        return self.locked_until > datetime.utcnow()

    @property
    def lock_remaining_label(self) -> str:
        if not self.is_currently_locked():
            return ""
        secs = max(1, int((self.locked_until - datetime.utcnow()).total_seconds()))
        mins, rem = divmod(secs, 60)
        if mins > 0:
            return f"{mins}m {rem}s left"
        return f"{rem}s left"

    def is_currently_banned(self) -> bool:
        if not self.is_banned:
            return False
        if self.banned_until and self.banned_until <= datetime.utcnow():
            return False
        return True

    @property
    def ban_type(self) -> str:
        if not self.is_currently_banned():
            return "none"
        return "temp" if self.banned_until else "permanent"

    @property
    def ban_remaining_label(self) -> str:
        if not self.is_currently_banned():
            return ""
        if not self.banned_until:
            return "Permanent"
        secs = max(0, int((self.banned_until - datetime.utcnow()).total_seconds()))
        days, rem = divmod(secs, 86400)
        hours, rem = divmod(rem, 3600)
        mins = rem // 60
        if days > 0:
            return f"{days}d {hours}h left"
        if hours > 0:
            return f"{hours}h {mins}m left"
        return f"{max(1, mins)}m left"

    def has_permission(self, code):
        if self.role_slug in ("super_admin", "school_admin"):
            return True
        perm = Permission.query.filter_by(code=code).first()
        if not perm:
            return False
        rp = RolePermission.query.filter_by(
            school_id=self.school_id, role_id=self.role_id, permission_id=perm.id
        ).first()
        return bool(rp and rp.allowed)


class Setting(TimestampMixin, db.Model):
    __tablename__ = "settings"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    key = db.Column(db.String(100), nullable=False, index=True)
    value = db.Column(db.Text, default="")
    __table_args__ = (db.UniqueConstraint("school_id", "key", name="uq_school_setting_key"),)


class AuditLog(TimestampMixin, db.Model):
    __tablename__ = "audit_logs"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=True, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)
    user_name = db.Column(db.String(150), default="System")
    action = db.Column(db.String(60), nullable=False, index=True)
    entity = db.Column(db.String(80), nullable=False)
    entity_id = db.Column(db.String(60), default="")
    details = db.Column(db.Text, default="")
    ip_address = db.Column(db.String(60), default="")


class OtpCode(TimestampMixin, db.Model):
    __tablename__ = "otp_codes"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=True, index=True)
    phone = db.Column(db.String(255), nullable=False, index=True)
    purpose = db.Column(db.String(40), nullable=False, index=True)
    code = db.Column(db.String(10), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    used = db.Column(db.Boolean, default=False, nullable=False)
    attempts = db.Column(db.Integer, default=0, nullable=False)


class ProfileAuditLog(db.Model):
    __tablename__ = "profile_audit_log"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    changed_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)
    field_name = db.Column(db.String(80), nullable=False)
    old_value = db.Column(db.Text, default="")
    new_value = db.Column(db.Text, default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)

    user = db.relationship("User", foreign_keys=[user_id])
    changed_by = db.relationship("User", foreign_keys=[changed_by_user_id])


class AuthRateLimit(db.Model):
    __tablename__ = "auth_rate_limits"
    id = db.Column(db.Integer, primary_key=True)
    scope = db.Column(db.String(40), nullable=False, index=True)
    key = db.Column(db.String(255), nullable=False, index=True)
    ip_address = db.Column(db.String(64), default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)

    __table_args__ = (
        db.Index("ix_auth_rate_limits_scope_key_created", "scope", "key", "created_at"),
    )
