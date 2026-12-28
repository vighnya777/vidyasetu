from app.core.runtime.extensions import db
from app.models.identity.core import TimestampMixin


class Notice(TimestampMixin, db.Model):
    __tablename__ = "notices"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    title = db.Column(db.String(200), nullable=False)
    content = db.Column(db.Text, nullable=False)
    category = db.Column(db.String(40), default="General")  # General, Holiday, Exam, Emergency, Event
    audience = db.Column(db.String(40), default="Test (Admin/QA Only)")  # Test (Admin/QA Only), All Students, Class, Staff, Public
    status = db.Column(db.String(20), default="Published")  # Draft, Published
    target_class_id = db.Column(db.Integer, db.ForeignKey("classes.id"), nullable=True)
    is_public = db.Column(db.Boolean, default=True)
    scheduled_at = db.Column(db.DateTime, nullable=True)
    sent_at = db.Column(db.DateTime, nullable=True)
    recipients_count = db.Column(db.Integer, default=0)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)


class MessageTemplate(TimestampMixin, db.Model):
    __tablename__ = "message_templates"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    code = db.Column(db.String(60), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    channel = db.Column(db.String(20), default="WhatsApp")  # WhatsApp, SMS, Email
    body = db.Column(db.Text, nullable=False)
    is_approved = db.Column(db.Boolean, default=True)


class MessageLog(TimestampMixin, db.Model):
    __tablename__ = "message_logs"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    channel = db.Column(db.String(20), default="WhatsApp", index=True)  # WhatsApp, SMS, Email
    recipient_name = db.Column(db.String(150), default="")
    to_address = db.Column(db.String(150), nullable=False, index=True)  # phone or email
    template_code = db.Column(db.String(60), default="custom", index=True)
    body = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(30), default="Mock Preview", index=True)  # Mock Preview, Sent, Delivered, Read, Failed
    provider_id = db.Column(db.String(120), default="")
    dedupe_key = db.Column(db.String(160), default="", index=True)
    error_message = db.Column(db.Text, default="")


class PtmSlot(TimestampMixin, db.Model):
    __tablename__ = "ptm_slots"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    title = db.Column(db.String(150), nullable=False)
    slot_date = db.Column(db.Date, nullable=False)
    start_time = db.Column(db.String(20), nullable=False)
    end_time = db.Column(db.String(20), nullable=False)
    teacher_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    class_id = db.Column(db.Integer, db.ForeignKey("classes.id"), nullable=True)
    max_bookings = db.Column(db.Integer, default=10)

    teacher = db.relationship("User")
    school_class = db.relationship("SchoolClass")


class PtmBooking(TimestampMixin, db.Model):
    __tablename__ = "ptm_bookings"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    slot_id = db.Column(db.Integer, db.ForeignKey("ptm_slots.id"), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False)
    parent_id = db.Column(db.Integer, db.ForeignKey("parents.id"), nullable=False)
    attended = db.Column(db.Boolean, default=False)
    notes = db.Column(db.String(255), default="")

    slot = db.relationship("PtmSlot")
    student = db.relationship("Student")
    parent = db.relationship("Parent")


class InAppNotification(TimestampMixin, db.Model):
    __tablename__ = "in_app_notifications"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    category = db.Column(db.String(40), default="general", index=True)
    title = db.Column(db.String(180), nullable=False)
    body = db.Column(db.Text, default="")
    link_url = db.Column(db.String(255), default="")
    is_read = db.Column(db.Boolean, default=False, index=True)
    read_at = db.Column(db.DateTime, nullable=True)

    user = db.relationship("User")
