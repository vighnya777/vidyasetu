from app.core.runtime.extensions import db
from app.models.identity.core import TimestampMixin


class AttendanceStudent(TimestampMixin, db.Model):
    __tablename__ = "attendance_students"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    class_id = db.Column(db.Integer, db.ForeignKey("classes.id"), nullable=False, index=True)
    section_id = db.Column(db.Integer, db.ForeignKey("sections.id"), nullable=False, index=True)
    attendance_date = db.Column(db.Date, nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False)  # Present, Absent, Late, Half-day, Leave
    marked_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    alert_sent_at = db.Column(db.DateTime, nullable=True)  # Duplicate-safe absence alert marker
    remarks = db.Column(db.String(255), default="")
    period_no = db.Column(db.Integer, default=0)
    edit_reason = db.Column(db.String(255), default="")
    source = db.Column(db.String(30), default="Manual")  # Manual, QR, CSV, Copy

    student = db.relationship("Student")
    subject_id = db.Column(db.Integer, db.ForeignKey("subjects.id"), nullable=True, index=True)
    subject = db.relationship("Subject")
    __table_args__ = (
        db.UniqueConstraint("student_id", "attendance_date", name="uq_student_att_date"),
    )


class PeriodAttendance(TimestampMixin, db.Model):
    """Period/lecture-level student attendance for subject-wise & period-wise tracking."""
    __tablename__ = "period_attendance"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    class_id = db.Column(db.Integer, db.ForeignKey("classes.id"), nullable=False, index=True)
    section_id = db.Column(db.Integer, db.ForeignKey("sections.id"), nullable=False, index=True)
    subject_id = db.Column(db.Integer, db.ForeignKey("subjects.id"), nullable=True, index=True)
    attendance_date = db.Column(db.Date, nullable=False, index=True)
    period_no = db.Column(db.Integer, nullable=False, default=1)  # 1..8
    status = db.Column(db.String(20), nullable=False)  # Present, Absent, Late, Leave
    marked_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    source = db.Column(db.String(30), default="Manual")  # Manual, QR, CSV, Copy
    remarks = db.Column(db.String(255), default="")
    edit_reason = db.Column(db.String(255), default="")

    student = db.relationship("Student")
    subject = db.relationship("Subject")
    __table_args__ = (
        db.UniqueConstraint("student_id", "attendance_date", "period_no", name="uq_period_att_stu_date_p"),
    )


class AttendanceHoliday(TimestampMixin, db.Model):
    """Holiday / No-Class days excluded from attendance denominators."""
    __tablename__ = "attendance_holidays"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    section_id = db.Column(db.Integer, db.ForeignKey("sections.id"), nullable=True, index=True)  # NULL = whole campus
    holiday_date = db.Column(db.Date, nullable=False, index=True)
    title = db.Column(db.String(160), nullable=False, default="College Holiday")
    holiday_type = db.Column(db.String(40), default="Holiday")  # Holiday, No Class, Exam Leave
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)


class AttendanceAuditLog(TimestampMixin, db.Model):
    """Audit trail for every student or teacher attendance change (stored UTC, rendered IST)."""
    __tablename__ = "attendance_audit_logs"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    target_type = db.Column(db.String(20), nullable=False, index=True)  # student, staff
    target_id = db.Column(db.Integer, nullable=False, index=True)
    target_name = db.Column(db.String(160), default="")
    attendance_date = db.Column(db.Date, nullable=False, index=True)
    period_no = db.Column(db.Integer, default=0)
    old_status = db.Column(db.String(30), default="")
    new_status = db.Column(db.String(30), nullable=False)
    reason = db.Column(db.String(255), default="")
    changed_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    changed_by_name = db.Column(db.String(160), default="")


class AttendanceQRSession(TimestampMixin, db.Model):
    """Rotating, time-limited QR attendance session with anti-proxy protection."""
    __tablename__ = "attendance_qr_sessions"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    session_type = db.Column(db.String(20), default="student")  # student, staff
    section_id = db.Column(db.Integer, db.ForeignKey("sections.id"), nullable=True, index=True)
    subject_id = db.Column(db.Integer, db.ForeignKey("subjects.id"), nullable=True)
    period_no = db.Column(db.Integer, default=0)
    session_date = db.Column(db.Date, nullable=False, index=True)
    token = db.Column(db.String(64), unique=True, nullable=False, index=True)
    expires_at = db.Column(db.DateTime, nullable=False)
    require_location = db.Column(db.Boolean, default=False)
    campus_lat = db.Column(db.Float, nullable=True)
    campus_lng = db.Column(db.Float, nullable=True)
    radius_m = db.Column(db.Integer, default=250)
    is_active = db.Column(db.Boolean, default=True)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)

    section = db.relationship("Section")
    subject = db.relationship("Subject")


class AttendanceStaff(TimestampMixin, db.Model):
    __tablename__ = "attendance_staff"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    staff_id = db.Column(db.Integer, db.ForeignKey("staff.id"), nullable=False, index=True)
    attendance_date = db.Column(db.Date, nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False)  # Present, Absent, Late, Half-day, Leave
    check_in_time = db.Column(db.String(20), default="")
    check_out_time = db.Column(db.String(20), default="")
    source = db.Column(db.String(30), default="Manual")  # Manual, Self-CheckIn, QR, Biometric, RFID
    remarks = db.Column(db.String(255), default="")
    edit_reason = db.Column(db.String(255), default="")
    location_note = db.Column(db.String(120), default="")
    marked_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    staff = db.relationship("Staff")
    __table_args__ = (
        db.UniqueConstraint("staff_id", "attendance_date", name="uq_staff_att_date"),
    )


class LeaveRequest(TimestampMixin, db.Model):
    __tablename__ = "leaves"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    applicant_type = db.Column(db.String(20), nullable=False)  # student, staff
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=True, index=True)
    staff_id = db.Column(db.Integer, db.ForeignKey("staff.id"), nullable=True, index=True)
    applied_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    from_date = db.Column(db.Date, nullable=False)
    to_date = db.Column(db.Date, nullable=False)
    reason = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(20), default="Pending", index=True)  # Pending, Approved, Rejected
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)

    student = db.relationship("Student")
    staff = db.relationship("Staff")
