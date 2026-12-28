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

    student = db.relationship("Student")
    subject_id = db.Column(db.Integer, db.ForeignKey("subjects.id"), nullable=True, index=True)
    subject = db.relationship("Subject")
    __table_args__ = (
        db.UniqueConstraint("student_id", "attendance_date", name="uq_student_att_date"),
    )


class AttendanceStaff(TimestampMixin, db.Model):
    __tablename__ = "attendance_staff"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    staff_id = db.Column(db.Integer, db.ForeignKey("staff.id"), nullable=False, index=True)
    attendance_date = db.Column(db.Date, nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False)  # Present, Absent, Late, Half-day, Leave
    check_in_time = db.Column(db.String(20), default="")
    check_out_time = db.Column(db.String(20), default="")
    source = db.Column(db.String(30), default="Manual")  # Manual, Biometric, RFID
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
