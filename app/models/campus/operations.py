from app.core.runtime.extensions import db
from app.models.identity.core import TimestampMixin


class Staff(TimestampMixin, db.Model):
    __tablename__ = "staff"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)
    employee_code = db.Column(db.String(40), unique=True, nullable=False)
    full_name = db.Column(db.String(150), nullable=False)
    designation = db.Column(db.String(100), nullable=False)
    department = db.Column(db.String(80), default="Academics")
    qualification = db.Column(db.String(150), default="")
    phone = db.Column(db.String(20), default="")
    email = db.Column(db.String(150), default="")
    dob = db.Column(db.Date, nullable=True)
    joining_date = db.Column(db.Date, nullable=True)
    basic_salary = db.Column(db.Float, default=30000.0)
    leave_balance = db.Column(db.Integer, default=12)
    performance_remarks = db.Column(db.Text, default="")
    status = db.Column(db.String(30), default="Active")
    user = db.relationship("User")


class Route(TimestampMixin, db.Model):
    __tablename__ = "routes"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    stops = db.Column(db.Text, default="")  # Comma-separated stops
    monthly_fee = db.Column(db.Float, default=1200.0)
    is_active = db.Column(db.Boolean, default=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey("vehicles.id"), nullable=True)
    vehicle = db.relationship("Vehicle")


class Vehicle(TimestampMixin, db.Model):
    __tablename__ = "vehicles"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    registration_no = db.Column(db.String(40), nullable=False)
    capacity = db.Column(db.Integer, default=40)
    driver_name = db.Column(db.String(120), nullable=False)
    driver_phone = db.Column(db.String(20), default="")
    insurance_expiry = db.Column(db.Date, nullable=True)
    fitness_expiry = db.Column(db.Date, nullable=True)
    gps_device_id = db.Column(db.String(80), default="")


class TransportAssignment(TimestampMixin, db.Model):
    __tablename__ = "transport_assignments"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    route_id = db.Column(db.Integer, db.ForeignKey("routes.id"), nullable=False)
    pickup_stop = db.Column(db.String(120), default="")
    student = db.relationship("Student")
    route = db.relationship("Route")


class Book(TimestampMixin, db.Model):
    __tablename__ = "books"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    title = db.Column(db.String(200), nullable=False)
    author = db.Column(db.String(150), default="")
    isbn = db.Column(db.String(40), default="", index=True)
    category = db.Column(db.String(80), default="General")
    rack_no = db.Column(db.String(30), default="")
    total_copies = db.Column(db.Integer, default=1)
    available_copies = db.Column(db.Integer, default=1)


class BookIssue(TimestampMixin, db.Model):
    __tablename__ = "book_issues"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    book_id = db.Column(db.Integer, db.ForeignKey("books.id"), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=True)
    staff_id = db.Column(db.Integer, db.ForeignKey("staff.id"), nullable=True)
    issue_date = db.Column(db.Date, nullable=False)
    due_date = db.Column(db.Date, nullable=False)
    return_date = db.Column(db.Date, nullable=True)
    fine_amount = db.Column(db.Float, default=0.0)
    status = db.Column(db.String(30), default="Issued")  # Issued, Returned, Lost
    book = db.relationship("Book")
    student = db.relationship("Student")
    staff = db.relationship("Staff")


class HostelRoom(TimestampMixin, db.Model):
    __tablename__ = "hostel_rooms"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    block_name = db.Column(db.String(60), default="Block A")
    room_no = db.Column(db.String(30), nullable=False)
    capacity = db.Column(db.Integer, default=4)
    occupied = db.Column(db.Integer, default=0)
    monthly_fee = db.Column(db.Float, default=4500.0)
    warden_name = db.Column(db.String(120), default="")


class HostelAllocation(TimestampMixin, db.Model):
    __tablename__ = "hostel_allocations"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    room_id = db.Column(db.Integer, db.ForeignKey("hostel_rooms.id"), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False)
    bed_no = db.Column(db.String(20), default="1")
    mess_plan = db.Column(db.String(80), default="Standard Veg")
    status = db.Column(db.String(30), default="Active")
    room = db.relationship("HostelRoom")
    student = db.relationship("Student")


class Visitor(TimestampMixin, db.Model):
    __tablename__ = "visitors"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    visitor_name = db.Column(db.String(150), nullable=False)
    phone = db.Column(db.String(20), nullable=False)
    id_proof = db.Column(db.String(80), default="")
    purpose = db.Column(db.String(200), nullable=False)
    whom_to_meet = db.Column(db.String(150), default="")
    entry_time = db.Column(db.DateTime, nullable=False)
    exit_time = db.Column(db.DateTime, nullable=True)
    pass_no = db.Column(db.String(40), default="")


class GatePass(TimestampMixin, db.Model):
    __tablename__ = "gate_passes"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    pass_no = db.Column(db.String(40), unique=True, nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False)
    reason = db.Column(db.String(200), nullable=False)
    pickup_person = db.Column(db.String(150), nullable=False)
    parent_otp_verified = db.Column(db.Boolean, default=False)
    issued_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    student = db.relationship("Student")


class MedicalRecord(TimestampMixin, db.Model):
    __tablename__ = "medical_records"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    record_date = db.Column(db.Date, nullable=False)
    record_type = db.Column(db.String(50), default="Checkup")  # Checkup, Infirmary Visit, Vaccination, Allergy
    height_cm = db.Column(db.Float, nullable=True)
    weight_kg = db.Column(db.Float, nullable=True)
    allergies = db.Column(db.String(200), default="")
    notes = db.Column(db.Text, default="")
    student = db.relationship("Student")


class DisciplineRecord(TimestampMixin, db.Model):
    __tablename__ = "discipline"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    incident_date = db.Column(db.Date, nullable=False)
    remark_type = db.Column(db.String(30), default="Positive")  # Positive, Warning, Serious
    title = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text, default="")
    parent_notified = db.Column(db.Boolean, default=False)
    recorded_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    student = db.relationship("Student")


class House(TimestampMixin, db.Model):
    __tablename__ = "houses"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    name = db.Column(db.String(80), nullable=False)
    color = db.Column(db.String(30), default="#059669")
    points = db.Column(db.Integer, default=0)
    captain_name = db.Column(db.String(120), default="")


class Event(TimestampMixin, db.Model):
    __tablename__ = "events"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    title = db.Column(db.String(180), nullable=False)
    category = db.Column(db.String(50), default="Academic")  # Academic, Sports, Cultural, Holiday
    event_date = db.Column(db.Date, nullable=False)
    venue = db.Column(db.String(120), default="School Campus")
    description = db.Column(db.Text, default="")
    is_public = db.Column(db.Boolean, default=True)
    status = db.Column(db.String(20), default="Scheduled")


class InventoryItem(TimestampMixin, db.Model):
    __tablename__ = "inventory"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    item_name = db.Column(db.String(150), nullable=False)
    category = db.Column(db.String(60), default="Stationery")  # Furniture, Lab, Sports, IT, Stationery
    quantity = db.Column(db.Integer, default=0)
    unit = db.Column(db.String(30), default="pcs")
    reorder_level = db.Column(db.Integer, default=5)
    location = db.Column(db.String(100), default="Main Store")


class Asset(TimestampMixin, db.Model):
    __tablename__ = "assets"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    asset_tag = db.Column(db.String(50), unique=True, nullable=False)
    name = db.Column(db.String(150), nullable=False)
    category = db.Column(db.String(60), default="IT")
    purchase_date = db.Column(db.Date, nullable=True)
    purchase_cost = db.Column(db.Float, default=0.0)
    condition = db.Column(db.String(40), default="Good")  # Good, Maintenance Needed, Retired
    maintenance_notes = db.Column(db.Text, default="")


class Certificate(TimestampMixin, db.Model):
    __tablename__ = "certificates"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    serial_no = db.Column(db.String(50), unique=True, nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False)
    cert_type = db.Column(db.String(60), nullable=False)  # Bonafide, Transfer Certificate, Character, Sports
    verify_token = db.Column(db.String(64), default="", index=True)
    remarks = db.Column(db.Text, default="")
    issued_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    student = db.relationship("Student")


class CmsPage(TimestampMixin, db.Model):
    __tablename__ = "cms_pages"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    slug = db.Column(db.String(60), nullable=False, index=True)  # about, facilities, gallery
    title = db.Column(db.String(160), nullable=False)
    body = db.Column(db.Text, default="")


class BookReservation(TimestampMixin, db.Model):
    __tablename__ = "book_reservations"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    book_id = db.Column(db.Integer, db.ForeignKey("books.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    status = db.Column(db.String(20), default="Active")  # Active, Fulfilled, Cancelled

    book = db.relationship("Book")
    student = db.relationship("Student")
