import json
import secrets
from datetime import datetime
from app.core.runtime.extensions import db
from app.models.identity.core import TimestampMixin

DEFAULT_GRADE_SCALE = [
    {"grade": "A1", "min_pct": 91.0, "label": "Outstanding"},
    {"grade": "A2", "min_pct": 81.0, "label": "Excellent"},
    {"grade": "B1", "min_pct": 71.0, "label": "Very Good"},
    {"grade": "B2", "min_pct": 61.0, "label": "Good"},
    {"grade": "C1", "min_pct": 51.0, "label": "Above Average"},
    {"grade": "C2", "min_pct": 41.0, "label": "Average"},
    {"grade": "D", "min_pct": 33.0, "label": "Pass"},
    {"grade": "E", "min_pct": 0.0, "label": "Needs Improvement"},
]

ROUNDING_RULES = {
    "half_up_2": "Standard Half-Up (2 decimal places, e.g. 84.57%)",
    "half_up_1": "Standard Half-Up (1 decimal place, e.g. 84.6%)",
    "nearest_int": "Nearest Whole Percent (Half-Up, e.g. 85%)",
}


class ResultSession(TimestampMixin, db.Model):
    __tablename__ = "result_sessions"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    name = db.Column(db.String(180), nullable=False)
    academic_year = db.Column(db.String(30), default="2026-27", nullable=False)
    exam_type = db.Column(db.String(40), default="Terminal", nullable=False)  # Unit Test, Terminal, Final, Board
    class_id = db.Column(db.Integer, db.ForeignKey("classes.id"), nullable=False, index=True)
    section_id = db.Column(db.Integer, db.ForeignKey("sections.id"), nullable=True, index=True)

    # Draft -> Under Review -> Published -> Locked
    status = db.Column(db.String(30), default="Draft", nullable=False, index=True)
    grade_scale_json = db.Column(db.Text, default="")
    rounding_rule = db.Column(db.String(20), default="half_up_2", nullable=False)

    scheduled_publish_at = db.Column(db.DateTime, nullable=True, index=True)
    published_at = db.Column(db.DateTime, nullable=True)
    published_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    unpublished_at = db.Column(db.DateTime, nullable=True)
    unpublish_reason = db.Column(db.String(300), default="")
    locked_at = db.Column(db.DateTime, nullable=True)
    locked_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)

    public_lookup_enabled = db.Column(db.Boolean, default=False, nullable=False)
    notify_in_app = db.Column(db.Boolean, default=True, nullable=False)
    notify_whatsapp = db.Column(db.Boolean, default=True, nullable=False)
    notify_email = db.Column(db.Boolean, default=True, nullable=False)
    notifications_sent_at = db.Column(db.DateTime, nullable=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)

    school = db.relationship("School")
    school_class = db.relationship("SchoolClass")
    section = db.relationship("Section")
    creator = db.relationship("User", foreign_keys=[created_by_id])
    publisher = db.relationship("User", foreign_keys=[published_by_id])
    subjects = db.relationship(
        "ResultSubject",
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="ResultSubject.display_order.asc(), ResultSubject.id.asc()",
    )
    records = db.relationship(
        "StudentResultRecord",
        back_populates="session",
        cascade="all, delete-orphan",
    )

    @property
    def is_visible_to_students(self) -> bool:
        return self.status in ("Published", "Locked")

    @property
    def is_marks_locked(self) -> bool:
        return self.status in ("Published", "Locked")

    @property
    def class_label(self) -> str:
        c = self.school_class.name if self.school_class else ""
        if self.section:
            return f"{c}-{self.section.name}"
        return f"{c} (All Sections)" if c else "All"

    @property
    def grade_scale(self) -> list:
        try:
            data = json.loads(self.grade_scale_json or "[]")
            if isinstance(data, list) and data:
                return sorted(data, key=lambda x: float(x.get("min_pct", 0)), reverse=True)
        except Exception:
            pass
        return DEFAULT_GRADE_SCALE

    @property
    def rounding_rule_label(self) -> str:
        return ROUNDING_RULES.get(self.rounding_rule or "half_up_2", ROUNDING_RULES["half_up_2"])


class ResultSubject(TimestampMixin, db.Model):
    __tablename__ = "result_subjects"
    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey("result_sessions.id"), nullable=False, index=True)
    subject_id = db.Column(db.Integer, db.ForeignKey("subjects.id"), nullable=True)
    subject_name = db.Column(db.String(120), nullable=False)
    subject_code = db.Column(db.String(30), default="")
    max_marks = db.Column(db.Float, default=100.0, nullable=False)
    passing_marks = db.Column(db.Float, default=35.0, nullable=False)
    display_order = db.Column(db.Integer, default=1, nullable=False)
    teacher_user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)

    session = db.relationship("ResultSession", back_populates="subjects")
    subject = db.relationship("Subject")
    teacher = db.relationship("User", foreign_keys=[teacher_user_id])


class StudentResultRecord(TimestampMixin, db.Model):
    __tablename__ = "student_result_records"
    __table_args__ = (
        db.UniqueConstraint("session_id", "student_id", name="uq_result_session_student"),
    )
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    session_id = db.Column(db.Integer, db.ForeignKey("result_sessions.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)

    total_obtained = db.Column(db.Float, default=0.0, nullable=False)
    total_max = db.Column(db.Float, default=0.0, nullable=False)
    percentage = db.Column(db.Float, default=0.0, nullable=False)
    grade = db.Column(db.String(12), default="E", nullable=False)
    division = db.Column(db.String(40), default="", nullable=False)
    result_status = db.Column(db.String(20), default="Incomplete", nullable=False)  # Pass, Fail, Incomplete
    class_rank = db.Column(db.Integer, nullable=True)
    failed_subjects_count = db.Column(db.Integer, default=0, nullable=False)
    has_grace_marks = db.Column(db.Boolean, default=False, nullable=False)

    attendance_present = db.Column(db.Integer, nullable=True)
    attendance_total = db.Column(db.Integer, nullable=True)
    overall_remarks = db.Column(db.Text, default="")

    version = db.Column(db.Integer, default=1, nullable=False)
    is_updated = db.Column(db.Boolean, default=False, nullable=False)
    last_corrected_at = db.Column(db.DateTime, nullable=True)
    seen_at = db.Column(db.DateTime, nullable=True)
    verify_token = db.Column(
        db.String(64),
        unique=True,
        nullable=False,
        index=True,
        default=lambda: secrets.token_urlsafe(18),
    )
    snapshot_history_json = db.Column(db.Text, default="[]")

    session = db.relationship("ResultSession", back_populates="records")
    student = db.relationship("Student")
    marks = db.relationship(
        "StudentSubjectMark",
        back_populates="record",
        cascade="all, delete-orphan",
    )

    @property
    def marks_by_subject_id(self) -> dict:
        return {m.result_subject_id: m for m in self.marks}

    @property
    def version_history(self) -> list:
        try:
            v = json.loads(self.snapshot_history_json or "[]")
            return v if isinstance(v, list) else []
        except Exception:
            return []


class StudentSubjectMark(TimestampMixin, db.Model):
    __tablename__ = "student_subject_marks"
    __table_args__ = (
        db.UniqueConstraint("record_id", "result_subject_id", name="uq_record_result_subject"),
    )
    id = db.Column(db.Integer, primary_key=True)
    record_id = db.Column(db.Integer, db.ForeignKey("student_result_records.id"), nullable=False, index=True)
    session_id = db.Column(db.Integer, db.ForeignKey("result_sessions.id"), nullable=False, index=True)
    result_subject_id = db.Column(db.Integer, db.ForeignKey("result_subjects.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)

    marks_obtained = db.Column(db.Float, nullable=True)
    grace_marks = db.Column(db.Float, default=0.0, nullable=False)
    grace_reason = db.Column(db.String(255), default="")
    is_absent = db.Column(db.Boolean, default=False, nullable=False)
    is_exempt = db.Column(db.Boolean, default=False, nullable=False)

    effective_marks = db.Column(db.Float, default=0.0, nullable=False)
    subject_grade = db.Column(db.String(12), default="", nullable=False)
    is_pass = db.Column(db.Boolean, default=False, nullable=False)
    teacher_remark = db.Column(db.String(255), default="")
    entered_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)

    record = db.relationship("StudentResultRecord", back_populates="marks")
    result_subject = db.relationship("ResultSubject")
    entered_by = db.relationship("User", foreign_keys=[entered_by_id])

    @property
    def display_score(self) -> str:
        if self.is_absent:
            return "AB"
        if self.is_exempt:
            return "EX"
        if self.marks_obtained is None:
            return "—"
        base = f"{self.marks_obtained:g}"
        if (self.grace_marks or 0) > 0:
            return f"{base} (+{self.grace_marks:g}G)"
        return base


class ResultAuditLog(TimestampMixin, db.Model):
    __tablename__ = "result_audit_logs"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    session_id = db.Column(db.Integer, db.ForeignKey("result_sessions.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=True, index=True)
    actor_user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    action = db.Column(db.String(40), nullable=False, index=True)
    reason = db.Column(db.String(300), default="", nullable=False)
    old_value_json = db.Column(db.Text, default="")
    new_value_json = db.Column(db.Text, default="")

    session = db.relationship("ResultSession")
    student = db.relationship("Student")
    actor = db.relationship("User", foreign_keys=[actor_user_id])
