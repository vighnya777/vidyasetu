import json
import random
import os
import secrets
from datetime import date, datetime, timedelta
from flask import Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, send_file, session, url_for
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
from app.services.smart.quiz_service import (
    auto_submit_if_expired,
    effective_max_warnings,
    ensure_attempt_orders,
    get_active_grant,
    get_effective_attempt,
    record_proctor_event,
    score_and_finalize_attempt,
    serialize_attempt_questions,
    server_remaining_seconds,
)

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
    in_progress_attempts = {}
    quiz_grants = {}
    published_quiz_results = []
    if st:
        for q in quizzes:
            ip_att = (
                QuizAttempt.query.filter_by(
                    school_id=sid, quiz_id=q.id, student_id=st.id, status="In Progress"
                )
                .order_by(QuizAttempt.id.desc())
                .first()
            )
            if ip_att and not auto_submit_if_expired(q, ip_att):
                in_progress_attempts[q.id] = ip_att
            eff = get_effective_attempt(sid, q.id, st.id)
            if eff:
                attempts[q.id] = eff
                if getattr(q, "results_published", False):
                    published_quiz_results.append({"quiz": q, "attempt": eff})
            gr = get_active_grant(sid, q.id, st.id)
            if gr:
                quiz_grants[q.id] = gr
    tt = TimetableSlot.query.filter_by(school_id=sid, section_id=st.section_id).all() if st else []
    from app.models.results import ResultSession, StudentResultRecord
    from app.services.results import check_and_publish_scheduled_sessions
    check_and_publish_scheduled_sessions(sid, base_url=request.url_root.rstrip("/"))
    official_result_records = (
        StudentResultRecord.query.join(ResultSession, StudentResultRecord.session_id == ResultSession.id)
        .filter(
            StudentResultRecord.school_id == sid,
            StudentResultRecord.student_id == st.id,
            ResultSession.status.in_(("Published", "Locked")),
        )
        .order_by(ResultSession.published_at.desc(), ResultSession.id.desc())
        .all()
    ) if st else []
    unseen_official_results = [r for r in official_result_records if r.seen_at is None]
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
    if st and st.class_id:
        notices = (
            Notice.query.filter(
                Notice.school_id == sid,
                db.or_(
                    db.and_(Notice.target_class_id.is_(None), Notice.is_public.is_(True)),
                    Notice.target_class_id == st.class_id,
                ),
            )
            .order_by(Notice.created_at.desc())
            .limit(6)
            .all()
        )
    else:
        notices = (
            Notice.query.filter(
                Notice.school_id == sid,
                Notice.target_class_id.is_(None),
                Notice.is_public.is_(True),
            )
            .order_by(Notice.created_at.desc())
            .limit(6)
            .all()
        )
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
        in_progress_attempts=in_progress_attempts,
        quiz_grants=quiz_grants,
        published_quiz_results=published_quiz_results,
        timetable=tt,
        official_result_records=official_result_records,
        unseen_official_results=unseen_official_results,
        report_cards=cards,
        report_marks=report_marks,
        books=books,
        notices=notices,
    )


def _client_ip() -> str:
    xff = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    return (xff or request.remote_addr or "unknown")[:64]


def _resolve_portal_student(sid: int):
    st = Student.query.filter_by(school_id=sid, user_id=current_user.id).first()
    if not st and current_user.role_slug == "super_admin":
        st = Student.query.filter_by(school_id=sid).first()
    return st


@portals_bp.route("/student/quiz/<int:quiz_id>", methods=["GET", "POST"])
@login_required
def take_quiz(quiz_id):
    if current_user.role_slug not in ("student", "super_admin"):
        flash("Access restricted to enrolled Students.", "danger")
        return redirect(url_for("public.home"))
    sid = current_school_id()
    st = _resolve_portal_student(sid)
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

    # Auto-submit any expired In Progress attempt first
    active_attempt = (
        QuizAttempt.query.filter_by(
            school_id=sid,
            quiz_id=quiz.id,
            student_id=st.id,
            status="In Progress",
        )
        .order_by(QuizAttempt.id.desc())
        .first()
    )
    if active_attempt and auto_submit_if_expired(quiz, active_attempt):
        active_attempt = None

    active_grant = get_active_grant(sid, quiz.id, st.id)

    # If already finished and no active attempt and no extra-attempt grant -> go to result
    if not active_attempt and not active_grant:
        existing_done = get_effective_attempt(sid, quiz.id, st.id)
        if existing_done:
            return redirect(url_for("portals.quiz_result", quiz_id=quiz.id))

    sched_status = quiz.schedule_status
    if sched_status == "Upcoming":
        when = quiz.scheduled_start.strftime("%d %b %Y, %I:%M %p") if quiz.scheduled_start else "soon"
        flash(f"This exam is scheduled to start on {when}.", "info")
        return redirect(url_for("portals.student_dashboard"))
    if sched_status == "Ended" and request.method == "GET" and not active_attempt:
        flash("The scheduled window for this exam has closed.", "warning")
        return redirect(url_for("portals.student_dashboard"))

    if request.method == "POST":
        if not active_attempt:
            flash("No active exam attempt found to submit.", "warning")
            return redirect(url_for("portals.quiz_result", quiz_id=quiz.id))

        submitted_token = (request.form.get("session_token") or "").strip()
        if active_attempt.session_token and submitted_token and submitted_token != active_attempt.session_token:
            flash("This exam session was locked because it was opened on another tab or device.", "danger")
            return redirect(url_for("portals.take_quiz", quiz_id=quiz.id))

        form_answers = {}
        for q in quiz.questions:
            raw_val = request.form.get(f"q_{q.id}")
            if raw_val is not None:
                form_answers[str(q.id)] = raw_val.strip().upper()[:1]

        auto_sub = request.form.get("auto_submitted", "0") == "1"
        auto_reason = (request.form.get("auto_submit_reason", "") or "").strip()[:120]
        if server_remaining_seconds(quiz, active_attempt) <= 0:
            auto_sub = True
            if not auto_reason:
                auto_reason = "Server exam timer expired"

        score_and_finalize_attempt(
            quiz,
            active_attempt,
            override_answers=form_answers,
            auto_submitted=auto_sub,
            auto_reason=auto_reason,
        )
        db.session.commit()

        if auto_sub:
            flash(f"Exam auto-submitted ({auto_reason or 'Proctoring / Timer limit'}). Your server-saved answers have been recorded.", "warning")
        else:
            flash("Exam submitted successfully! Your responses have been recorded.", "success")
        return redirect(url_for("portals.quiz_result", quiz_id=quiz.id))

    # GET: NEVER send questions or options in HTML before Start!
    rem_sec = server_remaining_seconds(quiz, active_attempt) if active_attempt else int((quiz.duration_minutes or 20) * 60)
    return render_template(
        "portals/student_quiz.html",
        student=st,
        quiz=quiz,
        question_count=len(quiz.questions),
        has_active_attempt=bool(active_attempt),
        active_grant=active_grant,
        attempt=active_attempt,
        remaining_seconds=rem_sec,
        effective_max_warnings=effective_max_warnings(quiz),
        client_ip=_client_ip(),
    )


@portals_bp.route("/student/quiz/<int:quiz_id>/start", methods=["POST"])
@login_required
def quiz_start_session(quiz_id):
    if current_user.role_slug not in ("student", "super_admin"):
        return jsonify({"ok": False, "error": "Unauthorized"}), 403
    sid = current_school_id()
    st = _resolve_portal_student(sid)
    if not st:
        return jsonify({"ok": False, "error": "Student not enrolled"}), 403
    quiz = OnlineQuiz.query.filter_by(id=quiz_id, school_id=sid, is_published=True).first()
    if not quiz:
        return jsonify({"ok": False, "error": "Exam not found"}), 404
    if current_user.role_slug == "student" and quiz.class_id != st.class_id:
        return jsonify({"ok": False, "error": "This exam is scheduled for a different class."}), 403
    if len(quiz.questions) == 0:
        return jsonify({"ok": False, "error": "This exam has no questions configured."}), 400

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
    if attempt and auto_submit_if_expired(quiz, attempt):
        return jsonify({
            "ok": False,
            "expired": True,
            "redirect_url": url_for("portals.quiz_result", quiz_id=quiz.id),
            "error": "Your exam timer has expired. Saved answers were auto-submitted.",
        }), 409

    now = datetime.utcnow()
    duration_sec = int((quiz.duration_minutes or 20) * 60)

    if not attempt:
        prev_attempts = (
            QuizAttempt.query.filter_by(school_id=sid, quiz_id=quiz.id, student_id=st.id)
            .order_by(QuizAttempt.id.desc())
            .all()
        )
        grant = get_active_grant(sid, quiz.id, st.id)
        if prev_attempts and not grant:
            return jsonify({
                "ok": False,
                "already_submitted": True,
                "redirect_url": url_for("portals.quiz_result", quiz_id=quiz.id),
                "error": "You have already completed this exam.",
            }), 409

        next_num = max((int(a.attempt_number or 1) for a in prev_attempts), default=0) + 1
        counting_rule = grant.counting_rule if grant else "best"
        attempt = QuizAttempt(
            school_id=sid,
            quiz_id=quiz.id,
            student_id=st.id,
            max_score=quiz.total_marks,
            status="In Progress",
            started_at=now,
            ends_at=now + timedelta(seconds=duration_sec),
            attempt_number=next_num,
            counting_rule=counting_rule,
            client_ip=req_ip,
            user_agent=req_ua,
            trust_score=100,
        )
        db.session.add(attempt)
        db.session.flush()

        if grant:
            for prev in prev_attempts:
                if prev.status in ("Submitted", "Auto-Submitted"):
                    prev.status = "Archived" if grant.action_type == "reset" else "Superseded"
                    prev.superseded_by_id = attempt.id
            grant.is_consumed = True
            grant.consumed_attempt_id = attempt.id
    else:
        # Existing In Progress attempt: NEVER reset started_at or ends_at!
        if not attempt.ends_at:
            base_start = attempt.started_at or now
            attempt.started_at = base_start
            attempt.ends_at = base_start + timedelta(seconds=duration_sec)
        if attempt.session_token:
            attempt.refresh_events_count = int(attempt.refresh_events_count or 0) + 1
            record_proctor_event(
                attempt,
                "session_resume",
                "Exam session resumed / refreshed",
                count_as_violation=False,
            )

    # Rotate single-device session token so any older tab/device receives 409 on next heartbeat
    attempt.session_token = secrets.token_hex(16)
    attempt.client_ip = req_ip
    attempt.user_agent = req_ua
    if fp:
        attempt.device_fingerprint = fp
    attempt.webcam_enabled = webcam_ok

    questions_payload = serialize_attempt_questions(quiz, attempt)
    attempt.recalculate_trust_score()
    db.session.commit()

    rem = server_remaining_seconds(quiz, attempt)
    return jsonify({
        "ok": True,
        "attempt_id": attempt.id,
        "attempt_number": int(attempt.attempt_number or 1),
        "remaining_seconds": rem,
        "ends_at": attempt.ends_at.isoformat() + "Z" if attempt.ends_at else None,
        "session_token": attempt.session_token,
        "client_ip": attempt.client_ip,
        "trust_score": int(attempt.trust_score or 100),
        "violation_count": int(attempt.violation_count or 0),
        "max_warnings": effective_max_warnings(quiz),
        "saved_answers": attempt.answers_map,
        "marked_review": attempt.marked_review_list,
        "questions": questions_payload,
    })


@portals_bp.route("/student/quiz/<int:quiz_id>/save-progress", methods=["POST"])
@login_required
def quiz_save_progress(quiz_id):
    if current_user.role_slug not in ("student", "super_admin"):
        return jsonify({"ok": False, "error": "Unauthorized"}), 403
    sid = current_school_id()
    st = _resolve_portal_student(sid)
    if not st:
        return jsonify({"ok": False, "error": "Student not enrolled"}), 403

    quiz = OnlineQuiz.query.filter_by(id=quiz_id, school_id=sid).first()
    if not quiz:
        return jsonify({"ok": False, "error": "Exam not found"}), 404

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
        current_app.logger.warning("save-progress: no active attempt quiz=%s student=%s", quiz_id, st.id)
        return jsonify({"ok": False, "error": "No active exam session"}), 404

    if auto_submit_if_expired(quiz, attempt):
        return jsonify({
            "ok": False,
            "expired": True,
            "redirect_url": url_for("portals.quiz_result", quiz_id=quiz.id),
            "error": "Exam time expired; your saved answers were auto-submitted.",
        }), 409

    payload = request.get_json(silent=True) or {}
    req_token = (payload.get("session_token") or "").strip()
    if attempt.session_token and req_token != attempt.session_token:
        current_app.logger.warning("save-progress: session token mismatch quiz=%s student=%s", quiz_id, st.id)
        return jsonify({
            "ok": False,
            "session_invalid": True,
            "error": "This exam session was opened in another tab or device.",
        }), 409

    valid_qids = {str(q.id) for q in quiz.questions}
    incoming = payload.get("answers")
    if isinstance(incoming, dict):
        cleaned = {}
        for k, v in incoming.items():
            sk = str(k)
            if sk not in valid_qids:
                continue
            val = str(v or "").strip().upper()[:1]
            if val in ("A", "B", "C", "D"):
                cleaned[sk] = val
        attempt.answers_json = json.dumps(cleaned)

    marked = payload.get("marked_review")
    if isinstance(marked, list):
        cleaned_marked = sorted({int(x) for x in marked if str(x).isdigit() and str(x) in valid_qids})
        attempt.marked_review_json = json.dumps(cleaned_marked)

    q_times = payload.get("per_question_seconds")
    if isinstance(q_times, dict):
        cur_times = attempt.per_question_seconds_map
        for k, v in q_times.items():
            if str(k) in valid_qids:
                try:
                    cur_times[str(k)] = max(0, int(v))
                except Exception:
                    pass
        attempt.per_question_seconds_json = json.dumps(cur_times)

    failed_delta = payload.get("failed_saves_delta")
    if isinstance(failed_delta, int) and failed_delta > 0:
        attempt.save_failures_count = int(attempt.save_failures_count or 0) + min(failed_delta, 50)

    attempt.last_saved_at = datetime.utcnow()
    db.session.commit()

    rem = server_remaining_seconds(quiz, attempt)
    return jsonify({
        "ok": True,
        "saved_count": len(attempt.answers_map),
        "server_remaining_seconds": rem,
        "trust_score": int(attempt.trust_score or 100),
        "violation_count": int(attempt.violation_count or 0),
        "saved_at": attempt.last_saved_at.isoformat() + "Z",
    })


@portals_bp.route("/student/quiz/<int:quiz_id>/proctor-event", methods=["POST"])
@login_required
def quiz_proctor_event(quiz_id):
    if current_user.role_slug not in ("student", "super_admin"):
        return jsonify({"ok": False, "error": "Unauthorized"}), 403
    sid = current_school_id()
    st = _resolve_portal_student(sid)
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

    if auto_submit_if_expired(quiz, attempt):
        return jsonify({
            "ok": False,
            "expired": True,
            "redirect_url": url_for("portals.quiz_result", quiz_id=quiz.id),
            "error": "Exam timer expired.",
        }), 409

    payload = request.get_json(silent=True) or {}
    req_token = (payload.get("session_token") or "").strip()
    if attempt.session_token and req_token != attempt.session_token:
        return jsonify({
            "ok": False,
            "session_invalid": True,
            "error": "Exam session active on another tab or device.",
        }), 409

    ev_type = (payload.get("event_type") or "unknown").strip()[:40]
    detail = (payload.get("detail") or ev_type).strip()[:160]

    record_proctor_event(attempt, ev_type, detail, count_as_violation=True)
    max_w = effective_max_warnings(quiz)
    should_auto = bool(int(attempt.violation_count or 0) >= max_w)
    if should_auto:
        score_and_finalize_attempt(
            quiz,
            attempt,
            override_answers=None,
            auto_submitted=True,
            auto_reason=f"Exceeded {max_w}-warning proctoring limit ({ev_type})",
        )
    db.session.commit()

    return jsonify({
        "ok": True,
        "violation_count": int(attempt.violation_count or 0),
        "max_warnings": max_w,
        "warnings_left": max(0, max_w - int(attempt.violation_count or 0)),
        "should_auto_submit": should_auto,
        "trust_score": int(attempt.trust_score or 100),
        "server_remaining_seconds": server_remaining_seconds(quiz, attempt),
        "redirect_url": url_for("portals.quiz_result", quiz_id=quiz.id) if should_auto else None,
    })


@portals_bp.route("/student/quiz/<int:quiz_id>/result")
@login_required
def quiz_result(quiz_id):
    if current_user.role_slug not in ("student", "super_admin"):
        flash("Access restricted to Students.", "danger")
        return redirect(url_for("public.home"))
    sid = current_school_id()
    st = _resolve_portal_student(sid)
    if not st:
        flash("Admission confirmation required.", "warning")
        return redirect(url_for("portals.student_dashboard"))

    quiz = OnlineQuiz.query.filter_by(id=quiz_id, school_id=sid).first_or_404()
    # Auto-submit if expired
    ip_att = QuizAttempt.query.filter_by(school_id=sid, quiz_id=quiz.id, student_id=st.id, status="In Progress").first()
    if ip_att:
        auto_submit_if_expired(quiz, ip_att)

    attempt = get_effective_attempt(sid, quiz.id, st.id)
    if not attempt:
        abort(404)

    all_attempts = (
        QuizAttempt.query.filter(
            QuizAttempt.school_id == sid,
            QuizAttempt.quiz_id == quiz.id,
            QuizAttempt.student_id == st.id,
            QuizAttempt.status != "In Progress",
        )
        .order_by(QuizAttempt.id.desc())
        .all()
    )
    active_grant = get_active_grant(sid, quiz.id, st.id)
    show_key = bool(quiz.show_answers_after_submit) and bool(quiz.results_published)

    answers_map = attempt.answers_map
    q_order, _ = ensure_attempt_orders(quiz, attempt)
    q_by_id = {q.id: q for q in quiz.questions}
    review_rows = []
    if show_key:
        for idx, qid in enumerate(q_order, start=1):
            q = q_by_id.get(qid)
            if not q:
                continue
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
        all_attempts=all_attempts,
        active_grant=active_grant,
        show_key=show_key,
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
