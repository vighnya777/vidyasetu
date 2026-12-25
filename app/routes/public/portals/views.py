import os
from datetime import date, datetime
from flask import Blueprint, current_app, flash, g, redirect, render_template, request, send_file, session, url_for
from flask_login import current_user, login_required
from werkzeug.utils import secure_filename
from app.core.security.decorators import current_school_id
from app.core.runtime.extensions import db
from app.models import (
    ActivityFee,
    AttendanceStudent,
    BookIssue,
    Certificate,
    CertificateRequest,
    Homework,
    HomeworkSubmission,
    Invoice,
    LeaveRequest,
    Notice,
    OnlineQuiz,
    Parent,
    PtmBooking,
    PtmSlot,
    QuizAttempt,
    Receipt,
    ReportCard,
    Section,
    Student,
    StudentParent,
    StudyMaterial,
    TimetableSlot,
    TransportAssignment,
    TransportTripAlert,
)
from app.services.billing.payments import record_payment_and_receipt
from app.services.documents.pdf_service import generate_certificate_pdf

portals_bp = Blueprint("portals", __name__)


def _allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in current_app.config["ALLOWED_EXTENSIONS"]


@portals_bp.route("/parent", methods=["GET", "POST"])
@login_required
def parent_dashboard():
    if current_user.role_slug not in ("parent", "super_admin"):
        flash("Access restricted to Parents.", "danger")
        return redirect(url_for("public.home"))
    sid = current_school_id()
    parent = Parent.query.filter_by(school_id=sid, user_id=current_user.id).first() or Parent.query.filter_by(school_id=sid).first()
    links = StudentParent.query.filter_by(school_id=sid, parent_id=parent.id).all() if parent else []
    children = [lnk.student for lnk in links if lnk.student]

    if request.method == "POST" and parent:
        action = request.form.get("action")
        if action == "apply_leave":
            st_id = request.form.get("student_id", type=int)
            if any(c.id == st_id for c in children):
                db.session.add(LeaveRequest(
                    school_id=sid,
                    applicant_type="student",
                    student_id=st_id,
                    applied_by_user_id=current_user.id,
                    from_date=datetime.strptime(request.form.get("from_date"), "%Y-%m-%d").date(),
                    to_date=datetime.strptime(request.form.get("to_date"), "%Y-%m-%d").date(),
                    reason=request.form.get("reason", "").strip(),
                ))
                db.session.commit()
                flash("Leave application submitted.", "success")
        elif action == "request_certificate":
            st_id = request.form.get("student_id", type=int)
            if any(c.id == st_id for c in children):
                db.session.add(CertificateRequest(
                    school_id=sid,
                    student_id=st_id,
                    requested_by_user_id=current_user.id,
                    cert_type=request.form.get("cert_type", "Bonafide").strip(),
                    reason=request.form.get("reason", "").strip(),
                    status="Pending",
                ))
                db.session.commit()
                flash("Certificate request submitted for school approval.", "success")
        elif action == "book_ptm":
            slot_id = request.form.get("slot_id", type=int)
            st_id = request.form.get("student_id", type=int)
            if any(c.id == st_id for c in children):
                exists = PtmBooking.query.filter_by(school_id=sid, slot_id=slot_id, student_id=st_id).first()
                if not exists:
                    db.session.add(PtmBooking(school_id=sid, slot_id=slot_id, student_id=st_id, parent_id=parent.id))
                    db.session.commit()
                    flash("PTM slot booked.", "success")
                else:
                    flash("PTM slot already booked for this student.", "info")
        elif action == "pay_invoice":
            inv_id = request.form.get("invoice_id", type=int)
            inv = Invoice.query.filter_by(id=inv_id, school_id=sid).first()
            if inv and any(c.id == inv.student_id for c in children) and inv.balance_due > 0:
                _, receipt, _ = record_payment_and_receipt(inv, inv.balance_due, mode="UPI", gateway="Mock")
                session["last_receipt_no"] = receipt.receipt_no
                return redirect(url_for("public.payment_success", receipt_no=receipt.receipt_no))
        return redirect(url_for("portals.parent_dashboard"))

    child_cards = []
    for st in children:
        att = AttendanceStudent.query.filter_by(school_id=sid, student_id=st.id).all()
        att_pct = round(sum(1 for a in att if a.status in ("Present", "Late")) / len(att) * 100, 1) if att else 0.0
        invoices = Invoice.query.filter_by(school_id=sid, student_id=st.id).all()
        activity_fees = ActivityFee.query.filter_by(school_id=sid, student_id=st.id).all()
        receipts = Receipt.query.filter_by(school_id=sid, student_id=st.id).order_by(Receipt.created_at.desc()).all()
        cards = [rc for rc in ReportCard.query.filter_by(school_id=sid, student_id=st.id).all() if rc.exam and rc.exam.is_published]
        hw = Homework.query.filter_by(school_id=sid, class_id=st.class_id).order_by(Homework.due_date.desc()).limit(5).all()
        tt = TimetableSlot.query.filter_by(school_id=sid, section_id=st.section_id).limit(8).all()
        tr = TransportAssignment.query.filter_by(school_id=sid, student_id=st.id).first()
        tr_alerts = TransportTripAlert.query.filter_by(school_id=sid, route_id=tr.route_id).order_by(TransportTripAlert.created_at.desc()).limit(3).all() if tr else []
        cert_reqs = CertificateRequest.query.filter_by(school_id=sid, student_id=st.id).order_by(CertificateRequest.created_at.desc()).all()
        leaves = LeaveRequest.query.filter_by(school_id=sid, student_id=st.id).order_by(LeaveRequest.created_at.desc()).limit(5).all()
        child_cards.append({
            "student": st,
            "att_pct": att_pct,
            "invoices": invoices,
            "activity_fees": activity_fees,
            "receipts": receipts,
            "report_cards": cards,
            "homework": hw,
            "timetable": tt,
            "transport": tr,
            "transport_alerts": tr_alerts,
            "cert_requests": cert_reqs,
            "leaves": leaves,
        })

    notices = Notice.query.filter_by(school_id=sid).order_by(Notice.created_at.desc()).limit(6).all()
    ptm_slots = PtmSlot.query.filter_by(school_id=sid).order_by(PtmSlot.slot_date.asc()).all()
    my_bookings = PtmBooking.query.filter_by(school_id=sid, parent_id=parent.id).all() if parent else []
    return render_template(
        "portals/parent_dashboard.html",
        parent=parent,
        child_cards=child_cards,
        notices=notices,
        ptm_slots=ptm_slots,
        my_bookings=my_bookings,
    )


@portals_bp.route("/parent/certificate/<int:req_id>/pdf")
@login_required
def download_parent_certificate(req_id):
    if current_user.role_slug not in ("parent", "super_admin"):
        flash("Unauthorized.", "danger")
        return redirect(url_for("public.home"))
    sid = current_school_id()
    cr = CertificateRequest.query.filter_by(id=req_id, school_id=sid, status="Approved").first_or_404()
    if current_user.role_slug == "parent":
        parent = Parent.query.filter_by(school_id=sid, user_id=current_user.id).first()
        if not parent or not any(s.id == cr.student_id for s in parent.students):
            flash("Unauthorized certificate access.", "danger")
            return redirect(url_for("portals.parent_dashboard"))
    cert = Certificate.query.filter_by(school_id=sid, serial_no=cr.certificate_no).first()
    if not cert:
        cert = Certificate(school_id=sid, student_id=cr.student_id, serial_no=cr.certificate_no or f"CERT-{cr.id}", cert_type=cr.cert_type, student=cr.student, created_at=cr.created_at or datetime.utcnow())
    buf = generate_certificate_pdf(g.school, cert)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=f"{cr.cert_type}_{cr.student.roll_number}.pdf")


@portals_bp.route("/student", methods=["GET", "POST"])
@login_required
def student_dashboard():
    if current_user.role_slug not in ("student", "super_admin"):
        flash("Access restricted to Students.", "danger")
        return redirect(url_for("public.home"))
    sid = current_school_id()
    st = Student.query.filter_by(school_id=sid, user_id=current_user.id).first() or Student.query.filter_by(school_id=sid).first()

    if request.method == "POST" and st:
        hw_id = request.form.get("homework_id", type=int)
        ans = request.form.get("answer_text", "").strip()
        fname = ""
        file = request.files.get("attachment")
        if file and file.filename and _allowed_file(file.filename):
            up_dir = os.path.join(current_app.config["UPLOAD_FOLDER"], "submissions")
            os.makedirs(up_dir, exist_ok=True)
            fname = secure_filename(f"hw_{hw_id}_{st.roll_number}_{file.filename}")
            file.save(os.path.join(up_dir, fname))
        if hw_id and (ans or fname):
            db.session.add(HomeworkSubmission(
                school_id=sid,
                homework_id=hw_id,
                student_id=st.id,
                answer_text=ans,
                attachment_name=fname,
                status="Submitted",
            ))
            db.session.commit()
            flash("Homework submitted successfully!", "success")
        return redirect(url_for("portals.student_dashboard"))

    hw = Homework.query.filter_by(school_id=sid, class_id=st.class_id).order_by(Homework.due_date.desc()).all() if st else []
    materials = StudyMaterial.query.filter_by(school_id=sid, class_id=st.class_id).order_by(StudyMaterial.created_at.desc()).all() if st else []
    submissions = {s.homework_id: s for s in HomeworkSubmission.query.filter_by(school_id=sid, student_id=st.id).all()} if st else {}
    quizzes = OnlineQuiz.query.filter_by(school_id=sid, class_id=st.class_id, is_published=True).all() if st else []
    attempts = {a.quiz_id: a for a in QuizAttempt.query.filter_by(school_id=sid, student_id=st.id).all()} if st else {}
    tt = TimetableSlot.query.filter_by(school_id=sid, section_id=st.section_id).all() if st else []
    cards = [rc for rc in ReportCard.query.filter_by(school_id=sid, student_id=st.id).all() if rc.exam and rc.exam.is_published] if st else []
    books = BookIssue.query.filter_by(school_id=sid, student_id=st.id).all() if st else []
    notices = Notice.query.filter_by(school_id=sid, is_public=True).order_by(Notice.created_at.desc()).limit(6).all()
    return render_template(
        "portals/student_dashboard.html",
        student=st,
        homework=hw,
        materials=materials,
        submissions=submissions,
        quizzes=quizzes,
        attempts=attempts,
        timetable=tt,
        report_cards=cards,
        books=books,
        notices=notices,
    )


@portals_bp.route("/student/quiz/<int:quiz_id>", methods=["GET", "POST"])
@login_required
def take_quiz(quiz_id):
    if current_user.role_slug not in ("student", "super_admin"):
        flash("Access restricted to Students.", "danger")
        return redirect(url_for("public.home"))
    sid = current_school_id()
    st = Student.query.filter_by(school_id=sid, user_id=current_user.id).first() or Student.query.filter_by(school_id=sid).first()
    quiz = OnlineQuiz.query.filter_by(id=quiz_id, school_id=sid, is_published=True).first_or_404()
    if request.method == "POST" and st:
        score = 0.0
        max_score = 0.0
        for q in quiz.questions:
            max_score += q.marks
            ans = request.form.get(f"q_{q.id}", "").upper()
            if ans == q.correct_option:
                score += q.marks
        pct = round(score / max_score * 100, 1) if max_score else 0.0
        db.session.add(QuizAttempt(
            school_id=sid,
            quiz_id=quiz.id,
            student_id=st.id,
            score=score,
            max_score=max_score,
            percentage=pct,
        ))
        db.session.commit()
        flash(f"Quiz submitted! Score: {score:.0f}/{max_score:.0f} ({pct}%).", "success")
        return redirect(url_for("portals.student_dashboard"))
    return render_template("portals/student_quiz.html", student=st, quiz=quiz)


@portals_bp.route("/teacher")
@login_required
def teacher_dashboard():
    if current_user.role_slug not in ("teacher", "school_admin", "vice_principal", "super_admin"):
        flash("Access restricted to Teachers.", "danger")
        return redirect(url_for("public.home"))
    sid = current_school_id()
    sections = Section.query.filter_by(school_id=sid, class_teacher_id=current_user.id).all()
    if not sections:
        sections = Section.query.filter_by(school_id=sid).limit(2).all()
    section_ids = [s.id for s in sections]
    students = Student.query.filter(Student.school_id == sid, Student.section_id.in_(section_ids)).all() if section_ids else []
    tt = TimetableSlot.query.filter_by(school_id=sid, teacher_id=current_user.id).all()
    hw = Homework.query.filter_by(school_id=sid).order_by(Homework.due_date.desc()).limit(8).all()
    return render_template("portals/teacher_dashboard.html", sections=sections, students=students, timetable=tt, homework=hw)
