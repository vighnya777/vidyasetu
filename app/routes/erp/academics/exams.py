from datetime import datetime
from flask import Blueprint, flash, g, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from app.core.runtime.extensions import db
from app.models import AttendanceStudent, Exam, Mark, ReportCard, SchoolClass, Student, Subject
from app.services.system.audit_service import log_audit
from app.services.messaging.channels import send_email, send_whatsapp
from app.services.documents.pdf_service import generate_admit_card_pdf, generate_report_card_pdf
from app.core.security.decorators import current_school_id, roles_required

exams_bp = Blueprint("exams", __name__, url_prefix="/admin/exams")


def _calc_grade(pct: float) -> str:
    if pct >= 90:
        return "A+"
    if pct >= 80:
        return "A"
    if pct >= 70:
        return "B+"
    if pct >= 60:
        return "B"
    if pct >= 50:
        return "C"
    if pct >= 35:
        return "D"
    return "F"


@exams_bp.route("/")
@roles_required("school_admin", "vice_principal", "teacher")
def index():
    sid = current_school_id()
    exams = Exam.query.filter_by(school_id=sid).order_by(Exam.created_at.desc()).all()
    classes = SchoolClass.query.filter_by(school_id=sid).order_by(SchoolClass.numeric_order).all()
    subjects = Subject.query.filter_by(school_id=sid).all()
    selected_exam_id = request.args.get("exam_id", type=int) or (exams[0].id if exams else None)
    selected_exam = Exam.query.filter_by(id=selected_exam_id, school_id=sid).first() if selected_exam_id else None

    students = []
    report_cards = []
    marks_map = {}
    if selected_exam:
        students = Student.query.filter_by(school_id=sid, class_id=selected_exam.class_id, status="Active").order_by(Student.roll_number).all()
        report_cards = ReportCard.query.filter_by(school_id=sid, exam_id=selected_exam.id).order_by(ReportCard.percentage.desc()).all()
        for m in Mark.query.filter_by(school_id=sid, exam_id=selected_exam.id).all():
            marks_map[(m.student_id, m.subject_id)] = m.marks_obtained

    return render_template(
        "admin/exams.html",
        exams=exams,
        classes=classes,
        subjects=subjects,
        selected_exam=selected_exam,
        students=students,
        report_cards=report_cards,
        marks_map=marks_map,
    )


@exams_bp.route("/create", methods=["POST"])
@roles_required("school_admin", "vice_principal")
def create_exam():
    sid = current_school_id()
    ex = Exam(
        school_id=sid,
        name=request.form.get("name", "Unit Test").strip(),
        exam_type=request.form.get("exam_type", "Term"),
        class_id=request.form.get("class_id", type=int),
        grading_mode=request.form.get("grading_mode", "Marks"),
    )
    db.session.add(ex)
    db.session.commit()
    log_audit("CREATE", "Exam", ex.id, f"Created exam {ex.name}")
    flash(f"Exam '{ex.name}' created.", "success")
    return redirect(url_for("exams.index", exam_id=ex.id))


@exams_bp.route("/<int:exam_id>/marks", methods=["POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def save_marks(exam_id):
    sid = current_school_id()
    ex = Exam.query.filter_by(id=exam_id, school_id=sid).first_or_404()
    subject_id = request.form.get("subject_id", type=int)
    sub = Subject.query.filter_by(id=subject_id, school_id=sid).first_or_404()
    students = Student.query.filter_by(school_id=sid, class_id=ex.class_id, status="Active").all()

    for st in students:
        raw = request.form.get(f"marks_{st.id}")
        if raw is None or raw == "":
            continue
        val = max(0.0, min(float(raw), float(sub.max_marks)))
        grade = _calc_grade((val / sub.max_marks) * 100)
        mk = Mark.query.filter_by(exam_id=ex.id, student_id=st.id, subject_id=sub.id).first()
        if mk:
            mk.marks_obtained = val
            mk.grade = grade
            mk.entered_by = current_user.id
        else:
            db.session.add(
                Mark(
                    school_id=sid,
                    exam_id=ex.id,
                    student_id=st.id,
                    subject_id=sub.id,
                    marks_obtained=val,
                    max_marks=sub.max_marks,
                    grade=grade,
                    entered_by=current_user.id,
                )
            )
    db.session.commit()
    log_audit("SAVE_MARKS", "Exam", ex.id, f"Saved marks for {sub.name}")
    flash(f"Marks saved for {sub.name}.", "success")
    return redirect(url_for("exams.index", exam_id=ex.id))


@exams_bp.route("/<int:exam_id>/publish", methods=["POST"])
@roles_required("school_admin", "vice_principal")
def publish_exam(exam_id):
    sid = current_school_id()
    ex = Exam.query.filter_by(id=exam_id, school_id=sid).first_or_404()
    students = Student.query.filter_by(school_id=sid, class_id=ex.class_id, status="Active").all()

    generated = []
    for st in students:
        st_marks = Mark.query.filter_by(school_id=sid, exam_id=ex.id, student_id=st.id).all()
        if not st_marks:
            continue
        tot_obt = sum(m.marks_obtained for m in st_marks)
        tot_max = sum(m.max_marks for m in st_marks) or 100.0
        pct = round((tot_obt / tot_max) * 100, 1)
        passed = all(m.marks_obtained >= (m.subject.pass_marks if m.subject else 35) for m in st_marks)

        att = AttendanceStudent.query.filter_by(school_id=sid, student_id=st.id).all()
        att_pct = round(sum(1 for a in att if a.status in ("Present", "Late")) / len(att) * 100, 1) if att else 92.0

        rc = ReportCard.query.filter_by(exam_id=ex.id, student_id=st.id).first()
        if not rc:
            rc = ReportCard(school_id=sid, exam_id=ex.id, student_id=st.id)
            db.session.add(rc)
        rc.total_obtained = tot_obt
        rc.total_max = tot_max
        rc.percentage = pct
        rc.overall_grade = _calc_grade(pct)
        rc.result_status = "PASS" if passed else "FAIL"
        rc.attendance_pct = att_pct
        generated.append(rc)

    # Compute ranks
    generated.sort(key=lambda r: r.percentage, reverse=True)
    for idx, rc in enumerate(generated, start=1):
        rc.class_rank = idx

    ex.is_published = True
    ex.published_at = datetime.utcnow()
    db.session.commit()

    # Notify students & parents via WhatsApp + MailSetu Email (duplicate-safe)
    notified = 0
    emails_sent = 0
    for rc in generated:
        parent = rc.student.primary_parent
        student_email = rc.student.user.email if getattr(rc.student, "user", None) and rc.student.user.email else None
        parent_email = parent.email if parent and getattr(parent, "email", None) else None
        target_email = student_email or parent_email

        if parent and parent.whatsapp_number:
            _, created = send_whatsapp(
                sid,
                parent.whatsapp_number,
                f"Result Published! {ex.name} result for {rc.student.full_name} ({rc.percentage}% • {rc.result_status}) is now automatically available in your {g.school.name} Student/Parent login. Sign in to view subject-wise marks & download the Report Card PDF. - Powered by VidyaSetu",
                template_code="result_published",
                recipient_name=parent.father_name or "Parent",
                dedupe_key=f"result-pub-{ex.id}-{rc.student_id}",
            )
            if created:
                rc.notified_at = datetime.utcnow()
                notified += 1

        if target_email:
            email_body = (
                f"Dear {rc.student.full_name},\n\n"
                f"Your {ex.name} examination result has been published by {g.school.name}.\n\n"
                f"Overall Score: {rc.total_obtained:.0f} / {rc.total_max:.0f} ({rc.percentage}%)\n"
                f"Grade: {rc.overall_grade} | Status: {rc.result_status} | Class Rank: #{rc.class_rank}\n\n"
                "Your full subject-wise marksheet and official Report Card PDF are now automatically available inside your VidyaSetu Student/Parent login — no Roll Number lookup required."
            )
            _, mail_created = send_email(
                sid,
                target_email,
                f"{ex.name} Result Published — {rc.student.full_name} ({g.school.name})",
                email_body,
                template_code="result_published",
                recipient_name=rc.student.full_name,
                dedupe_key=f"result-email-{ex.id}-{rc.student_id}",
            )
            if mail_created:
                emails_sent += 1
    db.session.commit()
    log_audit("PUBLISH_EXAM", "Exam", ex.id, f"Published {ex.name}; {len(generated)} report cards; {notified} WhatsApp; {emails_sent} Email alerts")
    flash(f"Exam '{ex.name}' published! {len(generated)} report cards are now automatically live in student/parent logins ({notified} WhatsApp, {emails_sent} Email alerts).", "success")
    return redirect(url_for("exams.index", exam_id=ex.id))


@exams_bp.route("/<int:exam_id>/admit-card/<int:student_id>")
@roles_required("school_admin", "vice_principal", "teacher")
def admit_card_pdf(exam_id, student_id):
    sid = current_school_id()
    ex = Exam.query.filter_by(id=exam_id, school_id=sid).first_or_404()
    st = Student.query.filter_by(id=student_id, school_id=sid).first_or_404()
    buf = generate_admit_card_pdf(g.school, ex, st)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=f"AdmitCard_{st.roll_number}.pdf")


@exams_bp.route("/report-card/<int:rc_id>/pdf")
@roles_required("school_admin", "vice_principal", "teacher")
def admin_report_card_pdf(rc_id):
    sid = current_school_id()
    rc = ReportCard.query.filter_by(id=rc_id, school_id=sid).first_or_404()
    marks = Mark.query.filter_by(school_id=sid, exam_id=rc.exam_id, student_id=rc.student_id).all()
    buf = generate_report_card_pdf(g.school, rc, marks)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=f"ReportCard_{rc.student.roll_number}.pdf")
