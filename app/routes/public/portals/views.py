import json
import random
import os
import secrets
from datetime import date, datetime, timedelta
from flask import Blueprint, current_app, flash, g, jsonify, redirect, render_template, request, send_file, session, url_for
from flask_login import current_user, login_required
from werkzeug.utils import secure_filename
from app.core.security.decorators import current_school_id
from app.core.runtime.extensions import db
from app.models import (
    ActivityFee,
    Admission,
    AttendanceStudent,
    BookIssue,
    Certificate,
    CertificateRequest,
    Homework,
    HomeworkSubmission,
    Invoice,
    LeaveRequest,
    Mark,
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
@portals_bp.route("/parent/", methods=["GET", "POST"])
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
        cards = [rc for rc in ReportCard.query.filter_by(school_id=sid, student_id=st.id).order_by(ReportCard.id.desc()).all() if rc.exam and rc.exam.is_published]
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
@portals_bp.route("/student/", methods=["GET", "POST"])
@login_required
def student_dashboard():
    if current_user.role_slug not in ("student", "super_admin"):
        flash("Access restricted to Students.", "danger")
        return redirect(url_for("public.home"))
    sid = current_school_id()
    st = Student.query.filter_by(school_id=sid, user_id=current_user.id).first()
    if not st and current_user.role_slug == "super_admin":
        st = Student.query.filter_by(school_id=sid).first()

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
    quizzes = (
        [
            q
            for q in OnlineQuiz.query.filter_by(school_id=sid, class_id=st.class_id, is_published=True)
            .order_by(OnlineQuiz.scheduled_start.desc(), OnlineQuiz.created_at.desc())
            .all()
            if len(q.questions) > 0
        ]
        if st
        else []
    )
    attempts = {}
    if st:
        for a in QuizAttempt.query.filter_by(school_id=sid, student_id=st.id).order_by(QuizAttempt.id.asc()).all():
            if a.status != "In Progress":
                attempts[a.quiz_id] = a
    tt = TimetableSlot.query.filter_by(school_id=sid, section_id=st.section_id).all() if st else []
    cards = [
        rc
        for rc in ReportCard.query.filter_by(school_id=sid, student_id=st.id)
        .order_by(ReportCard.id.desc())
        .all()
        if rc.exam and rc.exam.is_published
    ] if st else []
    report_marks = {
        rc.id: Mark.query.filter_by(school_id=sid, exam_id=rc.exam_id, student_id=st.id).all()
        for rc in cards
    } if st else {}
    books = BookIssue.query.filter_by(school_id=sid, student_id=st.id).all() if st else []
    notices = Notice.query.filter_by(school_id=sid, is_public=True).order_by(Notice.created_at.desc()).limit(6).all()
    my_admissions = []
    if not st:
        filters = []
        if current_user.email:
            filters.append(db.func.lower(Admission.parent_email) == current_user.email.lower())
        if current_user.phone:
            filters.append(Admission.parent_whatsapp == current_user.phone)
        if filters:
            my_admissions = (
                Admission.query.filter(
                    Admission.school_id == sid,
                    db.or_(*filters),
                )
                .order_by(Admission.created_at.desc())
                .all()
            )
    return render_template(
        "portals/student_dashboard.html",
        student=st,
        my_admissions=my_admissions,
        homework=hw,
        materials=materials,
        submissions=submissions,
        quizzes=quizzes,
        attempts=attempts,
        timetable=tt,
        report_cards=cards,
        report_marks=report_marks,
        books=books,
        notices=notices,
    )


def _client_ip() -> str:
    xff = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    return (xff or request.remote_addr or "unknown")[:64]


def _build_question_options(quiz, student_id: int, q) -> list:
    raw = [
        ("A", q.option_a),
        ("B", q.option_b),
        ("C", q.option_c),
        ("D", q.option_d),
    ]
    if getattr(quiz, "shuffle_options", True):
        rng = random.Random(f"opt-{quiz.id}-{student_id}-{q.id}")
        rng.shuffle(raw)
    labels = ["A", "B", "C", "D"]
    return [
        {"display": labels[i], "orig": orig_key, "text": text}
        for i, (orig_key, text) in enumerate(raw)
    ]


def _record_attempt_event(attempt, ev_type: str, detail: str, count_as_violation: bool = True):
    if count_as_violation:
        attempt.violation_count = int(attempt.violation_count or 0) + 1
        if ev_type in ("tab_switch", "window_blur"):
            attempt.tab_switches = int(attempt.tab_switches or 0) + 1
        elif ev_type in ("fullscreen_exit", "split_screen"):
            attempt.fullscreen_exits = int(attempt.fullscreen_exits or 0) + 1
        elif ev_type in ("copy_attempt", "cut_attempt", "paste_attempt", "right_click"):
            attempt.copy_attempts = int(attempt.copy_attempts or 0) + 1
        elif ev_type in ("devtools_shortcut", "print_screen", "view_source", "refresh_shortcut", "back_navigation"):
            attempt.devtools_attempts = int(attempt.devtools_attempts or 0) + 1
        attempt.flagged_for_cheating = True

    logs = attempt.violation_logs
    logs.append({
        "type": ev_type,
        "detail": detail[:160],
        "at": datetime.utcnow().strftime("%H:%M:%S UTC"),
    })
    attempt.violation_log_json = json.dumps(logs[-60:])
    attempt.recalculate_trust_score()


def _server_remaining_seconds(quiz, attempt) -> int:
    duration_sec = int((quiz.duration_minutes or 20) * 60)
    if not attempt or not attempt.started_at:
        return duration_sec
    elapsed = max(0, int((datetime.utcnow() - attempt.started_at).total_seconds()))
    return max(0, duration_sec - elapsed)


@portals_bp.route("/student/quiz/<int:quiz_id>", methods=["GET", "POST"])
@login_required
def take_quiz(quiz_id):
    if current_user.role_slug not in ("student", "super_admin"):
        flash("Access restricted to enrolled Students.", "danger")
        return redirect(url_for("public.home"))
    sid = current_school_id()
    st = Student.query.filter_by(school_id=sid, user_id=current_user.id).first()
    if not st and current_user.role_slug == "super_admin":
        st = Student.query.filter_by(school_id=sid).first()
    if not st:
        flash("Your admission must be confirmed before accessing scheduled Online MCQ Exams.", "warning")
        return redirect(url_for("portals.student_dashboard"))

    quiz = OnlineQuiz.query.filter_by(id=quiz_id, school_id=sid, is_published=True).first_or_404()
    if current_user.role_slug == "student" and quiz.class_id != st.class_id:
        flash("This exam is scheduled for a different class.", "danger")
        return redirect(url_for("portals.student_dashboard"))

    if len(quiz.questions) == 0:
        flash("This exam has no questions configured yet.", "warning")
        return redirect(url_for("portals.student_dashboard"))

    # If already submitted, jump straight to live result & answer review
    existing_done = (
        QuizAttempt.query.filter(
            QuizAttempt.school_id == sid,
            QuizAttempt.quiz_id == quiz.id,
            QuizAttempt.student_id == st.id,
            QuizAttempt.status != "In Progress",
        )
        .order_by(QuizAttempt.id.desc())
        .first()
    )
    if existing_done:
        return redirect(url_for("portals.quiz_result", quiz_id=quiz.id))

    # Enforce schedule window for GET/POST
    sched_status = quiz.schedule_status
    if sched_status == "Upcoming":
        when = quiz.scheduled_start.strftime("%d %b %Y, %I:%M %p") if quiz.scheduled_start else "soon"
        flash(f"This exam is scheduled to start on {when}.", "info")
        return redirect(url_for("portals.student_dashboard"))
    if sched_status == "Ended" and request.method == "GET":
        flash("The scheduled window for this exam has closed.", "warning")
        return redirect(url_for("portals.student_dashboard"))

    # Get or create active In Progress attempt for real-time proctoring
    attempt = (
        QuizAttempt.query.filter_by(
            school_id=sid,
            quiz_id=quiz.id,
            student_id=st.id,
            status="In Progress",
        )
        .order_by(QuizAttempt.id.desc())
        .first()
    )
    if not attempt:
        attempt = QuizAttempt(
            school_id=sid,
            quiz_id=quiz.id,
            student_id=st.id,
            max_score=quiz.total_marks,
            status="In Progress",
            started_at=datetime.utcnow(),
            client_ip=_client_ip(),
            user_agent=(request.headers.get("User-Agent") or "")[:255],
            trust_score=100,
        )
        db.session.add(attempt)
        db.session.commit()

    saved_answers = {}
    try:
        parsed = json.loads(attempt.answers_json or "{}")
        if isinstance(parsed, dict):
            saved_answers = {str(k): str(v).upper()[:1] for k, v in parsed.items() if str(v).upper()[:1] in ("A", "B", "C", "D")}
    except Exception:
        saved_answers = {}

    if request.method == "POST":
        score = 0.0
        max_score = 0.0
        correct_count = 0
        wrong_count = 0
        unanswered_count = 0
        answers = {}
        neg = float(quiz.negative_marking or 0.0)

        for q in quiz.questions:
            max_score += float(q.marks or 1.0)
            raw_form_ans = request.form.get(f"q_{q.id}")
            if raw_form_ans is None:
                ans = saved_answers.get(str(q.id), "")
            else:
                ans = (raw_form_ans or "").strip().upper()[:1]
            if ans in ("A", "B", "C", "D"):
                answers[str(q.id)] = ans
                if ans == q.correct_option:
                    score += float(q.marks or 1.0)
                    correct_count += 1
                else:
                    score -= neg
                    wrong_count += 1
            else:
                answers[str(q.id)] = ""
                unanswered_count += 1

        score = max(0.0, round(score, 2))
        max_score = round(max_score, 2)
        pct = round((score / max_score) * 100, 1) if max_score else 0.0

        auto_sub = request.form.get("auto_submitted", "0") == "1"
        auto_reason = (request.form.get("auto_submit_reason", "") or "").strip()[:120]
        duration_sec = int((quiz.duration_minutes or 20) * 60)

        # Authoritative server-side elapsed & deadline check
        server_elapsed = max(1, int((datetime.utcnow() - attempt.started_at).total_seconds())) if attempt.started_at else (request.form.get("time_taken_seconds", type=int) or 1)
        client_elapsed = request.form.get("time_taken_seconds", type=int)
        elapsed = server_elapsed if attempt.started_at else (client_elapsed or 1)

        if attempt.started_at and server_elapsed > (duration_sec + 20):
            auto_sub = True
            if not auto_reason:
                auto_reason = "Server exam deadline exceeded"
            if server_elapsed > (duration_sec + 45):
                _record_attempt_event(attempt, "server_time_overrun", f"Submitted {server_elapsed - duration_sec}s past server deadline", count_as_violation=True)
            elapsed = duration_sec

        # Server-side single-device session & IP check
        submitted_token = (request.form.get("session_token") or "").strip()
        if attempt.session_token and submitted_token and submitted_token != attempt.session_token:
            _record_attempt_event(attempt, "session_conflict", "Submitted from mismatched exam session token", count_as_violation=True)

        req_ip = _client_ip()
        if attempt.client_ip and req_ip and req_ip != attempt.client_ip:
            _record_attempt_event(attempt, "ip_change", f"IP changed mid-exam ({attempt.client_ip} -> {req_ip})", count_as_violation=True)

        # Fast-answering anomaly check
        answered_total = correct_count + wrong_count
        if answered_total >= 3 and elapsed < max(6, int(answered_total * 2.5)) and pct >= 60.0:
            attempt.fast_answer_flagged = True
            _record_attempt_event(
                attempt,
                "fast_answer_anomaly",
                f"Completed {answered_total} questions in {elapsed}s ({pct}% score)",
                count_as_violation=False,
            )
            attempt.flagged_for_cheating = True

        attempt.score = score
        attempt.max_score = max_score
        attempt.percentage = pct
        attempt.correct_count = correct_count
        attempt.wrong_count = wrong_count
        attempt.unanswered_count = unanswered_count
        attempt.answers_json = json.dumps(answers)
        attempt.time_taken_seconds = elapsed or 0
        attempt.auto_submitted = auto_sub
        attempt.auto_submit_reason = auto_reason
        attempt.status = "Auto-Submitted" if auto_sub else "Submitted"
        attempt.submitted_at = datetime.utcnow()
        attempt.recalculate_trust_score()
        db.session.commit()

        if auto_sub:
            flash(f"Exam auto-submitted ({auto_reason or 'Proctoring / Timer limit'}). Score: {score:g}/{max_score:g} ({pct}%).", "warning")
        else:
            flash(f"Exam submitted! Score: {score:g}/{max_score:g} ({pct}%). Review live answers below.", "success")
        return redirect(url_for("portals.quiz_result", quiz_id=quiz.id))

    questions = list(quiz.questions)
    if quiz.shuffle_questions:
        rng = random.Random(f"{quiz.id}-{st.id}")
        rng.shuffle(questions)

    question_options_map = {q.id: _build_question_options(quiz, st.id, q) for q in questions}

    duration_sec = int((quiz.duration_minutes or 20) * 60)
    has_progress = bool(saved_answers) or int(attempt.violation_count or 0) > 0
    if has_progress and attempt.started_at:
        elapsed_so_far = max(0, int((datetime.utcnow() - attempt.started_at).total_seconds()))
        remaining_seconds = max(30, duration_sec - elapsed_so_far)
    else:
        remaining_seconds = duration_sec
    effective_max_warnings = 5 if not quiz.max_warnings or quiz.max_warnings == 3 else int(quiz.max_warnings)

    return render_template(
        "portals/student_quiz.html",
        student=st,
        quiz=quiz,
        questions=questions,
        question_options_map=question_options_map,
        attempt=attempt,
        saved_answers=saved_answers,
        remaining_seconds=remaining_seconds,
        effective_max_warnings=effective_max_warnings,
        client_ip=_client_ip(),
    )


@portals_bp.route("/student/quiz/<int:quiz_id>/start", methods=["POST"])
@login_required
def quiz_start_session(quiz_id):
    if current_user.role_slug not in ("student", "super_admin"):
        return jsonify({"ok": False, "error": "Unauthorized"}), 403
    sid = current_school_id()
    st = Student.query.filter_by(school_id=sid, user_id=current_user.id).first()
    if not st and current_user.role_slug == "super_admin":
        st = Student.query.filter_by(school_id=sid).first()
    if not st:
        return jsonify({"ok": False, "error": "Student not enrolled"}), 403
    quiz = OnlineQuiz.query.filter_by(id=quiz_id, school_id=sid, is_published=True).first()
    if not quiz:
        return jsonify({"ok": False, "error": "Exam not found"}), 404

    payload = request.get_json(silent=True) or {}
    fp = (payload.get("device_fingerprint") or "").strip()[:64]
    webcam_ok = bool(payload.get("webcam_enabled"))
    req_ip = _client_ip()
    req_ua = (request.headers.get("User-Agent") or "")[:255]

    attempt = (
        QuizAttempt.query.filter_by(
            school_id=sid,
            quiz_id=quiz.id,
            student_id=st.id,
            status="In Progress",
        )
        .order_by(QuizAttempt.id.desc())
        .first()
    )
    if not attempt:
        attempt = QuizAttempt(
            school_id=sid,
            quiz_id=quiz.id,
            student_id=st.id,
            max_score=quiz.total_marks,
            status="In Progress",
            started_at=datetime.utcnow(),
            trust_score=100,
        )
        db.session.add(attempt)
    else:
        has_saved = bool(attempt.answers_json and attempt.answers_json not in ("", "{}"))
        if not has_saved and int(attempt.violation_count or 0) == 0:
            attempt.started_at = datetime.utcnow()
        elif attempt.session_token:
            # Another tab/device took over an active in-progress session
            _record_attempt_event(attempt, "session_conflict", "Exam session restarted/opened in another tab or device", count_as_violation=True)

    attempt.session_token = secrets.token_hex(16)
    attempt.client_ip = req_ip
    attempt.user_agent = req_ua
    if fp:
        attempt.device_fingerprint = fp
    attempt.webcam_enabled = webcam_ok
    attempt.recalculate_trust_score()
    db.session.commit()

    rem = max(30, _server_remaining_seconds(quiz, attempt))
    return jsonify({
        "ok": True,
        "remaining_seconds": rem,
        "session_token": attempt.session_token,
        "client_ip": attempt.client_ip,
        "trust_score": attempt.trust_score,
    })


@portals_bp.route("/student/quiz/<int:quiz_id>/save-progress", methods=["POST"])
@login_required
def quiz_save_progress(quiz_id):
    if current_user.role_slug not in ("student", "super_admin"):
        return jsonify({"ok": False, "error": "Unauthorized"}), 403
    sid = current_school_id()
    st = Student.query.filter_by(school_id=sid, user_id=current_user.id).first()
    if not st and current_user.role_slug == "super_admin":
        st = Student.query.filter_by(school_id=sid).first()
    if not st:
        return jsonify({"ok": False, "error": "Student not enrolled"}), 403

    quiz = OnlineQuiz.query.filter_by(id=quiz_id, school_id=sid).first()
    attempt = (
        QuizAttempt.query.filter_by(
            school_id=sid,
            quiz_id=quiz_id,
            student_id=st.id,
            status="In Progress",
        )
        .order_by(QuizAttempt.id.desc())
        .first()
    )
    if not attempt:
        return jsonify({"ok": False, "error": "No active exam session"}), 404

    payload = request.get_json(silent=True) or {}
    req_token = (payload.get("session_token") or "").strip()
    if attempt.session_token and req_token and req_token != attempt.session_token:
        return jsonify({
            "ok": False,
            "session_invalid": True,
            "error": "This exam session was opened in another tab or device.",
        }), 409

    req_ip = _client_ip()
    if attempt.client_ip and req_ip and req_ip != attempt.client_ip:
        logs = attempt.violation_logs
        if not any(item.get("type") == "ip_change" and req_ip in item.get("detail", "") for item in logs):
            _record_attempt_event(attempt, "ip_change", f"IP changed mid-exam ({attempt.client_ip} -> {req_ip})", count_as_violation=True)

    incoming = payload.get("answers")
    if isinstance(incoming, dict):
        cleaned = {}
        for k, v in incoming.items():
            val = str(v or "").strip().upper()[:1]
            if val in ("A", "B", "C", "D"):
                cleaned[str(k)] = val
        attempt.answers_json = json.dumps(cleaned)

    db.session.commit()
    rem = _server_remaining_seconds(quiz, attempt) if quiz else 0
    return jsonify({
        "ok": True,
        "server_remaining_seconds": rem,
        "trust_score": attempt.trust_score,
    })


@portals_bp.route("/student/quiz/<int:quiz_id>/proctor-event", methods=["POST"])
@login_required
def quiz_proctor_event(quiz_id):
    if current_user.role_slug not in ("student", "super_admin"):
        return jsonify({"ok": False, "error": "Unauthorized"}), 403
    sid = current_school_id()
    st = Student.query.filter_by(school_id=sid, user_id=current_user.id).first()
    if not st and current_user.role_slug == "super_admin":
        st = Student.query.filter_by(school_id=sid).first()
    if not st:
        return jsonify({"ok": False, "error": "Student not enrolled"}), 403

    quiz = OnlineQuiz.query.filter_by(id=quiz_id, school_id=sid).first()
    if not quiz:
        return jsonify({"ok": False, "error": "Exam not found"}), 404

    attempt = (
        QuizAttempt.query.filter_by(
            school_id=sid,
            quiz_id=quiz.id,
            student_id=st.id,
            status="In Progress",
        )
        .order_by(QuizAttempt.id.desc())
        .first()
    )
    if not attempt:
        return jsonify({"ok": False, "error": "No active exam session"}), 404

    payload = request.get_json(silent=True) or {}
    req_token = (payload.get("session_token") or "").strip()
    if attempt.session_token and req_token and req_token != attempt.session_token:
        return jsonify({
            "ok": False,
            "session_invalid": True,
            "error": "Exam session active on another tab or device.",
        }), 409

    ev_type = (payload.get("event_type") or "unknown").strip()[:40]
    detail = (payload.get("detail") or ev_type).strip()[:160]

    _record_attempt_event(attempt, ev_type, detail, count_as_violation=True)
    db.session.commit()

    max_w = 5 if not quiz.max_warnings or quiz.max_warnings == 3 else int(quiz.max_warnings)
    return jsonify({
        "ok": True,
        "violation_count": attempt.violation_count,
        "max_warnings": max_w,
        "warnings_left": max(0, max_w - int(attempt.violation_count or 0)),
        "should_auto_submit": bool(attempt.violation_count >= max_w),
        "trust_score": attempt.trust_score,
        "server_remaining_seconds": _server_remaining_seconds(quiz, attempt),
    })


@portals_bp.route("/student/quiz/<int:quiz_id>/result")
@login_required
def quiz_result(quiz_id):
    if current_user.role_slug not in ("student", "super_admin"):
        flash("Access restricted to Students.", "danger")
        return redirect(url_for("public.home"))
    sid = current_school_id()
    st = Student.query.filter_by(school_id=sid, user_id=current_user.id).first()
    if not st and current_user.role_slug == "super_admin":
        st = Student.query.filter_by(school_id=sid).first()
    if not st:
        flash("Admission confirmation required.", "warning")
        return redirect(url_for("portals.student_dashboard"))

    quiz = OnlineQuiz.query.filter_by(id=quiz_id, school_id=sid).first_or_404()
    attempt = (
        QuizAttempt.query.filter(
            QuizAttempt.school_id == sid,
            QuizAttempt.quiz_id == quiz.id,
            QuizAttempt.student_id == st.id,
            QuizAttempt.status != "In Progress",
        )
        .order_by(QuizAttempt.id.desc())
        .first_or_404()
    )
    answers_map = attempt.answers_map
    ordered_questions = list(quiz.questions)
    if quiz.shuffle_questions:
        random.Random(f"{quiz.id}-{st.id}").shuffle(ordered_questions)
    review_rows = []
    for idx, q in enumerate(ordered_questions, start=1):
        chosen = answers_map.get(str(q.id), "")
        is_correct = chosen == q.correct_option
        review_rows.append({
            "index": idx,
            "question": q,
            "chosen": chosen,
            "is_correct": is_correct,
            "is_unanswered": not chosen,
        })

    return render_template(
        "portals/student_quiz_result.html",
        student=st,
        quiz=quiz,
        attempt=attempt,
        review_rows=review_rows,
    )


@portals_bp.route("/teacher")
@portals_bp.route("/teacher/")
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
