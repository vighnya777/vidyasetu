from app.core.runtime.extensions import db
from app.models.identity.core import TimestampMixin


class Exam(TimestampMixin, db.Model):
    __tablename__ = "exams"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)  # Unit Test 1, Mid-Term, Final
    exam_type = db.Column(db.String(40), default="Term")
    class_id = db.Column(db.Integer, db.ForeignKey("classes.id"), nullable=False, index=True)
    start_date = db.Column(db.Date, nullable=True)
    end_date = db.Column(db.Date, nullable=True)
    grading_mode = db.Column(db.String(20), default="Marks")  # Marks, Grades, CGPA
    is_published = db.Column(db.Boolean, default=False, nullable=False)
    published_at = db.Column(db.DateTime, nullable=True)

    school_class = db.relationship("SchoolClass")


class Mark(TimestampMixin, db.Model):
    __tablename__ = "marks"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    exam_id = db.Column(db.Integer, db.ForeignKey("exams.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    subject_id = db.Column(db.Integer, db.ForeignKey("subjects.id"), nullable=False, index=True)
    marks_obtained = db.Column(db.Float, nullable=False, default=0.0)
    max_marks = db.Column(db.Float, nullable=False, default=100.0)
    grade = db.Column(db.String(10), default="")
    entered_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    remarks = db.Column(db.String(255), default="")

    exam = db.relationship("Exam")
    student = db.relationship("Student")
    subject = db.relationship("Subject")
    __table_args__ = (
        db.UniqueConstraint("exam_id", "student_id", "subject_id", name="uq_exam_student_subject"),
    )


class ReportCard(TimestampMixin, db.Model):
    __tablename__ = "report_cards"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    exam_id = db.Column(db.Integer, db.ForeignKey("exams.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    total_obtained = db.Column(db.Float, default=0.0)
    total_max = db.Column(db.Float, default=0.0)
    percentage = db.Column(db.Float, default=0.0)
    overall_grade = db.Column(db.String(10), default="")
    result_status = db.Column(db.String(20), default="PASS")
    class_rank = db.Column(db.Integer, default=1)
    attendance_pct = db.Column(db.Float, default=0.0)
    teacher_remarks = db.Column(db.Text, default="Good performance. Keep it up!")
    notified_at = db.Column(db.DateTime, nullable=True)

    exam = db.relationship("Exam")
    student = db.relationship("Student")
    __table_args__ = (
        db.UniqueConstraint("exam_id", "student_id", name="uq_report_card_exam_student"),
    )


class Homework(TimestampMixin, db.Model):
    __tablename__ = "homework"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    class_id = db.Column(db.Integer, db.ForeignKey("classes.id"), nullable=False, index=True)
    section_id = db.Column(db.Integer, db.ForeignKey("sections.id"), nullable=True, index=True)
    subject_id = db.Column(db.Integer, db.ForeignKey("subjects.id"), nullable=False, index=True)
    teacher_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, default="")
    due_date = db.Column(db.Date, nullable=False)
    attachment_url = db.Column(db.String(255), default="")
    attachment_path = db.Column(db.String(255), default="")
    max_marks = db.Column(db.Float, default=100.0)
    kind = db.Column(db.String(30), default="Homework")  # Homework, Diary, Syllabus, Study Material

    school_class = db.relationship("SchoolClass")
    section = db.relationship("Section")
    subject = db.relationship("Subject")
    teacher = db.relationship("User")


class TimetableSlot(TimestampMixin, db.Model):
    __tablename__ = "timetable"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    class_id = db.Column(db.Integer, db.ForeignKey("classes.id"), nullable=False, index=True)
    section_id = db.Column(db.Integer, db.ForeignKey("sections.id"), nullable=False, index=True)
    day_of_week = db.Column(db.String(15), nullable=False)  # Monday..Saturday
    period_no = db.Column(db.Integer, nullable=False)
    start_time = db.Column(db.String(15), default="08:30")
    end_time = db.Column(db.String(15), default="09:15")
    subject_id = db.Column(db.Integer, db.ForeignKey("subjects.id"), nullable=False)
    teacher_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    substitute_teacher_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    room_no = db.Column(db.String(30), default="")
    online_meeting_link = db.Column(db.String(255), default="")

    school_class = db.relationship("SchoolClass")
    section = db.relationship("Section")
    subject = db.relationship("Subject")
    teacher = db.relationship("User", foreign_keys=[teacher_id])
    substitute_teacher = db.relationship("User", foreign_keys=[substitute_teacher_id])
