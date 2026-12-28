from app.core.runtime.extensions import db
from app.models.identity.core import TimestampMixin


class Enquiry(TimestampMixin, db.Model):
    __tablename__ = "enquiries"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    student_name = db.Column(db.String(150), nullable=False)
    class_applying = db.Column(db.String(50), nullable=False)
    parent_name = db.Column(db.String(150), default="")
    parent_whatsapp = db.Column(db.String(20), nullable=False, index=True)
    email = db.Column(db.String(150), default="")
    source = db.Column(db.String(40), default="Website")  # Website, Walk-in, Call, Referral
    status = db.Column(db.String(40), default="New", index=True)  # New, Contacted, Visit, Applied, Approved, Rejected
    follow_up_date = db.Column(db.Date, nullable=True)
    counsellor_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    notes = db.Column(db.Text, default="")
    counsellor = db.relationship("User")


class Admission(TimestampMixin, db.Model):
    __tablename__ = "admissions"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    application_no = db.Column(db.String(40), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)
    enquiry_id = db.Column(db.Integer, db.ForeignKey("enquiries.id"), nullable=True)
    student_name = db.Column(db.String(150), nullable=False)
    gender = db.Column(db.String(20), default="Male")
    dob = db.Column(db.Date, nullable=True)
    class_id = db.Column(db.Integer, db.ForeignKey("classes.id"), nullable=True)
    class_applying = db.Column(db.String(50), nullable=False)
    father_name = db.Column(db.String(150), default="")
    mother_name = db.Column(db.String(150), default="")
    parent_whatsapp = db.Column(db.String(20), nullable=False, index=True)
    parent_email = db.Column(db.String(150), default="")
    emergency_contact = db.Column(db.String(150), default="")
    address = db.Column(db.Text, default="")
    previous_school = db.Column(db.String(200), default="")
    documents_verified = db.Column(db.Boolean, default=False)
    status = db.Column(db.String(30), default="Pending", index=True)  # Pending, Waitlisted, Approved, Rejected
    rejection_reason = db.Column(db.Text, default="")
    approved_student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=True)
    consent_accepted = db.Column(db.Boolean, default=True)

    school_class = db.relationship("SchoolClass")
    applicant_user = db.relationship("User", foreign_keys=[user_id])


class CareerApplication(TimestampMixin, db.Model):
    __tablename__ = "career_applications"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    applicant_name = db.Column(db.String(150), nullable=False)
    role_applied = db.Column(db.String(100), nullable=False)
    phone = db.Column(db.String(20), nullable=False)
    email = db.Column(db.String(150), default="")
    qualification = db.Column(db.String(200), default="")
    experience_years = db.Column(db.String(30), default="")
    status = db.Column(db.String(40), default="Applied")  # Applied, Shortlisted, Interview, Hired, Rejected
    notes = db.Column(db.Text, default="")


class AlumniRegistration(TimestampMixin, db.Model):
    __tablename__ = "alumni_registrations"
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey("schools.id"), nullable=False, index=True)
    full_name = db.Column(db.String(150), nullable=False)
    batch_year = db.Column(db.String(20), nullable=False)
    phone = db.Column(db.String(20), default="")
    email = db.Column(db.String(150), default="")
    current_profession = db.Column(db.String(200), default="")
    message = db.Column(db.Text, default="")
