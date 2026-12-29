from app.core.runtime.extensions import db
from app.models.identity.core import TimestampMixin


class FeeStructure(TimestampMixin, db.Model):
    __tablename__ = "fee_structures"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    class_id = db.Column(db.Integer, db.ForeignKey("classes.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)  # Tuition, Admission, Exam, Transport, etc.
    category = db.Column(db.String(60), default="Tuition")
    amount = db.Column(db.Float, nullable=False, default=0.0)
    frequency = db.Column(db.String(30), default="Monthly")  # Monthly, Quarterly, Annual, One-time
    late_fee_per_day = db.Column(db.Float, default=10.0)
    school_class = db.relationship("SchoolClass")


class FeeInstallment(TimestampMixin, db.Model):
    __tablename__ = "fee_installments"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    fee_structure_id = db.Column(db.Integer, db.ForeignKey("fee_structures.id"), nullable=False)
    label = db.Column(db.String(80), nullable=False)  # e.g., December 2026
    due_date = db.Column(db.Date, nullable=False)
    amount = db.Column(db.Float, nullable=False)
    fee_structure = db.relationship("FeeStructure")


class Invoice(TimestampMixin, db.Model):
    __tablename__ = "invoices"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    invoice_no = db.Column(db.String(40), unique=True, nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    fee_label = db.Column(db.String(150), nullable=False)  # e.g., December Fees
    total_amount = db.Column(db.Float, nullable=False)
    discount_amount = db.Column(db.Float, default=0.0)
    late_fee = db.Column(db.Float, default=0.0)
    paid_amount = db.Column(db.Float, default=0.0)
    due_date = db.Column(db.Date, nullable=False, index=True)
    status = db.Column(db.String(30), default="Due", index=True)  # Due, Partial, Paid, Refunded
    reminder_before_sent = db.Column(db.Boolean, default=False)
    reminder_on_sent = db.Column(db.Boolean, default=False)
    reminder_after_sent = db.Column(db.Boolean, default=False)

    student = db.relationship("Student")

    @property
    def balance_due(self):
        return max(0.0, round((self.total_amount - self.discount_amount + self.late_fee) - self.paid_amount, 2))


class Payment(TimestampMixin, db.Model):
    __tablename__ = "payments"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    amount = db.Column(db.Float, nullable=False)
    mode = db.Column(db.String(30), nullable=False)  # UPI, Card, Netbanking, Cash, Cheque
    status = db.Column(db.String(30), default="Success", index=True)  # Pending, Success, Failed, Bounced, Refunded
    gateway = db.Column(db.String(30), default="Mock")  # UPI Gateway, Direct UPI, Offline
    gateway_order_id = db.Column(db.String(120), default="", index=True)
    gateway_payment_id = db.Column(db.String(120), default="", index=True)
    cheque_no = db.Column(db.String(60), default="")
    collected_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    remarks = db.Column(db.String(255), default="")

    invoice = db.relationship("Invoice", backref="payments")
    student = db.relationship("Student")


class Receipt(TimestampMixin, db.Model):
    __tablename__ = "receipts"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    receipt_no = db.Column(db.String(40), unique=True, nullable=False, index=True)
    payment_id = db.Column(db.Integer, db.ForeignKey("payments.id"), nullable=False, unique=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    amount = db.Column(db.Float, nullable=False)
    mode = db.Column(db.String(30), nullable=False)
    sent_whatsapp = db.Column(db.Boolean, default=False)
    sent_email = db.Column(db.Boolean, default=False)

    payment = db.relationship("Payment", backref=db.backref("receipt", uselist=False))
    student = db.relationship("Student")


class Discount(TimestampMixin, db.Model):
    __tablename__ = "discounts"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    category = db.Column(db.String(60), nullable=False)  # Sibling, Staff Child, Merit, EWS/RTE, Custom
    discount_type = db.Column(db.String(20), default="Amount")  # Amount, Percent
    value = db.Column(db.Float, nullable=False)
    status = db.Column(db.String(30), default="Pending")  # Pending, Approved, Rejected
    approved_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    notes = db.Column(db.String(255), default="")
    student = db.relationship("Student")


class Expense(TimestampMixin, db.Model):
    __tablename__ = "expenses"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    title = db.Column(db.String(160), nullable=False)
    category = db.Column(db.String(60), default="General")  # Utilities, Maintenance, Salary, Stationery, Vendor, Petty Cash
    vendor_name = db.Column(db.String(150), default="")
    amount = db.Column(db.Float, nullable=False)
    expense_date = db.Column(db.Date, nullable=False)
    payment_mode = db.Column(db.String(30), default="Bank Transfer")
    recorded_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    notes = db.Column(db.Text, default="")


class Payroll(TimestampMixin, db.Model):
    __tablename__ = "payroll"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    staff_id = db.Column(db.Integer, db.ForeignKey("staff.id"), nullable=False, index=True)
    month_label = db.Column(db.String(30), nullable=False, index=True)  # e.g., December 2026
    basic_salary = db.Column(db.Float, default=0.0)
    allowances = db.Column(db.Float, default=0.0)
    pf_deduction = db.Column(db.Float, default=0.0)
    esi_deduction = db.Column(db.Float, default=0.0)
    tds_deduction = db.Column(db.Float, default=0.0)
    other_deductions = db.Column(db.Float, default=0.0)
    net_salary = db.Column(db.Float, default=0.0)
    status = db.Column(db.String(30), default="Generated")  # Generated, Paid
    staff = db.relationship("Staff")


class UPIPaymentOrder(TimestampMixin, db.Model):
    __tablename__ = "upi_payment_orders"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    order_ref = db.Column(db.String(60), unique=True, nullable=False, index=True)
    gateway_order_id = db.Column(db.String(120), default="", index=True)
    amount = db.Column(db.Float, nullable=False)
    upi_uri = db.Column(db.Text, default="")
    payment_url = db.Column(db.Text, default="")
    status = db.Column(db.String(30), default="Pending", index=True)  # Pending, UnderReview, Paid, Expired, Failed
    provider_mode = db.Column(db.String(30), default="DirectUPI")  # UPIGateway, DirectUPI
    utr_number = db.Column(db.String(60), default="", index=True)
    last_event_id = db.Column(db.String(120), default="")
    last_event_sequence = db.Column(db.Integer, nullable=True)
    receipt_no = db.Column(db.String(40), default="")
    expires_at = db.Column(db.DateTime, nullable=True)
    paid_at = db.Column(db.DateTime, nullable=True)

    invoice = db.relationship("Invoice")
    student = db.relationship("Student")


class UPIWebhookLog(TimestampMixin, db.Model):
    __tablename__ = "upi_webhook_logs"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=True, index=True)
    order_ref = db.Column(db.String(60), default="", index=True)
    gateway_order_id = db.Column(db.String(120), default="", index=True)
    event_type = db.Column(db.String(60), default="", index=True)
    event_id = db.Column(db.String(120), default="")
    source_endpoint = db.Column(db.String(80), default="/webhooks/upi-gateway")
    signature_valid = db.Column(db.Boolean, default=False)
    http_status = db.Column(db.Integer, default=200)
    processed_ok = db.Column(db.Boolean, default=False)
    payload_json = db.Column(db.Text, default="")
    error_message = db.Column(db.String(255), default="")
    retried_count = db.Column(db.Integer, default=0)
