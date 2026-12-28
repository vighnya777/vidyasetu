from app.core.runtime.extensions import db
from app.models.identity.core import TimestampMixin


class AcademicYear(TimestampMixin, db.Model):
    __tablename__ = "academic_years"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    name = db.Column(db.String(50), nullable=False)
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=False)
    is_current = db.Column(db.Boolean, default=False, nullable=False)


class SchoolClass(TimestampMixin, db.Model):
    __tablename__ = "classes"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    name = db.Column(db.String(50), nullable=False)  # e.g., Class 1, Class 5
    numeric_order = db.Column(db.Integer, default=1)
    seat_capacity = db.Column(db.Integer, default=80)
    academic_year = db.Column(db.String(40), default="2026-27")
    is_archived = db.Column(db.Boolean, default=False, nullable=False, index=True)
    sections = db.relationship("Section", backref="school_class", lazy=True)


class Section(TimestampMixin, db.Model):
    __tablename__ = "sections"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    class_id = db.Column(db.Integer, db.ForeignKey("classes.id"), nullable=False, index=True)
    name = db.Column(db.String(20), nullable=False)  # A, B
    room_no = db.Column(db.String(30), default="")
    capacity = db.Column(db.Integer, default=60)
    academic_year = db.Column(db.String(40), default="2026-27")
    is_archived = db.Column(db.Boolean, default=False, nullable=False, index=True)
    class_teacher_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)
    class_teacher = db.relationship("User", foreign_keys=[class_teacher_id])

    @property
    def phone(self):
        return (self.user.phone if self.user and self.user.phone else "") or self.alternate_mobile or self.emergency_contact_number or ""

    @property
    def email(self):
        return (self.user.email if self.user and self.user.email else "")

    @property
    def full_name(self):
        return f"{self.school_class.name}-{self.name}" if self.school_class else self.name


class Subject(TimestampMixin, db.Model):
    __tablename__ = "subjects"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    name = db.Column(db.String(100), nullable=False)
    code = db.Column(db.String(30), default="")
    max_marks = db.Column(db.Integer, default=100)
    pass_marks = db.Column(db.Integer, default=35)


class ClassSubject(TimestampMixin, db.Model):
    __tablename__ = "class_subjects"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    class_id = db.Column(db.Integer, db.ForeignKey("classes.id"), nullable=False, index=True)
    section_id = db.Column(db.Integer, db.ForeignKey("sections.id"), nullable=True, index=True)
    subject_id = db.Column(db.Integer, db.ForeignKey("subjects.id"), nullable=False, index=True)
    teacher_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)

    school_class = db.relationship("SchoolClass")
    section = db.relationship("Section")
    subject = db.relationship("Subject")
    teacher = db.relationship("User")


class Parent(TimestampMixin, db.Model):
    __tablename__ = "parents"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)
    father_name = db.Column(db.String(150), default="")
    mother_name = db.Column(db.String(150), default="")
    guardian_name = db.Column(db.String(150), default="")
    primary_mobile = db.Column(db.String(20), nullable=False, index=True)
    secondary_mobile = db.Column(db.String(20), default="")
    whatsapp_number = db.Column(db.String(20), nullable=False, index=True)
    email = db.Column(db.String(150), default="")
    occupation = db.Column(db.String(120), default="")
    address = db.Column(db.Text, default="")
    user = db.relationship("User")


class Student(TimestampMixin, db.Model):
    __tablename__ = "students"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)
    admission_no = db.Column(db.String(40), unique=True, nullable=False, index=True)
    gr_number = db.Column(db.String(40), default="", index=True)
    roll_number = db.Column(db.String(40), nullable=False, index=True)
    first_name = db.Column(db.String(100), nullable=False)
    last_name = db.Column(db.String(100), default="")
    gender = db.Column(db.String(20), default="Male")
    dob = db.Column(db.Date, nullable=True)
    blood_group = db.Column(db.String(10), default="")
    category = db.Column(db.String(30), default="General")  # General/OBC/SC/ST/EWS/RTE
    is_rte = db.Column(db.Boolean, default=False)
    class_id = db.Column(db.Integer, db.ForeignKey("classes.id"), nullable=False, index=True)
    section_id = db.Column(db.Integer, db.ForeignKey("sections.id"), nullable=False, index=True)
    house_id = db.Column(db.Integer, db.ForeignKey("houses.id"), nullable=True)
    address = db.Column(db.Text, default="")
    city = db.Column(db.String(100), default="")
    pincode = db.Column(db.String(12), default="")
    alternate_mobile = db.Column(db.String(20), default="")
    father_name = db.Column(db.String(150), default="")
    mother_name = db.Column(db.String(150), default="")
    guardian_name = db.Column(db.String(150), default="")
    emergency_contact_name = db.Column(db.String(150), default="")
    emergency_contact_number = db.Column(db.String(20), default="")
    previous_school = db.Column(db.String(200), default="")
    medical_notes = db.Column(db.Text, default="")
    photo_path = db.Column(db.String(255), default="")
    pickup_authorized = db.Column(db.Text, default="")
    status = db.Column(db.String(30), default="Active", index=True)  # Active, Transferred, Alumni

    school_class = db.relationship("SchoolClass")
    section = db.relationship("Section")
    user = db.relationship("User")

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def phone(self):
        return (self.user.phone if self.user and self.user.phone else "") or self.alternate_mobile or self.emergency_contact_number or ""

    @property
    def email(self):
        return (self.user.email if self.user and self.user.email else "")

    @property
    def class_section(self):
        c = self.school_class.name if self.school_class else ""
        s = self.section.name if self.section else ""
        return f"{c}-{s}".strip("-")

    @property
    def primary_parent(self):
        link = StudentParent.query.filter_by(student_id=self.id).first()
        return link.parent if link else None


class StudentParent(TimestampMixin, db.Model):
    __tablename__ = "student_parents"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    parent_id = db.Column(db.Integer, db.ForeignKey("parents.id"), nullable=False, index=True)
    relationship_type = db.Column(db.String(40), default="Parent")

    student = db.relationship("Student", backref="parent_links")
    parent = db.relationship("Parent", backref="student_links")


class Document(TimestampMixin, db.Model):
    __tablename__ = "documents"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    entity_type = db.Column(db.String(40), nullable=False)  # student, admission, staff, vehicle
    entity_id = db.Column(db.Integer, nullable=False, index=True)
    doc_type = db.Column(db.String(80), nullable=False)  # Aadhaar, Birth Certificate, TC, Photo
    file_name = db.Column(db.String(255), nullable=False)
    file_path = db.Column(db.String(255), nullable=False)
    verified = db.Column(db.Boolean, default=False)
    expiry_date = db.Column(db.Date, nullable=True)
