import os
from datetime import date, datetime
from flask import Blueprint, current_app, flash, g, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from werkzeug.utils import secure_filename
from app.core.security.decorators import current_school_id, roles_required
from app.core.runtime.extensions import db
from app.models import (
    ActivityFee,
    AttendanceScanLog,
    AttendanceStudent,
    Certificate,
    CertificateRequest,
    Exam,
    Homework,
    HomeworkSubmission,
    Mark,
    OnlineQuiz,
    PtmBooking,
    PtmSlot,
    QuizAttempt,
    QuizQuestion,
    Route,
    SchoolClass,
    Student,
    StudyMaterial,
    Subject,
    TransportAssignment,
    TransportTripAlert,
)
from app.services.system.audit_service import log_audit
from app.services.messaging.channels import send_whatsapp
from app.services.documents.pdf_service import generate_activity_receipt_pdf, generate_certificate_pdf

smart_bp = Blueprint("smart", __name__, url_prefix="/admin/smart")


def _allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in current_app.config["ALLOWED_EXTENSIONS"]


@smart_bp.route("/qr-attendance", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal", "teacher", "receptionist")
def qr_attendance():
    sid = current_school_id()
    if request.method == "POST":
        code = request.form.get("scan_code", "").strip()
        scan_type = request.form.get("scan_type", "IN").upper()
        if scan_type not in ("IN", "OUT"):
            scan_type = "IN"
        method = request.form.get("method", "QR").strip()
        device = request.form.get("device_label", "Main Gate Scanner").strip()

        st = Student.query.filter(
            Student.school_id == sid,
            db.or_(Student.roll_number == code.replace('VS:', ''), Student.admission_no == code),
        ).first()
        if not st:
            flash(f"No student matched code '{code}'. Use Roll No, Admission No, or RFID UID.", "danger")
            return redirect(url_for("smart.qr_attendance"))

        today = date.today()
        scan = AttendanceScanLog(
            school_id=sid,
            student_id=st.id,
            scan_date=today,
            scan_time=datetime.utcnow(),
            scan_type=scan_type,
            method=method,
            device_label=device,
        )
        if scan_type == "IN":
            rec = AttendanceStudent.query.filter_by(school_id=sid, student_id=st.id, attendance_date=today).first()
            if not rec:
                db.session.add(AttendanceStudent(
                    school_id=sid,
                    student_id=st.id,
                    section_id=st.section_id,
                    attendance_date=today,
                    status="Present",
                    marked_by=current_user.id,
                ))
            else:
                rec.status = "Present"

        if st.primary_parent and st.primary_parent.whatsapp_number:
            now_str = datetime.now().strftime("%I:%M %p")
            verb = "checked IN at school" if scan_type == "IN" else "checked OUT from school"
            msg = (
                f"Safe Campus Alert ({g.school.name}): {st.full_name} ({st.class_section}) {verb} at {now_str} via {method} ({device}). - Powered by VidyaSetu"
            )
            send_whatsapp(
                sid,
                st.primary_parent.whatsapp_number,
                msg,
                template_code=f"campus_scan_{scan_type.lower()}",
                recipient_name=st.primary_parent.father_name or "Parent",
                dedupe_key=f"scan-{st.id}-{today.isoformat()}-{scan_type}",
            )
            scan.parent_notified = True

        db.session.add(scan)
        db.session.commit()
        flash(f"Recorded {scan_type} ({method}) for {st.full_name} and notified parent.", "success")
        return redirect(url_for("smart.qr_attendance"))

    logs = AttendanceScanLog.query.filter_by(school_id=sid).order_by(AttendanceScanLog.scan_time.desc()).limit(40).all()
    students = Student.query.filter_by(school_id=sid, status="Active").order_by(Student.roll_number.asc()).limit(50).all()
    return render_template("admin/smart/qr_attendance.html", logs=logs, students=students)


@smart_bp.route("/ptm", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def ptm():
    sid = current_school_id()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "create_slot":
            db.session.add(PtmSlot(
                school_id=sid,
                teacher_id=current_user.id,
                title=request.form.get("title", "Parent-Teacher Meeting").strip(),
                slot_date=datetime.strptime(request.form.get("slot_date"), "%Y-%m-%d").date(),
                start_time=request.form.get("start_time", "10:00 AM").strip(),
                end_time=request.form.get("end_time", "10:30 AM").strip(),
                max_bookings=request.form.get("max_bookings", 5, type=int),
            ))
            db.session.commit()
            flash("PTM slot created.", "success")
        elif action == "send_reminders":
            bookings = PtmBooking.query.filter_by(school_id=sid).all()
            sent = 0
            for b in bookings:
                if b.parent and b.parent.whatsapp_number and b.slot:
                    msg = (
                        f"PTM Reminder ({g.school.name}): Your meeting '{b.slot.title}' for {b.student.full_name} is scheduled on {b.slot.slot_date.strftime('%d %b %Y')} at {b.slot.start_time}."
                    )
                    _, created = send_whatsapp(
                        sid,
                        b.parent.whatsapp_number,
                        msg,
                        template_code="ptm_reminder",
                        recipient_name=b.parent.father_name or "Parent",
                        dedupe_key=f"ptm-rem-{b.id}-{b.slot.slot_date.isoformat()}",
                    )
                    if created:
                        sent += 1
            flash(f"PTM WhatsApp reminders sent to {sent} parents.", "success")
        return redirect(url_for("smart.ptm"))

    slots = PtmSlot.query.filter_by(school_id=sid).order_by(PtmSlot.slot_date.asc()).all()
    bookings = PtmBooking.query.filter_by(school_id=sid).order_by(PtmBooking.created_at.desc()).all()
    return render_template("admin/smart/ptm.html", slots=slots, bookings=bookings)


def _parse_dt_local(val: str):
    val = (val or "").strip()
    if not val:
        return None
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(val, fmt)
        except ValueError:
            continue
    return None


@smart_bp.route("/quizzes", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def quizzes():
    sid = current_school_id()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "create_quiz":
            title = request.form.get("title", "").strip()
            if not title:
                flash("Please enter an exam title.", "warning")
                return redirect(url_for("smart.quizzes"))
            q = OnlineQuiz(
                school_id=sid,
                class_id=request.form.get("class_id", type=int),
                subject_id=request.form.get("subject_id", type=int),
                exam_id=request.form.get("exam_id", type=int) or None,
                title=title,
                description=request.form.get("description", "").strip(),
                duration_minutes=max(5, request.form.get("duration_minutes", 20, type=int) or 20),
                scheduled_start=_parse_dt_local(request.form.get("scheduled_start")),
                scheduled_end=_parse_dt_local(request.form.get("scheduled_end")),
                passing_percentage=request.form.get("passing_percentage", 40.0, type=float) or 40.0,
                negative_marking=max(0.0, request.form.get("negative_marking", 0.0, type=float) or 0.0),
                max_warnings=max(1, request.form.get("max_warnings", 5, type=int) or 5),
                strict_proctoring=bool(request.form.get("strict_proctoring")),
                shuffle_questions=bool(request.form.get("shuffle_questions")),
                shuffle_options=bool(request.form.get("shuffle_options")),
                require_webcam=bool(request.form.get("require_webcam")),
                allow_view_all_questions=bool(request.form.get("allow_view_all_questions")),
                show_answers_after_submit=bool(request.form.get("show_answers_after_submit", "1")),
                is_published=False,
                created_by=current_user.id,
            )
            db.session.add(q)
            db.session.commit()
            flash(f"Exam draft '{q.title}' created. Add questions & select correct answers, then schedule/publish when ready.", "success")
            return redirect(url_for("smart.edit_quiz", quiz_id=q.id))
        elif action == "toggle_publish":
            quiz_id = request.form.get("quiz_id", type=int)
            quiz = OnlineQuiz.query.filter_by(id=quiz_id, school_id=sid).first()
            if quiz:
                if not quiz.is_published and len(quiz.questions) == 0:
                    flash("Add at least 1 MCQ question with a correct answer before scheduling this exam.", "warning")
                else:
                    quiz.is_published = not quiz.is_published
                    db.session.commit()
                    state = "scheduled & published to students" if quiz.is_published else "moved back to Draft"
                    flash(f"Exam '{quiz.title}' is now {state}.", "success")
        elif action == "delete_quiz":
            quiz_id = request.form.get("quiz_id", type=int)
            quiz = OnlineQuiz.query.filter_by(id=quiz_id, school_id=sid).first()
            if quiz:
                QuizAttempt.query.filter_by(school_id=sid, quiz_id=quiz.id).delete()
                db.session.delete(quiz)
                db.session.commit()
                flash(f"Deleted exam '{quiz.title}'.", "info")
        elif action == "add_question":
            quiz_id = request.form.get("quiz_id", type=int)
            quiz = OnlineQuiz.query.filter_by(id=quiz_id, school_id=sid).first()
            if quiz:
                db.session.add(QuizQuestion(
                    quiz_id=quiz.id,
                    question_text=request.form.get("question_text", "").strip(),
                    option_a=request.form.get("option_a", "").strip(),
                    option_b=request.form.get("option_b", "").strip(),
                    option_c=request.form.get("option_c", "").strip(),
                    option_d=request.form.get("option_d", "").strip(),
                    correct_option=request.form.get("correct_option", "A").upper()[:1],
                    marks=request.form.get("marks", 1.0, type=float) or 1.0,
                    explanation=request.form.get("explanation", "").strip(),
                ))
                db.session.commit()
                flash("MCQ question added.", "success")
        elif action == "sync_gradebook":
            att_id = request.form.get("attempt_id", type=int)
            att = QuizAttempt.query.filter_by(id=att_id, school_id=sid).first()
            if att and att.quiz:
                exam = att.quiz.exam or Exam.query.filter_by(school_id=sid).order_by(Exam.id.desc()).first()
                if exam:
                    mk = Mark.query.filter_by(
                        school_id=sid, exam_id=exam.id, student_id=att.student_id, subject_id=att.quiz.subject_id
                    ).first()
                    if not mk:
                        mk = Mark(
                            school_id=sid,
                            exam_id=exam.id,
                            student_id=att.student_id,
                            subject_id=att.quiz.subject_id,
                            max_marks=att.max_score or 100.0,
                            marks_obtained=att.score,
                        )
                        db.session.add(mk)
                    else:
                        mk.marks_obtained = att.score
                        mk.max_marks = att.max_score or mk.max_marks
                    att.synced_to_gradebook = True
                    db.session.commit()
                    flash(f"Synced {att.student.full_name}'s score to gradebook ({exam.name}).", "success")
        return redirect(url_for("smart.quizzes"))

    quiz_list = OnlineQuiz.query.filter_by(school_id=sid).order_by(OnlineQuiz.created_at.desc()).all()
    attempts = QuizAttempt.query.filter_by(school_id=sid).order_by(QuizAttempt.updated_at.desc()).limit(50).all()
    classes = SchoolClass.query.filter_by(school_id=sid).order_by(SchoolClass.numeric_order).all()
    subjects = Subject.query.filter_by(school_id=sid).all()
    exams = Exam.query.filter_by(school_id=sid).all()
    flagged_count = sum(1 for a in attempts if a.flagged_for_cheating)
    live_count = sum(1 for a in attempts if a.status == "In Progress")
    return render_template(
        "admin/smart/quizzes.html",
        quizzes=quiz_list,
        attempts=attempts,
        classes=classes,
        subjects=subjects,
        exams=exams,
        flagged_count=flagged_count,
        live_count=live_count,
    )


@smart_bp.route("/quizzes/<int:quiz_id>/edit", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def edit_quiz(quiz_id):
    sid = current_school_id()
    quiz = OnlineQuiz.query.filter_by(id=quiz_id, school_id=sid).first_or_404()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "update_quiz":
            quiz.title = request.form.get("title", quiz.title).strip() or quiz.title
            quiz.description = request.form.get("description", "").strip()
            quiz.class_id = request.form.get("class_id", type=int) or quiz.class_id
            quiz.subject_id = request.form.get("subject_id", type=int) or quiz.subject_id
            quiz.exam_id = request.form.get("exam_id", type=int) or None
            quiz.duration_minutes = max(5, request.form.get("duration_minutes", quiz.duration_minutes, type=int) or 20)
            quiz.scheduled_start = _parse_dt_local(request.form.get("scheduled_start"))
            quiz.scheduled_end = _parse_dt_local(request.form.get("scheduled_end"))
            quiz.passing_percentage = request.form.get("passing_percentage", 40.0, type=float) or 40.0
            quiz.negative_marking = max(0.0, request.form.get("negative_marking", 0.0, type=float) or 0.0)
            quiz.max_warnings = max(1, request.form.get("max_warnings", 5, type=int) or 5)
            quiz.strict_proctoring = bool(request.form.get("strict_proctoring"))
            quiz.shuffle_questions = bool(request.form.get("shuffle_questions"))
            quiz.shuffle_options = bool(request.form.get("shuffle_options"))
            quiz.require_webcam = bool(request.form.get("require_webcam"))
            quiz.allow_view_all_questions = bool(request.form.get("allow_view_all_questions"))
            quiz.show_answers_after_submit = bool(request.form.get("show_answers_after_submit"))
            want_publish = bool(request.form.get("is_published"))
            if want_publish and len(quiz.questions) == 0:
                quiz.is_published = False
                flash("Settings saved as Draft — add at least 1 question before scheduling/publishing.", "warning")
            else:
                quiz.is_published = want_publish
                flash("Exam settings & schedule updated.", "success")
            db.session.commit()
        elif action == "add_question":
            q_text = request.form.get("question_text", "").strip()
            if q_text:
                db.session.add(QuizQuestion(
                    quiz_id=quiz.id,
                    question_text=q_text,
                    option_a=request.form.get("option_a", "").strip(),
                    option_b=request.form.get("option_b", "").strip(),
                    option_c=request.form.get("option_c", "").strip(),
                    option_d=request.form.get("option_d", "").strip(),
                    correct_option=request.form.get("correct_option", "A").upper()[:1],
                    marks=max(0.5, request.form.get("marks", 2.0, type=float) or 2.0),
                    explanation=request.form.get("explanation", "").strip(),
                ))
                db.session.commit()
                flash("Question added with answer key.", "success")
        elif action == "update_question":
            qid = request.form.get("question_id", type=int)
            qq = QuizQuestion.query.filter_by(id=qid, quiz_id=quiz.id).first()
            if qq:
                qq.question_text = request.form.get("question_text", qq.question_text).strip()
                qq.option_a = request.form.get("option_a", qq.option_a).strip()
                qq.option_b = request.form.get("option_b", qq.option_b).strip()
                qq.option_c = request.form.get("option_c", qq.option_c).strip()
                qq.option_d = request.form.get("option_d", qq.option_d).strip()
                qq.correct_option = request.form.get("correct_option", qq.correct_option).upper()[:1]
                qq.marks = max(0.5, request.form.get("marks", qq.marks, type=float) or 1.0)
                qq.explanation = request.form.get("explanation", "").strip()
                db.session.commit()
                flash("Question & correct answer updated.", "success")
        elif action == "delete_question":
            qid = request.form.get("question_id", type=int)
            qq = QuizQuestion.query.filter_by(id=qid, quiz_id=quiz.id).first()
            if qq:
                db.session.delete(qq)
                db.session.commit()
                flash("Question removed.", "info")
        elif action == "publish_now":
            if len(quiz.questions) == 0:
                flash("Add at least 1 question before scheduling this exam.", "warning")
            else:
                quiz.is_published = True
                db.session.commit()
                flash(f"Exam '{quiz.title}' is now scheduled and visible to enrolled {quiz.school_class.name if quiz.school_class else ''} students!", "success")
        return redirect(url_for("smart.edit_quiz", quiz_id=quiz.id))

    classes = SchoolClass.query.filter_by(school_id=sid).order_by(SchoolClass.numeric_order).all()
    subjects = Subject.query.filter_by(school_id=sid).all()
    exams = Exam.query.filter_by(school_id=sid).all()
    attempts = QuizAttempt.query.filter_by(school_id=sid, quiz_id=quiz.id).order_by(QuizAttempt.updated_at.desc()).all()
    return render_template(
        "admin/smart/quiz_editor.html",
        quiz=quiz,
        classes=classes,
        subjects=subjects,
        exams=exams,
        attempts=attempts,
    )


@smart_bp.route("/lms", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def lms():
    sid = current_school_id()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add_material":
            fname = ""
            file = request.files.get("file")
            if file and file.filename and _allowed_file(file.filename):
                up_dir = os.path.join(current_app.config["UPLOAD_FOLDER"], "materials")
                os.makedirs(up_dir, exist_ok=True)
                fname = secure_filename(f"mat_{int(datetime.utcnow().timestamp())}_{file.filename}")
                file.save(os.path.join(up_dir, fname))
            db.session.add(StudyMaterial(
                school_id=sid,
                class_id=request.form.get("class_id", type=int),
                subject_id=request.form.get("subject_id", type=int),
                title=request.form.get("title", "").strip(),
                description=request.form.get("description", "").strip(),
                resource_url=request.form.get("resource_url", "").strip(),
                file_name=fname,
                uploaded_by=current_user.id,
            ))
            db.session.commit()
            flash("Study material published.", "success")
        elif action == "review_submission":
            sub = HomeworkSubmission.query.filter_by(id=request.form.get("submission_id", type=int), school_id=sid).first()
            if sub:
                sub.teacher_remarks = request.form.get("teacher_remarks", "").strip()
                sub.grade = request.form.get("grade", "A").strip()
                sub.status = "Reviewed"
                db.session.commit()
                flash("Homework feedback saved.", "success")
        return redirect(url_for("smart.lms"))

    materials = StudyMaterial.query.filter_by(school_id=sid).order_by(StudyMaterial.created_at.desc()).all()
    submissions = HomeworkSubmission.query.filter_by(school_id=sid).order_by(HomeworkSubmission.created_at.desc()).all()
    classes = SchoolClass.query.filter_by(school_id=sid).order_by(SchoolClass.numeric_order).all()
    subjects = Subject.query.filter_by(school_id=sid).all()
    return render_template(
        "admin/smart/lms.html",
        materials=materials,
        submissions=submissions,
        classes=classes,
        subjects=subjects,
    )


@smart_bp.route("/at-risk", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def at_risk():
    sid = current_school_id()
    if request.method == "POST":
        st = Student.query.filter_by(id=request.form.get("student_id", type=int), school_id=sid).first()
        reason = request.form.get("reason", "academic/attendance follow-up").strip()
        if st and st.primary_parent and st.primary_parent.whatsapp_number:
            send_whatsapp(
                sid,
                st.primary_parent.whatsapp_number,
                f"Progress Alert ({g.school.name}): {st.full_name} ({st.class_section}) needs attention regarding {reason}. Please connect with the class teacher.",
                template_code="at_risk_alert",
                recipient_name=st.primary_parent.father_name or "Parent",
            )
            flash(f"Progress alert sent to {st.full_name}'s parent.", "success")
        return redirect(url_for("smart.at_risk"))

    students = Student.query.filter_by(school_id=sid, status="Active").all()
    flagged = []
    for st in students:
        att = AttendanceStudent.query.filter_by(school_id=sid, student_id=st.id).all()
        att_pct = round(sum(1 for a in att if a.status in ("Present", "Late")) / len(att) * 100, 1) if att else None
        marks = Mark.query.filter_by(school_id=sid, student_id=st.id).all()
        low_subjects = [
            f"{m.subject.name} ({round(m.marks_obtained / m.max_marks * 100)}%)"
            for m in marks
            if m.max_marks and (m.marks_obtained / m.max_marks * 100) < 45
        ]
        reasons = []
        if att_pct is not None and att_pct < 75.0:
            reasons.append(f"Low Attendance ({att_pct}%)")
        if low_subjects:
            reasons.append("Weak Subjects: " + ", ".join(low_subjects))
        if reasons:
            flagged.append({"student": st, "att_pct": att_pct, "reasons": reasons})

    return render_template("admin/smart/at_risk.html", flagged=flagged)


@smart_bp.route("/certificates", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal", "receptionist")
def certificates():
    sid = current_school_id()
    if request.method == "POST":
        req_id = request.form.get("request_id", type=int)
        decision = request.form.get("decision")
        cr = CertificateRequest.query.filter_by(id=req_id, school_id=sid).first()
        if cr and decision in ("Approved", "Rejected"):
            cr.status = decision
            cr.reviewed_by = current_user.id
            if decision == "Approved" and not cr.certificate_no:
                cnt = Certificate.query.filter_by(school_id=sid).count() + 101
                cr.certificate_no = f"CERT-{date.today().year}-{cnt:04d}"
                db.session.add(Certificate(
                    school_id=sid,
                    student_id=cr.student_id,
                    serial_no=cr.certificate_no,
                    cert_type=cr.cert_type,
                    issued_by=current_user.id,
                ))
            db.session.commit()
            if cr.student and cr.student.primary_parent:
                send_whatsapp(
                    sid,
                    cr.student.primary_parent.whatsapp_number,
                    f"Certificate Update ({g.school.name}): Your {cr.cert_type} request for {cr.student.full_name} is {decision}. Download PDF from Parent Portal.",
                    template_code="certificate_status",
                    recipient_name=cr.student.primary_parent.father_name or "Parent",
                )
            flash(f"Certificate request marked {decision}.", "success")
        return redirect(url_for("smart.certificates"))

    requests_list = CertificateRequest.query.filter_by(school_id=sid).order_by(CertificateRequest.created_at.desc()).all()
    return render_template("admin/smart/certificates.html", requests_list=requests_list)


@smart_bp.route("/transport-alerts", methods=["GET", "POST"])
@roles_required("school_admin", "transport_manager", "vice_principal")
def transport_alerts():
    sid = current_school_id()
    if request.method == "POST":
        route_id = request.form.get("route_id", type=int)
        student_id = request.form.get("student_id", type=int) or None
        alert_type = request.form.get("alert_type", "Boarded Bus").strip()
        stop_name = request.form.get("stop_name", "").strip()
        route = Route.query.filter_by(id=route_id, school_id=sid).first()
        if route:
            if student_id:
                targets = [Student.query.filter_by(id=student_id, school_id=sid).first()]
            else:
                assigns = TransportAssignment.query.filter_by(school_id=sid, route_id=route.id).all()
                targets = [a.student for a in assigns if a.student]
            notified = 0
            msg_sample = ""
            for st in targets:
                if st and st.primary_parent and st.primary_parent.whatsapp_number:
                    stop_txt = f" near {stop_name}" if stop_name else ""
                    msg_sample = (
                        f"School Bus Alert ({g.school.name}): {st.full_name} — {alert_type} on {route.name}{stop_txt} at {datetime.now().strftime('%I:%M %p')}."
                    )
                    send_whatsapp(
                        sid,
                        st.primary_parent.whatsapp_number,
                        msg_sample,
                        template_code="transport_alert",
                        recipient_name=st.primary_parent.father_name or "Parent",
                    )
                    notified += 1
            db.session.add(TransportTripAlert(
                school_id=sid,
                route_id=route.id,
                student_id=student_id,
                alert_type=alert_type,
                stop_name=stop_name,
                message=msg_sample or f"{alert_type} on {route.name}",
                notified_count=notified,
            ))
            db.session.commit()
            flash(f"Transport alert '{alert_type}' sent to {notified} parents.", "success")
        return redirect(url_for("smart.transport_alerts"))

    routes = Route.query.filter_by(school_id=sid).all()
    students = Student.query.filter_by(school_id=sid, status="Active").all()
    alerts = TransportTripAlert.query.filter_by(school_id=sid).order_by(TransportTripAlert.created_at.desc()).limit(25).all()
    return render_template("admin/smart/transport_alerts.html", routes=routes, students=students, alerts=alerts)


@smart_bp.route("/activity-fees", methods=["GET", "POST"])
@roles_required("school_admin", "accountant")
def activity_fees():
    sid = current_school_id()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add_fee":
            af = ActivityFee(
                school_id=sid,
                student_id=request.form.get("student_id", type=int),
                category=request.form.get("category", "Uniform").strip(),
                item_label=request.form.get("item_label", "").strip(),
                amount=request.form.get("amount", 0.0, type=float),
                status="Due",
            )
            db.session.add(af)
            db.session.commit()
            flash("Activity fee entry added.", "success")
        elif action == "collect":
            af = ActivityFee.query.filter_by(id=request.form.get("fee_id", type=int), school_id=sid).first()
            if af and af.status != "Paid":
                cnt = ActivityFee.query.filter_by(school_id=sid, status="Paid").count() + 501
                af.status = "Paid"
                af.payment_mode = request.form.get("payment_mode", "UPI").strip()
                af.receipt_no = f"ACT-{date.today().year}-{cnt:04d}"
                af.paid_at = datetime.utcnow()
                db.session.commit()
                if af.student and af.student.primary_parent:
                    send_whatsapp(
                        sid,
                        af.student.primary_parent.whatsapp_number,
                        f"Receipt {af.receipt_no} ({g.school.name}): Received INR {af.amount:.0f} for {af.category} - {af.item_label} ({af.student.full_name}).",
                        template_code="activity_fee_receipt",
                        recipient_name=af.student.primary_parent.father_name or "Parent",
                    )
                flash(f"Collected INR {af.amount:.0f} (Receipt {af.receipt_no}).", "success")
        return redirect(url_for("smart.activity_fees"))

    fees = ActivityFee.query.filter_by(school_id=sid).order_by(ActivityFee.created_at.desc()).all()
    students = Student.query.filter_by(school_id=sid, status="Active").all()
    collected_total = sum(f.amount for f in fees if f.status == "Paid")
    due_total = sum(f.amount for f in fees if f.status != "Paid")
    return render_template(
        "admin/smart/activity_fees.html",
        fees=fees,
        students=students,
        collected_total=collected_total,
        due_total=due_total,
    )


@smart_bp.route("/activity-fees/<int:fee_id>/receipt.pdf")
@roles_required("school_admin", "accountant", "vice_principal")
def activity_receipt_pdf(fee_id):
    af = ActivityFee.query.filter_by(id=fee_id, school_id=current_school_id(), status="Paid").first_or_404()
    buf = generate_activity_receipt_pdf(g.school, af)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=f"{af.receipt_no}.pdf")
