import json
from datetime import date, datetime
from app.core.runtime.extensions import db
from app.models.identity.core import TimestampMixin


class AttendanceScanLog(TimestampMixin, db.Model):
    __tablename__ = "attendance_scan_logs"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    scan_date = db.Column(db.Date, default=date.today, nullable=False, index=True)
    scan_time = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    scan_type = db.Column(db.String(10), default="IN", nullable=False)
    method = db.Column(db.String(20), default="QR", nullable=False)
    device_label = db.Column(db.String(80), default="Main Gate Scanner")
    parent_notified = db.Column(db.Boolean, default=False)
    student = db.relationship("Student")


class OnlineQuiz(TimestampMixin, db.Model):
    __tablename__ = "online_quizzes"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    class_id = db.Column(db.Integer, db.ForeignKey("classes.id"), nullable=False)
    subject_id = db.Column(db.Integer, db.ForeignKey("subjects.id"), nullable=False)
    exam_id = db.Column(db.Integer, db.ForeignKey("exams.id"), nullable=True)
    title = db.Column(db.String(180), nullable=False)
    description = db.Column(db.Text, default="")
    duration_minutes = db.Column(db.Integer, default=20)
    scheduled_start = db.Column(db.DateTime, nullable=True)
    scheduled_end = db.Column(db.DateTime, nullable=True)
    passing_percentage = db.Column(db.Float, default=40.0)
    negative_marking = db.Column(db.Float, default=0.0)
    max_warnings = db.Column(db.Integer, default=5)
    strict_proctoring = db.Column(db.Boolean, default=True)
    shuffle_questions = db.Column(db.Boolean, default=False)
    shuffle_options = db.Column(db.Boolean, default=True)
    require_webcam = db.Column(db.Boolean, default=False)
    allow_view_all_questions = db.Column(db.Boolean, default=True)
    show_answers_after_submit = db.Column(db.Boolean, default=True)
    is_published = db.Column(db.Boolean, default=False)
    results_published = db.Column(db.Boolean, default=False)
    enable_sessions = db.Column(db.Boolean, default=False)
    session_nav_mode = db.Column(db.String(20), default="locked")  # locked | free
    session_timer_mode = db.Column(db.String(20), default="per_session")  # per_session | total
    allow_return_previous = db.Column(db.Boolean, default=False)
    break_minutes = db.Column(db.Integer, default=0)
    auto_submit_session = db.Column(db.Boolean, default=True)
    visibility = db.Column(db.String(30), default="all_class")  # all_class | selected_students | hidden
    allowed_student_ids = db.Column(db.Text, default="[]")
    is_archived = db.Column(db.Boolean, default=False)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)

    school_class = db.relationship("SchoolClass")
    subject = db.relationship("Subject")
    exam = db.relationship("Exam")
    creator = db.relationship("User", foreign_keys=[created_by])
    questions = db.relationship(
        "QuizQuestion",
        back_populates="quiz",
        cascade="all, delete-orphan",
        order_by="QuizQuestion.id.asc()",
    )
    sessions = db.relationship(
        "TestSession",
        back_populates="quiz",
        cascade="all, delete-orphan",
        order_by="TestSession.order_index.asc(), TestSession.id.asc()",
    )
    attempts = db.relationship(
        "QuizAttempt",
        viewonly=True,
        primaryjoin="OnlineQuiz.id==QuizAttempt.quiz_id",
        foreign_keys="[QuizAttempt.quiz_id]",
    )

    @property
    def total_marks(self) -> float:
        return round(sum(float(q.marks or 0.0) for q in self.questions), 2)

    @property
    def allowed_student_id_set(self) -> set:
        try:
            vals = json.loads(self.allowed_student_ids or "[]")
            return {int(x) for x in vals if str(x).strip().isdigit()}
        except Exception:
            return set()

    def is_visible_to_student(self, student_id: int) -> bool:
        if getattr(self, "is_archived", False):
            return False
        vis = (getattr(self, "visibility", "all_class") or "all_class").strip().lower()
        if vis == "hidden":
            return False
        if vis == "selected_students":
            return int(student_id) in self.allowed_student_id_set
        return True

    @property
    def schedule_status(self) -> str:
        if getattr(self, "is_archived", False):
            return "Archived"
        if (getattr(self, "visibility", "all_class") or "all_class").strip().lower() == "hidden":
            return "Hidden"
        if not self.is_published:
            return "Draft"
        now = datetime.utcnow()
        if self.scheduled_start and now < self.scheduled_start:
            return "Upcoming"
        if self.scheduled_end and now > self.scheduled_end:
            return "Ended"
        return "Live"


class QuizQuestion(TimestampMixin, db.Model):
    __tablename__ = "quiz_questions"
    id = db.Column(db.Integer, primary_key=True)
    quiz_id = db.Column(db.Integer, db.ForeignKey("online_quizzes.id"), nullable=False, index=True)
    session_id = db.Column(db.Integer, db.ForeignKey("test_sessions.id"), nullable=True, index=True)
    question_text = db.Column(db.Text, nullable=False)
    option_a = db.Column(db.String(255), nullable=False)
    option_b = db.Column(db.String(255), nullable=False)
    option_c = db.Column(db.String(255), nullable=False)
    option_d = db.Column(db.String(255), nullable=False)
    correct_option = db.Column(db.String(1), nullable=False)
    marks = db.Column(db.Float, default=1.0)
    explanation = db.Column(db.Text, default="")
    quiz = db.relationship("OnlineQuiz", back_populates="questions")
    test_session = db.relationship("TestSession", back_populates="questions")

    def option_text(self, letter: str) -> str:
        mapping = {
            "A": self.option_a,
            "B": self.option_b,
            "C": self.option_c,
            "D": self.option_d,
        }
        return mapping.get((letter or "").upper(), "")


class QuizAttempt(TimestampMixin, db.Model):
    __tablename__ = "quiz_attempts"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    quiz_id = db.Column(db.Integer, db.ForeignKey("online_quizzes.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    score = db.Column(db.Float, default=0.0)
    max_score = db.Column(db.Float, default=0.0)
    percentage = db.Column(db.Float, default=0.0)
    correct_count = db.Column(db.Integer, default=0)
    wrong_count = db.Column(db.Integer, default=0)
    unanswered_count = db.Column(db.Integer, default=0)
    answers_json = db.Column(db.Text, default="{}")
    answers_seq_json = db.Column(db.Text, default="{}")
    time_taken_seconds = db.Column(db.Integer, default=0)
    violation_count = db.Column(db.Integer, default=0)
    tab_switches = db.Column(db.Integer, default=0)
    fullscreen_exits = db.Column(db.Integer, default=0)
    copy_attempts = db.Column(db.Integer, default=0)
    devtools_attempts = db.Column(db.Integer, default=0)
    violation_log_json = db.Column(db.Text, default="[]")
    flagged_for_cheating = db.Column(db.Boolean, default=False)
    auto_submitted = db.Column(db.Boolean, default=False)
    auto_submit_reason = db.Column(db.String(120), default="")
    status = db.Column(db.String(20), default="Submitted")
    started_at = db.Column(db.DateTime, default=datetime.utcnow)
    synced_to_gradebook = db.Column(db.Boolean, default=False)
    submitted_at = db.Column(db.DateTime, default=datetime.utcnow)
    session_token = db.Column(db.String(64), default="")
    client_ip = db.Column(db.String(64), default="")
    user_agent = db.Column(db.String(255), default="")
    device_fingerprint = db.Column(db.String(64), default="")
    trust_score = db.Column(db.Integer, default=100)
    webcam_enabled = db.Column(db.Boolean, default=False)
    fast_answer_flagged = db.Column(db.Boolean, default=False)
    ends_at = db.Column(db.DateTime, nullable=True)
    attempt_number = db.Column(db.Integer, default=1)
    counting_rule = db.Column(db.String(20), default="best")
    marked_review_json = db.Column(db.Text, default="[]")
    question_order_json = db.Column(db.Text, default="[]")
    option_order_json = db.Column(db.Text, default="{}")
    save_failures_count = db.Column(db.Integer, default=0)
    refresh_events_count = db.Column(db.Integer, default=0)
    last_saved_at = db.Column(db.DateTime, nullable=True)
    per_question_seconds_json = db.Column(db.Text, default="{}")
    superseded_by_id = db.Column(db.Integer, nullable=True)
    quiz = db.relationship("OnlineQuiz")
    student = db.relationship("Student")

    @property
    def device_info(self) -> str:
        from app.services.smart.quiz_service import parse_user_agent_device
        return parse_user_agent_device(self.user_agent or "")

    @property
    def answers_map(self) -> dict:
        try:
            return json.loads(self.answers_json or "{}")
        except Exception:
            return {}

    @property
    def answers_seq_map(self) -> dict:
        try:
            v = json.loads(self.answers_seq_json or "{}")
            return v if isinstance(v, dict) else {}
        except Exception:
            return {}

    @property
    def violation_logs(self) -> list:
        try:
            return json.loads(self.violation_log_json or "[]")
        except Exception:
            return []

    @property
    def marked_review_list(self) -> list:
        try:
            v = json.loads(self.marked_review_json or "[]")
            return [int(x) for x in v] if isinstance(v, list) else []
        except Exception:
            return []

    @property
    def question_order_list(self) -> list:
        try:
            v = json.loads(self.question_order_json or "[]")
            return [int(x) for x in v] if isinstance(v, list) else []
        except Exception:
            return []

    @property
    def option_order_map(self) -> dict:
        try:
            v = json.loads(self.option_order_json or "{}")
            return v if isinstance(v, dict) else {}
        except Exception:
            return {}

    @property
    def per_question_seconds_map(self) -> dict:
        try:
            v = json.loads(self.per_question_seconds_json or "{}")
            return v if isinstance(v, dict) else {}
        except Exception:
            return {}

    def recalculate_trust_score(self) -> int:
        score = 100
        score -= int(self.tab_switches or 0) * 15
        score -= int(self.fullscreen_exits or 0) * 12
        score -= int(self.copy_attempts or 0) * 10
        score -= int(self.devtools_attempts or 0) * 12
        extra_events = max(
            0,
            int(self.violation_count or 0)
            - int(self.tab_switches or 0)
            - int(self.fullscreen_exits or 0)
            - int(self.copy_attempts or 0)
            - int(self.devtools_attempts or 0),
        )
        score -= extra_events * 10
        self.trust_score = max(0, min(100, score))
        return self.trust_score

    @property
    def passed(self) -> bool:
        passing = float(self.quiz.passing_percentage or 40.0) if self.quiz else 40.0
        return float(self.percentage or 0.0) >= passing


class StudyMaterial(TimestampMixin, db.Model):
    __tablename__ = "study_materials"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    class_id = db.Column(db.Integer, db.ForeignKey("classes.id"), nullable=False)
    subject_id = db.Column(db.Integer, db.ForeignKey("subjects.id"), nullable=False)
    title = db.Column(db.String(180), nullable=False)
    description = db.Column(db.Text, default="")
    resource_url = db.Column(db.String(400), default="")
    file_name = db.Column(db.String(255), default="")
    file_path = db.Column(db.String(255), default="")
    downloads_count = db.Column(db.Integer, default=0)
    uploaded_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    school_class = db.relationship("SchoolClass")
    subject = db.relationship("Subject")


class HomeworkSubmission(TimestampMixin, db.Model):
    __tablename__ = "homework_submissions"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    homework_id = db.Column(db.Integer, db.ForeignKey("homework.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    answer_text = db.Column(db.Text, default="")
    attachment_name = db.Column(db.String(255), default="")
    teacher_remarks = db.Column(db.String(300), default="")
    grade = db.Column(db.String(20), default="")
    marks_obtained = db.Column(db.Float, nullable=True)
    attachment_path = db.Column(db.String(255), default="")
    submitted_at = db.Column(db.DateTime, nullable=True)
    graded_at = db.Column(db.DateTime, nullable=True)
    graded_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    is_late = db.Column(db.Boolean, default=False)
    status = db.Column(db.String(20), default="Submitted")
    homework = db.relationship("Homework")
    student = db.relationship("Student")


class CertificateRequest(TimestampMixin, db.Model):
    __tablename__ = "certificate_requests"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    requested_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    cert_type = db.Column(db.String(60), nullable=False)
    reason = db.Column(db.String(255), default="")
    status = db.Column(db.String(20), default="Pending")
    certificate_no = db.Column(db.String(40), default="")
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    student = db.relationship("Student")


class TransportTripAlert(TimestampMixin, db.Model):
    __tablename__ = "transport_trip_alerts"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    route_id = db.Column(db.Integer, db.ForeignKey("routes.id"), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=True)
    alert_type = db.Column(db.String(40), nullable=False)
    stop_name = db.Column(db.String(120), default="")
    message = db.Column(db.Text, default="")
    notified_count = db.Column(db.Integer, default=0)
    route = db.relationship("Route")


class ActivityFee(TimestampMixin, db.Model):
    __tablename__ = "activity_fees"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    category = db.Column(db.String(40), nullable=False)
    item_label = db.Column(db.String(160), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    status = db.Column(db.String(20), default="Due")
    payment_mode = db.Column(db.String(30), default="")
    receipt_no = db.Column(db.String(40), default="")
    paid_at = db.Column(db.DateTime, nullable=True)
    student = db.relationship("Student")


class QuizAttemptGrant(TimestampMixin, db.Model):
    __tablename__ = "quiz_attempt_grants"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    quiz_id = db.Column(db.Integer, db.ForeignKey("online_quizzes.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    granted_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    action_type = db.Column(db.String(30), default="grant_extra", nullable=False)
    counting_rule = db.Column(db.String(20), default="best", nullable=False)
    reason = db.Column(db.String(300), default="", nullable=False)
    is_consumed = db.Column(db.Boolean, default=False, nullable=False)
    consumed_attempt_id = db.Column(db.Integer, nullable=True)

    quiz = db.relationship("OnlineQuiz")
    student = db.relationship("Student")
    granted_by = db.relationship("User", foreign_keys=[granted_by_id])


class QuizAdminAuditLog(TimestampMixin, db.Model):
    __tablename__ = "quiz_admin_audit_logs"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    quiz_id = db.Column(db.Integer, db.ForeignKey("online_quizzes.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=True, index=True)
    attempt_id = db.Column(db.Integer, db.ForeignKey("quiz_attempts.id"), nullable=True)
    admin_user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    action = db.Column(db.String(40), nullable=False)
    reason = db.Column(db.String(300), default="", nullable=False)
    details = db.Column(db.Text, default="")

    quiz = db.relationship("OnlineQuiz")
    student = db.relationship("Student")
    admin_user = db.relationship("User", foreign_keys=[admin_user_id])


class TestSession(TimestampMixin, db.Model):
    __tablename__ = "test_sessions"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    quiz_id = db.Column(db.Integer, db.ForeignKey("online_quizzes.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    order_index = db.Column(db.Integer, default=1, nullable=False)
    duration_minutes = db.Column(db.Integer, default=15, nullable=False)
    marks_per_question = db.Column(db.Float, default=2.0)
    negative_marks = db.Column(db.Float, default=0.0)
    passing_marks = db.Column(db.Float, nullable=True)
    instructions = db.Column(db.Text, default="")

    quiz = db.relationship("OnlineQuiz", back_populates="sessions")
    questions = db.relationship(
        "QuizQuestion",
        back_populates="test_session",
        order_by="QuizQuestion.id.asc()",
    )

    @property
    def total_marks(self) -> float:
        return round(sum(float(q.marks or self.marks_per_question or 1.0) for q in self.questions), 2)


class SessionAttempt(TimestampMixin, db.Model):
    __tablename__ = "session_attempts"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    quiz_attempt_id = db.Column(db.Integer, db.ForeignKey("quiz_attempts.id"), nullable=False, index=True)
    session_id = db.Column(db.Integer, db.ForeignKey("test_sessions.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    status = db.Column(db.String(20), default="Not Started", nullable=False)  # Not Started | In Progress | Submitted | Auto-Submitted
    started_at = db.Column(db.DateTime, nullable=True)
    last_resumed_at = db.Column(db.DateTime, nullable=True)
    ends_at = db.Column(db.DateTime, nullable=True)
    submitted_at = db.Column(db.DateTime, nullable=True)
    break_ends_at = db.Column(db.DateTime, nullable=True)
    elapsed_seconds = db.Column(db.Integer, default=0)
    score = db.Column(db.Float, default=0.0)
    max_score = db.Column(db.Float, default=0.0)
    percentage = db.Column(db.Float, default=0.0)
    correct_count = db.Column(db.Integer, default=0)
    wrong_count = db.Column(db.Integer, default=0)
    unanswered_count = db.Column(db.Integer, default=0)
    violation_count = db.Column(db.Integer, default=0)
    auto_submitted = db.Column(db.Boolean, default=False)
    auto_submit_reason = db.Column(db.String(120), default="")

    quiz_attempt = db.relationship("QuizAttempt", backref=db.backref("session_attempts", cascade="all, delete-orphan", order_by="SessionAttempt.id.asc()"))
    test_session = db.relationship("TestSession")
    student = db.relationship("Student")
