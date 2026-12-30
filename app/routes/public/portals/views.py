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
    QuizAttemptGrant,
    Receipt,
    ReportCard,
    Section,
    SessionAttempt,
    Student,
    StudentParent,
    StudyMaterial,
    TestSession,
    TimetableSlot,
    TransportAssignment,
    TransportTripAlert,
    User,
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
from app.services.smart.session_service import (
    auto_submit_expired_sessions,
    build_session_lobby_state,
    build_session_result_breakdown,
    ensure_session_attempts,
    quiz_has_active_sessions,
    serialize_session_questions,
    session_remaining_seconds,
    start_or_resume_session,
    submit_session_attempt,
)

portals_bp = Blueprint("portals", __name__)


def _allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in current_app.config["ALLOWED_EXTENSIONS"]


@portals_bp.route("/student", methods=["GET", "POST"])
@portals_bp.route("/student/", methods=["GET", "POST"])
@login_required
def student_dashboard():
    if current_user.role_slug not in ("student", "super_admin"):
        flash("Access restricted to Students.", "danger")
        return redirect(url_for("public.home"))
    from sqlalchemy.orm import joinedload, selectinload
    sid = current_school_id()
    st = (
        Student.query.options(joinedload(Student.school_class), joinedload(Student.section))
        .filter_by(school_id=sid, user_id=current_user.id)
        .first()
    )
    # Self-healing link: if user has an Approved Admission whose Student is unlinked or on a dummy account, link now
    if not st and current_user.role_slug == "student":
        adm_conds = [Admission.user_id == current_user.id]
        if current_user.email:
            adm_conds.append(db.func.lower(Admission.parent_email) == current_user.email.strip().lower())
        if current_user.phone:
            ph = current_user.phone.strip()
            d10 = "".join(ch for ch in ph if ch.isdigit())[-10:]
            adm_conds.append(Admission.parent_whatsapp == ph)
            if d10:
                adm_conds.append(Admission.parent_whatsapp == d10)
                adm_conds.append(Admission.parent_whatsapp == f"+91{d10}")
        approved_adm = (
            Admission.query.filter(
                Admission.school_id == sid,
                Admission.status == "Approved",
                Admission.approved_student_id.isnot(None),
                db.or_(*adm_conds),
            )
            .order_by(Admission.id.desc())
            .first()
        )
        if approved_adm and approved_adm.approved_student_id:
            cand_st = (
                Student.query.options(joinedload(Student.school_class), joinedload(Student.section))
                .filter_by(id=approved_adm.approved_student_id, school_id=sid)
                .first()
            )
            if cand_st:
                cur_u = db.session.get(User, cand_st.user_id) if cand_st.user_id else None
                if not cur_u or (cur_u.email or "").lower().endswith("@vidyasetu.local"):
                    cand_st.user_id = current_user.id
                    approved_adm.user_id = current_user.id
                    if not current_user.full_name or current_user.full_name == current_user.username:
                        current_user.full_name = cand_st.full_name
                    db.session.commit()
                    st = cand_st
    if not st and current_user.role_slug == "super_admin":
        st = (
            Student.query.options(joinedload(Student.school_class), joinedload(Student.section))
            .filter_by(school_id=sid)
            .first()
        )

    if request.method == "POST" and st:
        from app.services.documents.upload_helper import save_verified_upload
        hw_id = request.form.get("homework_id", type=int)
        hw_obj = Homework.query.filter_by(id=hw_id, school_id=sid, class_id=st.class_id).first() if hw_id else None
        if not hw_obj:
            flash("Invalid assignment selected.", "danger")
            return redirect(url_for("portals.student_dashboard"))
        ans = request.form.get("answer_text", "").strip()
        fname, rel_path, err = save_verified_upload(
            request.files.get("attachment"),
            current_app.config["UPLOAD_FOLDER"],
            "submissions",
            prefix=f"hw{hw_id}_s{st.id}",
        )
        if err:
            flash(err, "danger")
            return redirect(url_for("portals.student_dashboard") + "#assignments")
        if not ans and not fname:
            flash("Please attach a file or enter an answer before submitting.", "warning")
            return redirect(url_for("portals.student_dashboard") + "#assignments")
        today = date.today()
        is_late = bool(hw_obj.due_date and today > hw_obj.due_date)
        existing_sub = HomeworkSubmission.query.filter_by(
            school_id=sid, homework_id=hw_id, student_id=st.id
        ).first()
        if existing_sub:
            if is_late and existing_sub.status in ("Graded", "Reviewed"):
                flash("This assignment is already graded and past its deadline.", "warning")
                return redirect(url_for("portals.student_dashboard") + "#assignments")
            if ans:
                existing_sub.answer_text = ans
            if fname:
                existing_sub.attachment_name = fname
                existing_sub.attachment_path = rel_path
            existing_sub.submitted_at = datetime.utcnow()
            existing_sub.is_late = is_late
            existing_sub.status = "Late" if is_late else "Submitted"
            db.session.commit()
            flash("Assignment resubmitted successfully!" + (" (Marked Late)" if is_late else ""), "success")
        else:
            db.session.add(HomeworkSubmission(
                school_id=sid,
                homework_id=hw_id,
                student_id=st.id,
                answer_text=ans,
                attachment_name=fname,
                attachment_path=rel_path,
                submitted_at=datetime.utcnow(),
                is_late=is_late,
                status="Late" if is_late else "Submitted",
            ))
            db.session.commit()
            flash("Assignment submitted successfully!" + (" (Marked Late)" if is_late else ""), "success")
        return redirect(url_for("portals.student_dashboard") + "#assignments")

    import time as _t
    from sqlalchemy.orm import joinedload, selectinload
    _t0 = _t.perf_counter()

    hw = (
        Homework.query.options(joinedload(Homework.subject))
        .filter_by(school_id=sid, class_id=st.class_id)
        .order_by(Homework.due_date.desc())
        .all()
        if st
        else []
    )
    materials = (
        StudyMaterial.query.options(joinedload(StudyMaterial.subject))
        .filter_by(school_id=sid, class_id=st.class_id)
        .order_by(StudyMaterial.created_at.desc())
        .all()
        if st
        else []
    )
    submissions = (
        {s.homework_id: s for s in HomeworkSubmission.query.filter_by(school_id=sid, student_id=st.id).all()}
        if st
        else {}
    )
    _t1 = _t.perf_counter()

    raw_quizzes = (
        OnlineQuiz.query.options(joinedload(OnlineQuiz.subject))
        .filter(
            OnlineQuiz.school_id == sid,
            OnlineQuiz.class_id == st.class_id,
            OnlineQuiz.is_published.is_(True),
            db.or_(OnlineQuiz.is_archived.is_(False), OnlineQuiz.is_archived.is_(None)),
            db.or_(OnlineQuiz.visibility.is_(None), OnlineQuiz.visibility != "hidden"),
        )
        .order_by(OnlineQuiz.scheduled_start.desc(), OnlineQuiz.created_at.desc())
        .all()
        if st
        else []
    )
    quiz_stats = {}
    if raw_quizzes:
        from sqlalchemy import func as _sql_func
        from app.models.smart.smart_suite import QuizQuestion
        _rq_ids = [q.id for q in raw_quizzes]
        for _qid, _cnt, _mks in (
            db.session.query(
                QuizQuestion.quiz_id,
                _sql_func.count(QuizQuestion.id),
                _sql_func.coalesce(_sql_func.sum(QuizQuestion.marks), 0.0),
            )
            .filter(QuizQuestion.quiz_id.in_(_rq_ids))
            .group_by(QuizQuestion.quiz_id)
            .all()
        ):
            quiz_stats[_qid] = {"count": int(_cnt or 0), "marks": round(float(_mks or 0.0), 2)}
    quizzes = [q for q in raw_quizzes if quiz_stats.get(q.id, {}).get("count", 0) > 0 and (not st or q.is_visible_to_student(st.id))]
    attempts = {}
    in_progress_attempts = {}
    quiz_grants = {}
    published_quiz_results = []
    if st and quizzes:
        q_ids = [q.id for q in quizzes]
        all_atts = (
            QuizAttempt.query.filter(
                QuizAttempt.school_id == sid,
                QuizAttempt.student_id == st.id,
                QuizAttempt.quiz_id.in_(q_ids),
            )
            .order_by(QuizAttempt.id.desc())
            .all()
        )
        atts_by_q = {}
        for a in all_atts:
            atts_by_q.setdefault(a.quiz_id, []).append(a)

        all_grants = (
            QuizAttemptGrant.query.filter(
                QuizAttemptGrant.school_id == sid,
                QuizAttemptGrant.student_id == st.id,
                QuizAttemptGrant.quiz_id.in_(q_ids),
                QuizAttemptGrant.is_consumed.is_(False),
            )
            .order_by(QuizAttemptGrant.id.desc())
            .all()
        )
        for gr in all_grants:
            quiz_grants.setdefault(gr.quiz_id, gr)

        for q in quizzes:
            q_atts = atts_by_q.get(q.id, [])
            ip_att = next((a for a in q_atts if a.status == "In Progress"), None)
            if ip_att and not auto_submit_if_expired(q, ip_att):
                in_progress_attempts[q.id] = ip_att
            done_atts = [a for a in q_atts if a.status in ("Submitted", "Auto-Submitted")]
            eff = max(done_atts, key=lambda a: (float(a.score or 0.0), a.id)) if done_atts else None
            if eff:
                attempts[q.id] = eff
                if getattr(q, "results_published", False):
                    published_quiz_results.append({"quiz": q, "attempt": eff})
    _t2 = _t.perf_counter()

    tt = (
        TimetableSlot.query.options(joinedload(TimetableSlot.subject), joinedload(TimetableSlot.teacher))
        .filter_by(school_id=sid, section_id=st.section_id)
        .all()
        if st
        else []
    )
    from app.models.results import ResultSession, StudentResultRecord
    from app.services.results import check_and_publish_scheduled_sessions
    _sched_cache = getattr(current_app, "_vs_sched_pub_ts", {})
    if _t.monotonic() - _sched_cache.get(sid, 0.0) > 30.0:
        check_and_publish_scheduled_sessions(sid, base_url=request.url_root.rstrip("/"))
        _sched_cache[sid] = _t.monotonic()
        current_app._vs_sched_pub_ts = _sched_cache

    official_result_records = (
        StudentResultRecord.query.options(joinedload(StudentResultRecord.session))
        .join(ResultSession, StudentResultRecord.session_id == ResultSession.id)
        .filter(
            StudentResultRecord.school_id == sid,
            StudentResultRecord.student_id == st.id,
            ResultSession.status.in_(("Published", "Locked")),
        )
        .order_by(ResultSession.published_at.desc(), ResultSession.id.desc())
        .all()
        if st
        else []
    )
    unseen_official_results = [r for r in official_result_records if r.seen_at is None]

    all_cards = (
        ReportCard.query.options(joinedload(ReportCard.exam))
        .filter_by(school_id=sid, student_id=st.id)
        .order_by(ReportCard.id.desc())
        .all()
        if st
        else []
    )
    cards = [rc for rc in all_cards if rc.exam and rc.exam.is_published]
    report_marks = {}
    if st and cards:
        exam_ids = [rc.exam_id for rc in cards]
        marks_by_exam = {}
        for mk in (
            Mark.query.options(joinedload(Mark.subject))
            .filter(Mark.school_id == sid, Mark.student_id == st.id, Mark.exam_id.in_(exam_ids))
            .all()
        ):
            marks_by_exam.setdefault(mk.exam_id, []).append(mk)
        for rc in cards:
            report_marks[rc.id] = marks_by_exam.get(rc.exam_id, [])

    books = (
        BookIssue.query.options(joinedload(BookIssue.book))
        .filter_by(school_id=sid, student_id=st.id)
        .all()
        if st
        else []
    )
    _t3 = _t.perf_counter()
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
        filters = [Admission.user_id == current_user.id]
        if current_user.email:
            filters.append(db.func.lower(Admission.parent_email) == current_user.email.strip().lower())
        if current_user.phone:
            ph = current_user.phone.strip()
            d10 = "".join(ch for ch in ph if ch.isdigit())[-10:]
            filters.append(Admission.parent_whatsapp == ph)
            if d10:
                filters.append(Admission.parent_whatsapp == d10)
                filters.append(Admission.parent_whatsapp == f"+91{d10}")
        my_admissions = (
            Admission.query.filter(
                Admission.school_id == sid,
                db.or_(*filters),
            )
            .order_by(Admission.created_at.desc())
            .all()
        )
    def _safe_st(name, fn, default):
        try:
            return fn()
        except Exception as _exc:
            current_app.logger.exception("Student dashboard widget '%s' failed for student=%s: %s", name, getattr(st, "id", None), _exc)
            try:
                db.session.rollback()
            except Exception:
                pass
            return default

    from app.services.academic.student_portal_service import (
        build_student_attendance,
        build_student_fees,
        build_student_library,
        build_student_progress_points,
    )
    att_summary = _safe_st("attendance", lambda: build_student_attendance(sid, st.id, student=st), None) if st else None
    fee_summary = _safe_st("fees", lambda: build_student_fees(sid, st.id), None) if st else None
    lib_summary = _safe_st("library", lambda: build_student_library(sid, st.id, issues=books), None) if st else None
    cert_requests = _safe_st(
        "certificates",
        lambda: CertificateRequest.query.filter_by(school_id=sid, student_id=st.id)
        .order_by(CertificateRequest.created_at.desc())
        .all(),
        [],
    ) if st else []
    progress_points = _safe_st(
        "progress_points",
        lambda: build_student_progress_points(official_result_records, published_quiz_results, cards),
        [],
    )

    # Group timetable by day with today highlighted
    day_order = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
    today_day_name = date.today().strftime("%A")
    timetable_by_day = {d: [] for d in day_order}
    for sl in tt:
        timetable_by_day.setdefault(sl.day_of_week, []).append(sl)
    timetable_days = [(d, timetable_by_day.get(d, [])) for d in day_order if timetable_by_day.get(d)]

    material_subjects = sorted({m.subject.name for m in materials if m.subject})

    _t_tpl0 = _t.perf_counter()
    from flask import make_response as _mk_resp
    _html = render_template(
        "portals/student_dashboard.html",
        student=st,
        my_admissions=my_admissions,
        homework=hw,
        materials=materials,
        material_subjects=material_subjects,
        submissions=submissions,
        quizzes=quizzes,
        quiz_stats=quiz_stats,
        attempts=attempts,
        in_progress_attempts=in_progress_attempts,
        quiz_grants=quiz_grants,
        published_quiz_results=published_quiz_results,
        timetable=tt,
        timetable_days=timetable_days,
        today_day_name=today_day_name,
        official_result_records=official_result_records,
        unseen_official_results=unseen_official_results,
        report_cards=cards,
        report_marks=report_marks,
        books=books,
        notices=notices,
        att_summary=att_summary,
        fee_summary=fee_summary,
        lib_summary=lib_summary,
        cert_requests=cert_requests,
        progress_points=progress_points,
        today_date=date.today(),
    )
    _t_end = _t.perf_counter()
    _perf = f"academics={(_t1-_t0)*1000:.0f}ms quizzes={(_t2-_t1)*1000:.0f}ms results={(_t3-_t2)*1000:.0f}ms template={(_t_end-_t_tpl0)*1000:.0f}ms total={(_t_end-_t0)*1000:.0f}ms"
    current_app.logger.info("[PERF] GET /student/ %s", _perf)
    _resp = _mk_resp(_html)
    _resp.headers["X-VidyaSetu-Perf"] = _perf
    return _resp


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

    from sqlalchemy.orm import joinedload, selectinload
    quiz = (
        OnlineQuiz.query.options(
            selectinload(OnlineQuiz.questions),
            selectinload(OnlineQuiz.sessions),
            joinedload(OnlineQuiz.subject),
            joinedload(OnlineQuiz.school_class),
        )
        .filter_by(id=quiz_id, school_id=sid, is_published=True)
        .first_or_404()
    )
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
    active_sas = SessionAttempt.query.filter_by(quiz_attempt_id=active_attempt.id).all() if active_attempt else None
    session_mode = quiz_has_active_sessions(quiz, sid, active_attempt, sas=active_sas)
    if active_attempt:
        if session_mode:
            if auto_submit_expired_sessions(quiz, active_attempt, sas=active_sas):
                db.session.commit()
                active_sas = SessionAttempt.query.filter_by(quiz_attempt_id=active_attempt.id).all()
            if active_attempt.status != "In Progress":
                active_attempt = None
                active_sas = None
        elif auto_submit_if_expired(quiz, active_attempt):
            active_attempt = None
            active_sas = None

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

    if session_mode:
        lobby_state = build_session_lobby_state(quiz, active_attempt, sas=active_sas)
        if active_attempt:
            db.session.commit()
        return render_template(
            "portals/student_quiz_session.html",
            student=st,
            quiz=quiz,
            question_count=len(quiz.questions),
            has_active_attempt=bool(active_attempt),
            active_grant=active_grant,
            attempt=active_attempt,
            lobby_state=lobby_state,
            effective_max_warnings=effective_max_warnings(quiz),
            client_ip=_client_ip(),
        )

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

    from sqlalchemy.orm import selectinload
    quiz = (
        OnlineQuiz.query.options(
            selectinload(OnlineQuiz.questions),
            selectinload(OnlineQuiz.sessions),
        )
        .filter_by(id=quiz_id, school_id=sid)
        .first()
    )
    if not quiz:
        return jsonify({"ok": False, "error": "Exam not found"}), 404

    att_q = QuizAttempt.query.filter_by(
        school_id=sid,
        quiz_id=quiz_id,
        student_id=st.id,
        status="In Progress",
    ).order_by(QuizAttempt.id.desc())
    if db.engine.dialect.name == "postgresql":
        att_q = att_q.with_for_update()
    attempt = att_q.first()
    if not attempt:
        current_app.logger.warning("save-progress: no active attempt quiz=%s student=%s", quiz_id, st.id)
        return jsonify({"ok": False, "error": "No active exam session"}), 404

    sas = SessionAttempt.query.filter_by(quiz_attempt_id=attempt.id).all()
    is_sess_mode = quiz_has_active_sessions(quiz, sid, attempt, sas=sas)
    if is_sess_mode:
        if auto_submit_expired_sessions(quiz, attempt, sas=sas):
            db.session.commit()
        if attempt.status != "In Progress":
            return jsonify({
                "ok": False,
                "expired": True,
                "redirect_url": url_for("portals.quiz_result", quiz_id=quiz.id),
                "error": "All exam sessions have expired and were auto-submitted.",
            }), 409
    elif auto_submit_if_expired(quiz, attempt):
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
    seq_map = dict(attempt.answers_seq_map)
    applied = True
    stale = False
    single_qid = payload.get("question_id")
    client_seq = payload.get("client_seq")

    if single_qid is not None:
        sk = str(single_qid)
        if sk in valid_qids:
            cleaned = dict(attempt.answers_map)
            prev_seq = int(seq_map.get(sk, 0) or 0)
            inc_seq = int(client_seq or 0)
            if inc_seq == 0 or inc_seq >= prev_seq:
                raw_ans = payload.get("answer")
                val = str(raw_ans or "").strip().upper()[:1]
                if val in ("A", "B", "C", "D"):
                    cleaned[sk] = val
                elif raw_ans == "" or raw_ans is None:
                    cleaned.pop(sk, None)
                if inc_seq > 0:
                    seq_map[sk] = inc_seq
                attempt.answers_json = json.dumps(cleaned)
                attempt.answers_seq_json = json.dumps(seq_map)
            else:
                applied = False
                stale = True
    else:
        incoming = payload.get("answers")
        incoming_seqs = payload.get("answer_seqs") if isinstance(payload.get("answer_seqs"), dict) else {}
        if isinstance(incoming, dict):
            cleaned = dict(attempt.answers_map) if is_sess_mode else {}
            for k, v in incoming.items():
                sk = str(k)
                if sk not in valid_qids:
                    continue
                inc_seq = int(incoming_seqs.get(sk, 0) or 0)
                prev_seq = int(seq_map.get(sk, 0) or 0)
                if inc_seq > 0 and inc_seq < prev_seq:
                    continue
                val = str(v or "").strip().upper()[:1]
                if val in ("A", "B", "C", "D"):
                    cleaned[sk] = val
                elif is_sess_mode and v == "":
                    cleaned.pop(sk, None)
                if inc_seq > 0:
                    seq_map[sk] = inc_seq
            attempt.answers_json = json.dumps(cleaned)
            if seq_map:
                attempt.answers_seq_json = json.dumps(seq_map)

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

    sess_expired = False
    session_answered_count = None
    ans_map_now = attempt.answers_map
    if is_sess_mode:
        req_sid = payload.get("session_id")
        sa_row = next((x for x in sas if x.session_id == req_sid), None) if req_sid else None
        ts_row = next((s for s in (quiz.sessions or []) if s.id == req_sid), None) if req_sid else None
        if sa_row and ts_row:
            rem = session_remaining_seconds(quiz, attempt, sa_row, ts_row)
            sess_expired = (sa_row.status in ("Submitted", "Auto-Submitted"))
            first_sid = quiz.sessions[0].id if quiz.sessions else None
            sess_qids = [
                str(q.id)
                for q in quiz.questions
                if q.session_id == req_sid or (q.session_id is None and req_sid == first_sid)
            ]
            session_answered_count = sum(
                1 for qid_s in sess_qids if (ans_map_now.get(qid_s) or "").strip().upper() in ("A", "B", "C", "D")
            )
        else:
            rem = server_remaining_seconds(quiz, attempt)
    else:
        rem = server_remaining_seconds(quiz, attempt)
    return jsonify({
        "ok": True,
        "question_id": single_qid,
        "client_seq": client_seq,
        "applied": applied,
        "stale": stale,
        "saved_count": len(ans_map_now),
        "session_answered_count": session_answered_count,
        "server_remaining_seconds": rem,
        "session_expired": sess_expired,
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

    is_sess_mode = quiz_has_active_sessions(quiz, sid, attempt)
    if is_sess_mode:
        if auto_submit_expired_sessions(quiz, attempt):
            db.session.commit()
        if attempt.status != "In Progress":
            return jsonify({
                "ok": False,
                "expired": True,
                "redirect_url": url_for("portals.quiz_result", quiz_id=quiz.id),
                "error": "Exam timer expired.",
            }), 409
    elif auto_submit_if_expired(quiz, attempt):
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
    if is_sess_mode:
        req_sid = payload.get("session_id")
        if req_sid:
            sa_row = SessionAttempt.query.filter_by(quiz_attempt_id=attempt.id, session_id=req_sid).first()
            if sa_row:
                sa_row.violation_count = int(sa_row.violation_count or 0) + 1
    max_w = effective_max_warnings(quiz)
    should_auto = bool(int(attempt.violation_count or 0) >= max_w)
    if should_auto:
        if is_sess_mode:
            for s in (quiz.sessions or []):
                sa_row = SessionAttempt.query.filter_by(quiz_attempt_id=attempt.id, session_id=s.id).first()
                if not sa_row or sa_row.status not in ("Submitted", "Auto-Submitted"):
                    submit_session_attempt(
                        quiz, attempt, s.id,
                        auto_submitted=True,
                        auto_reason=f"Exceeded {max_w}-warning proctoring limit ({ev_type})",
                    )
        else:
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




@portals_bp.route("/student/quiz/<int:quiz_id>/session/<int:session_id>/start", methods=["POST"])
@login_required
def quiz_start_test_session(quiz_id, session_id):
    if current_user.role_slug not in ("student", "super_admin"):
        return jsonify({"ok": False, "error": "Unauthorized"}), 403
    sid = current_school_id()
    st = _resolve_portal_student(sid)
    if not st:
        return jsonify({"ok": False, "error": "Student not enrolled"}), 403
    from sqlalchemy.orm import selectinload
    quiz = (
        OnlineQuiz.query.options(
            selectinload(OnlineQuiz.questions),
            selectinload(OnlineQuiz.sessions),
        )
        .filter_by(id=quiz_id, school_id=sid, is_published=True)
        .first()
    )
    if not quiz:
        return jsonify({"ok": False, "error": "Exam not found"}), 404
    if current_user.role_slug == "student" and quiz.class_id != st.class_id:
        return jsonify({"ok": False, "error": "This exam is scheduled for a different class."}), 403

    payload = request.get_json(silent=True) or {}
    fp = (payload.get("device_fingerprint") or "").strip()[:64]
    req_ip = _client_ip()
    req_ua = (request.headers.get("User-Agent") or "")[:255]

    attempt = (
        QuizAttempt.query.filter_by(
            school_id=sid, quiz_id=quiz.id, student_id=st.id, status="In Progress"
        )
        .order_by(QuizAttempt.id.desc())
        .first()
    )
    sas = SessionAttempt.query.filter_by(quiz_attempt_id=attempt.id).all() if attempt else None
    if not quiz_has_active_sessions(quiz, sid, attempt, sas=sas):
        return jsonify({"ok": False, "error": "Sessions are not enabled for this exam."}), 400

    now = datetime.utcnow()
    total_sec = sum(max(60, int((s.duration_minutes or 15) * 60)) for s in (quiz.sessions or []))
    total_break_sec = max(0, len(quiz.sessions or []) - 1) * int(getattr(quiz, "break_minutes", 0) or 0) * 60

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
            ends_at=now + timedelta(seconds=total_sec + total_break_sec),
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
        ensure_session_attempts(quiz, attempt)
    else:
        if payload.get("is_resume"):
            attempt.refresh_events_count = int(attempt.refresh_events_count or 0) + 1
            record_proctor_event(attempt, "session_resume", f"Resumed session #{session_id}", count_as_violation=False)

    sas = ensure_session_attempts(quiz, attempt, sas=sas)
    ok, err, sa = start_or_resume_session(quiz, attempt, session_id, sas=sas)
    if not ok:
        db.session.commit()
        return jsonify({
            "ok": False,
            "error": err,
            "all_done": (attempt.status != "In Progress"),
            "redirect_url": url_for("portals.quiz_result", quiz_id=quiz.id) if attempt.status != "In Progress" else None,
            "lobby_state": build_session_lobby_state(quiz, attempt, sas=sas),
        }), 409

    if not attempt.session_token or payload.get("rotate_token", True):
        attempt.session_token = secrets.token_hex(16)
    attempt.client_ip = req_ip
    attempt.user_agent = req_ua
    if fp:
        attempt.device_fingerprint = fp

    ts = next((s for s in (quiz.sessions or []) if s.id == session_id), None)
    questions_payload = serialize_session_questions(quiz, attempt, session_id)
    rem = session_remaining_seconds(quiz, attempt, sa, ts)
    lobby_state = build_session_lobby_state(quiz, attempt, sas=sas)
    attempt.recalculate_trust_score()
    db.session.commit()

    return jsonify({
        "ok": True,
        "attempt_id": attempt.id,
        "session_id": session_id,
        "session_info": {
            "id": ts.id,
            "name": ts.name,
            "duration_minutes": ts.duration_minutes,
            "marks_per_question": float(ts.marks_per_question or 1.0),
            "negative_marks": float(ts.negative_marks or 0.0),
            "instructions": ts.instructions or "",
        },
        "remaining_seconds": rem,
        "session_started_at": sa.started_at.isoformat() + "Z" if sa.started_at else None,
        "session_ends_at": sa.ends_at.isoformat() + "Z" if sa.ends_at else None,
        "session_token": attempt.session_token,
        "trust_score": int(attempt.trust_score or 100),
        "violation_count": int(attempt.violation_count or 0),
        "max_warnings": effective_max_warnings(quiz),
        "saved_answers": attempt.answers_map,
        "answers_seq": attempt.answers_seq_map,
        "marked_review": attempt.marked_review_list,
        "questions": questions_payload,
        "lobby_state": lobby_state,
    })


@portals_bp.route("/student/quiz/<int:quiz_id>/session/<int:session_id>/submit", methods=["POST"])
@login_required
def quiz_submit_test_session(quiz_id, session_id):
    if current_user.role_slug not in ("student", "super_admin"):
        return jsonify({"ok": False, "error": "Unauthorized"}), 403
    sid = current_school_id()
    st = _resolve_portal_student(sid)
    if not st:
        return jsonify({"ok": False, "error": "Student not enrolled"}), 403
    from sqlalchemy.orm import selectinload
    quiz = (
        OnlineQuiz.query.options(
            selectinload(OnlineQuiz.questions),
            selectinload(OnlineQuiz.sessions),
        )
        .filter_by(id=quiz_id, school_id=sid)
        .first()
    )
    if not quiz:
        return jsonify({"ok": False, "error": "Exam not found"}), 404

    att_q = QuizAttempt.query.filter_by(
        school_id=sid, quiz_id=quiz.id, student_id=st.id, status="In Progress"
    ).order_by(QuizAttempt.id.desc())
    if db.engine.dialect.name == "postgresql":
        att_q = att_q.with_for_update()
    attempt = att_q.first()
    if not attempt:
        return jsonify({
            "ok": True,
            "all_done": True,
            "redirect_url": url_for("portals.quiz_result", quiz_id=quiz.id),
        })

    payload = request.get_json(silent=True) or {}
    req_token = (payload.get("session_token") or "").strip()
    if attempt.session_token and req_token and req_token != attempt.session_token:
        return jsonify({"ok": False, "session_invalid": True, "error": "Session opened on another tab/device."}), 409

    answers = payload.get("answers") if isinstance(payload.get("answers"), dict) else None
    auto_sub = bool(payload.get("auto_submitted"))
    auto_reason = (payload.get("auto_submit_reason") or "").strip()[:120]

    sas = SessionAttempt.query.filter_by(quiz_attempt_id=attempt.id).all()
    sa, all_done = submit_session_attempt(
        quiz, attempt, session_id,
        override_answers=answers,
        auto_submitted=auto_sub,
        auto_reason=auto_reason,
        sas=sas,
    )
    if not sa:
        return jsonify({"ok": False, "error": "Session not found."}), 404

    lobby_state = build_session_lobby_state(quiz, attempt, sas=sas)
    db.session.commit()
    return jsonify({
        "ok": True,
        "session_id": session_id,
        "session_status": sa.status,
        "session_answered_count": int((sa.correct_count or 0) + (sa.wrong_count or 0)),
        "all_done": all_done,
        "lobby_state": lobby_state,
        "redirect_url": url_for("portals.quiz_result", quiz_id=quiz.id) if all_done else None,
    })


@portals_bp.route("/student/quiz/<int:quiz_id>/session-state", methods=["GET"])
@login_required
def quiz_session_state(quiz_id):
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
            school_id=sid, quiz_id=quiz.id, student_id=st.id, status="In Progress"
        )
        .order_by(QuizAttempt.id.desc())
        .first()
    )
    if attempt and auto_submit_expired_sessions(quiz, attempt):
        db.session.commit()
    all_done = bool(attempt is None or attempt.status != "In Progress")
    return jsonify({
        "ok": True,
        "all_done": all_done,
        "lobby_state": build_session_lobby_state(quiz, attempt),
        "redirect_url": url_for("portals.quiz_result", quiz_id=quiz.id) if all_done and get_effective_attempt(sid, quiz.id, st.id) else None,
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
        if quiz_has_active_sessions(quiz, sid, ip_att):
            if auto_submit_expired_sessions(quiz, ip_att):
                db.session.commit()
        else:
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
        session_breakdown=build_session_result_breakdown(quiz, attempt),
    )


@portals_bp.route("/teacher")
@portals_bp.route("/teacher/")
@login_required
def teacher_dashboard():
    import calendar as _cal
    from app.core.runtime.toggles import get_feature_toggles
    from app.models import AttendanceStaff, LeaveRequest, Staff
    if current_user.role_slug not in ("teacher", "school_admin", "vice_principal", "super_admin"):
        flash("Access restricted to Teachers.", "danger")
        return redirect(url_for("public.home"))
    sid = current_school_id()
    sections = Section.query.filter_by(school_id=sid, class_teacher_id=current_user.id, is_archived=False).all()
    if not sections:
        sections = Section.query.filter_by(school_id=sid, is_archived=False).limit(2).all()
    section_ids = [s.id for s in sections]
    students = Student.query.filter(Student.school_id == sid, Student.section_id.in_(section_ids)).all() if section_ids else []
    tt = TimetableSlot.query.filter_by(school_id=sid, teacher_id=current_user.id).all()
    hw = Homework.query.filter_by(school_id=sid).order_by(Homework.due_date.desc()).limit(8).all()

    staff_rec = Staff.query.filter_by(school_id=sid, user_id=current_user.id).first()
    today = date.today()
    yr, mo = today.year, today.month
    days_in_mo = _cal.monthrange(yr, mo)[1]
    my_att_rows = (
        AttendanceStaff.query.filter(
            AttendanceStaff.school_id == sid,
            AttendanceStaff.staff_id == staff_rec.id,
            AttendanceStaff.attendance_date >= date(yr, mo, 1),
            AttendanceStaff.attendance_date <= date(yr, mo, days_in_mo),
        ).all()
        if staff_rec else []
    )
    today_checkin = AttendanceStaff.query.filter_by(school_id=sid, staff_id=staff_rec.id, attendance_date=today).first() if staff_rec else None
    present_cnt = sum(1 for r in my_att_rows if r.status in ("Present", "Late"))
    late_cnt = sum(1 for r in my_att_rows if r.status == "Late")
    att_pct = round(present_cnt / len(my_att_rows) * 100, 1) if my_att_rows else 100.0
    status_by_day = {r.attendance_date.day: r.status for r in my_att_rows}
    cal_weeks = []
    for wk in _cal.Calendar(firstweekday=0).monthdayscalendar(yr, mo):
        cal_weeks.append([{"day": d, "status": status_by_day.get(d, ""), "is_today": d == today.day} for d in wk])

    my_leaves = (
        LeaveRequest.query.filter_by(school_id=sid, applicant_type="staff", staff_id=staff_rec.id)
        .order_by(LeaveRequest.created_at.desc())
        .limit(12)
        .all()
        if staff_rec else []
    )
    approved_days = sum(max(1, (lv.to_date - lv.from_date).days + 1) for lv in my_leaves if lv.status == "Approved")
    leave_balance = max(0, 12 - approved_days)
    toggles = get_feature_toggles(sid)

    return render_template(
        "portals/teacher_dashboard.html",
        sections=sections,
        students=students,
        timetable=tt,
        homework=hw,
        staff_rec=staff_rec,
        today_checkin=today_checkin,
        my_att_pct=att_pct,
        my_att_present=present_cnt,
        my_att_late=late_cnt,
        my_att_total=len(my_att_rows),
        cal_month_label=today.strftime("%B %Y"),
        cal_weeks=cal_weeks,
        my_leaves=my_leaves,
        leave_balance=leave_balance,
        toggles=toggles,
    )


# ==============================================================================
# End-to-End Student Portal & In-App Notification Routes (Strictly IDOR-Safe)
# ==============================================================================

@portals_bp.route("/notifications")
@login_required
def notifications_list():
    from app.models import InAppNotification
    from app.core.security.decorators import ADMIN_ROLES
    flt = request.args.get("filter", "all")
    q = InAppNotification.query.filter_by(user_id=current_user.id)
    if flt == "unread":
        q = q.filter_by(is_read=False)
    items = q.order_by(InAppNotification.created_at.desc()).limit(100).all()
    unread_count = InAppNotification.query.filter_by(user_id=current_user.id, is_read=False).count()
    use_admin = current_user.role_slug in ADMIN_ROLES and bool(session.get("privileged_verified"))
    base_tpl = "base_admin.html" if use_admin else "base_portal.html"
    back_url = url_for("dashboard.index") if use_admin else url_for("portals.student_dashboard")
    return render_template(
        "portals/notifications.html",
        base_tpl=base_tpl,
        notifications=items,
        unread_count=unread_count,
        flt=flt,
        back_url=back_url,
    )


@portals_bp.route("/notifications/<int:notif_id>/read", methods=["POST"])
@login_required
def notification_mark_read(notif_id):
    from app.models import InAppNotification
    n = InAppNotification.query.filter_by(id=notif_id, user_id=current_user.id).first_or_404()
    n.is_read = True
    n.read_at = datetime.utcnow()
    db.session.commit()
    return redirect(request.referrer or url_for("portals.notifications_list"))


@portals_bp.route("/notifications/read-all", methods=["POST"])
@login_required
def notifications_read_all():
    from app.models import InAppNotification
    InAppNotification.query.filter_by(user_id=current_user.id, is_read=False).update(
        {"is_read": True, "read_at": datetime.utcnow()}, synchronize_session=False
    )
    db.session.commit()
    flash("All notifications marked as read.", "success")
    return redirect(url_for("portals.notifications_list"))


@portals_bp.route("/student/id-card")
@login_required
def student_id_card():
    sid = current_school_id()
    st = _resolve_portal_student(sid)
    if not st:
        flash("Student profile not linked yet.", "warning")
        return redirect(url_for("portals.student_dashboard"))
    import base64
    import io
    import qrcode
    qr_payload = f"VIDYASETU|ID|{st.admission_no}|ROLL:{st.roll_number}|{st.full_name}"
    img = qrcode.make(qr_payload)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    qr_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return render_template("portals/student_id_card.html", student=st, qr_b64=qr_b64)


@portals_bp.route("/student/id-card/pdf")
@login_required
def student_id_card_pdf():
    from app.services.documents.pdf_service import generate_student_id_card_pdf
    sid = current_school_id()
    st = _resolve_portal_student(sid)
    if not st:
        abort(404)
    buf = generate_student_id_card_pdf(g.school, st)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=f"ID_Card_{st.roll_number or st.id}.pdf")


@portals_bp.route("/student/certificates/request", methods=["POST"])
@login_required
def student_request_certificate():
    sid = current_school_id()
    st = _resolve_portal_student(sid)
    if not st:
        flash("Student profile not linked.", "danger")
        return redirect(url_for("portals.student_dashboard"))
    cert_type = request.form.get("cert_type", "Bonafide Certificate").strip()
    reason = request.form.get("reason", "").strip()
    if cert_type not in ("Bonafide Certificate", "Transfer Certificate (TC)", "Leaving Certificate (LC)", "Character Certificate"):
        cert_type = "Bonafide Certificate"
    db.session.add(CertificateRequest(
        school_id=sid,
        student_id=st.id,
        requested_by_user_id=current_user.id,
        cert_type=cert_type,
        reason=reason[:255],
        status="Pending",
    ))
    db.session.commit()
    flash(f"{cert_type} request submitted! Track approval status below.", "success")
    return redirect(url_for("portals.student_dashboard") + "#certificates")


@portals_bp.route("/student/certificates/<int:req_id>/pdf")
@login_required
def student_certificate_pdf(req_id):
    from app.services.documents.pdf_service import generate_certificate_pdf
    sid = current_school_id()
    st = _resolve_portal_student(sid)
    if not st:
        abort(403)
    # Strictly IDOR-proof: student can only download own approved certificate
    cr = CertificateRequest.query.filter_by(id=req_id, school_id=sid, student_id=st.id).first_or_404()
    if cr.status != "Approved" or not cr.certificate_no:
        flash("Certificate PDF will unlock once approved by the college office.", "warning")
        return redirect(url_for("portals.student_dashboard") + "#certificates")
    cert = Certificate.query.filter_by(school_id=sid, serial_no=cr.certificate_no, student_id=st.id).first_or_404()
    buf = generate_certificate_pdf(g.school, cert)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=f"{cert.serial_no}.pdf")


@portals_bp.route("/verify/certificate/<token>")
def verify_certificate_public(token):
    cert = Certificate.query.filter_by(verify_token=token).first()
    if not cert:
        cert = Certificate.query.filter_by(serial_no=token).first()
    return render_template("public/verify_certificate.html", cert=cert, token=token)


@portals_bp.route("/student/materials/<int:mat_id>/download")
@login_required
def student_download_material(mat_id):
    sid = current_school_id()
    st = _resolve_portal_student(sid)
    if not st:
        abort(403)
    mat = StudyMaterial.query.filter_by(id=mat_id, school_id=sid, class_id=st.class_id).first_or_404()
    mat.downloads_count = (mat.downloads_count or 0) + 1
    db.session.commit()
    rel = mat.file_path or (os.path.join("materials", mat.file_name) if mat.file_name else "")
    full = os.path.join(current_app.config["UPLOAD_FOLDER"], rel) if rel else ""
    if full and os.path.isfile(full):
        return send_file(full, as_attachment=True, download_name=mat.file_name or os.path.basename(full))
    if mat.resource_url:
        return redirect(mat.resource_url)
    flash("Material file is not attached yet.", "warning")
    return redirect(url_for("portals.student_dashboard") + "#materials")


@portals_bp.route("/student/homework/<int:hw_id>/download")
@login_required
def student_download_homework(hw_id):
    sid = current_school_id()
    st = _resolve_portal_student(sid)
    if not st:
        abort(403)
    hw = Homework.query.filter_by(id=hw_id, school_id=sid, class_id=st.class_id).first_or_404()
    full = os.path.join(current_app.config["UPLOAD_FOLDER"], hw.attachment_path) if hw.attachment_path else ""
    if full and os.path.isfile(full):
        return send_file(full, as_attachment=True, download_name=os.path.basename(full))
    if hw.attachment_url:
        return redirect(hw.attachment_url)
    flash("No attachment on this assignment.", "info")
    return redirect(url_for("portals.student_dashboard") + "#assignments")


@portals_bp.route("/student/fees/<int:invoice_id>/pay", methods=["POST"])
@login_required
def student_pay_fee_upi(invoice_id):
    from app.models import UPIPaymentOrder
    from app.services.billing.upi_gateway import UPIGatewayOfflineError, create_upi_order
    sid = current_school_id()
    st = _resolve_portal_student(sid)
    if not st:
        abort(403)
    inv = Invoice.query.filter_by(id=invoice_id, school_id=sid, student_id=st.id).first_or_404()
    if inv.balance_due <= 0:
        flash("This invoice is already paid.", "info")
        return redirect(url_for("portals.student_dashboard") + "#fees")

    raw_amt = request.form.get("custom_amount", type=float)
    pay_amount = round(inv.balance_due, 2)
    if raw_amt is not None:
        if raw_amt < 1 or round(raw_amt, 2) > round(inv.balance_due, 2):
            flash(f"Please enter a valid installment/partial amount between ₹1 and ₹{inv.balance_due:,.2f}.", "danger")
            return redirect(url_for("portals.student_dashboard") + "#fees")
        pay_amount = round(raw_amt, 2)

    # Duplicate-order protection: reuse active Pending UPI order created within last 60s for same invoice & amount
    now_utc = datetime.utcnow()
    recent_order = (
        UPIPaymentOrder.query.filter(
            UPIPaymentOrder.school_id == sid,
            UPIPaymentOrder.invoice_id == inv.id,
            UPIPaymentOrder.status == "Pending",
            UPIPaymentOrder.created_at >= now_utc - timedelta(seconds=60),
        )
        .order_by(UPIPaymentOrder.id.desc())
        .first()
    )
    if recent_order and (not recent_order.expires_at or recent_order.expires_at > now_utc) and abs(float(recent_order.amount or 0) - pay_amount) <= 1.0:
        session["active_upi_order_ref"] = recent_order.order_ref
        session["verified_fee_student_id"] = st.id
        return redirect(url_for("public.upi_checkout", order_ref=recent_order.order_ref))

    try:
        order = create_upi_order(
            g.school,
            inv,
            redirect_url=url_for("portals.student_dashboard", _external=True) + "#fees",
            custom_amount=pay_amount if pay_amount < round(inv.balance_due, 2) else None,
        )
    except UPIGatewayOfflineError as exc:
        return render_template(
            "public/upi_offline.html",
            reason=str(exc),
            retry_url=url_for("portals.student_dashboard") + "#fees",
            back_url=url_for("portals.student_dashboard") + "#fees",
        ), 503
    session["active_upi_order_ref"] = order.order_ref
    session["verified_fee_student_id"] = st.id
    return redirect(url_for("public.upi_checkout", order_ref=order.order_ref))


@portals_bp.route("/student/fees/receipt/<int:receipt_id>/pdf")
@login_required
def student_fee_receipt_pdf(receipt_id):
    from app.services.documents.pdf_service import generate_fee_receipt_pdf
    sid = current_school_id()
    st = _resolve_portal_student(sid)
    if not st:
        abort(403)
    # Strictly IDOR-proof
    from app.services.billing.payments import is_receipt_verified
    rec = Receipt.query.filter_by(id=receipt_id, school_id=sid, student_id=st.id).first_or_404()
    if not is_receipt_verified(rec):
        flash("Receipt PDF is only available after verified payment confirmation.", "danger")
        return redirect(url_for("portals.student_dashboard") + "#fees")
    buf = generate_fee_receipt_pdf(g.school, rec)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=f"{rec.receipt_no}.pdf")


@portals_bp.route("/student/library/reserve/<int:book_id>", methods=["POST"])
@login_required
def student_reserve_book(book_id):
    from app.models import Book, BookReservation
    sid = current_school_id()
    st = _resolve_portal_student(sid)
    if not st:
        abort(403)
    book = Book.query.filter_by(id=book_id, school_id=sid).first_or_404()
    existing = BookReservation.query.filter_by(
        school_id=sid, book_id=book.id, student_id=st.id, status="Active"
    ).first()
    if existing:
        flash(f"You already reserved '{book.title}'.", "info")
    else:
        db.session.add(BookReservation(school_id=sid, book_id=book.id, student_id=st.id, status="Active"))
        db.session.commit()
        flash(f"Reserved '{book.title}'. You'll be notified when a copy returns.", "success")
    return redirect(url_for("portals.student_dashboard") + "#library")


# ==============================================================================
# Student Rotating QR Attendance + Teacher Self Check-In & Leave Apply
# ==============================================================================

@portals_bp.route("/student/attendance/qr-scan", methods=["POST"])
@login_required
def student_qr_attendance_scan():
    from app.core.runtime.toggles import get_feature_toggles
    from app.models import AttendanceQRSession, AttendanceStudent, PeriodAttendance
    from app.services.academic.attendance_service import log_attendance_audit, sync_daily_from_period

    if current_user.role_slug != "student":
        flash("Only students can scan class QR attendance.", "warning")
        return redirect(url_for("portals.student_dashboard") + "#attendance")

    sid = current_school_id()
    toggles = get_feature_toggles(sid)
    if not toggles.get("enable_qr_student_attendance", True):
        flash("QR Attendance is currently turned OFF by college admin.", "warning")
        return redirect(url_for("portals.student_dashboard") + "#attendance")

    student = Student.query.filter_by(school_id=sid, user_id=current_user.id).first_or_404()
    token = (request.form.get("qr_token") or "").strip().upper()
    loc_note = (request.form.get("location_note") or "").strip()

    sess = AttendanceQRSession.query.filter_by(school_id=sid, session_type="student", token=token, is_active=True).first()
    if not sess:
        flash("Invalid QR code token. Please scan the live classroom QR code.", "danger")
        return redirect(url_for("portals.student_dashboard") + "#attendance")
    if sess.expires_at <= datetime.utcnow():
        flash("This QR code has expired. Ask your faculty to rotate a fresh QR.", "danger")
        return redirect(url_for("portals.student_dashboard") + "#attendance")
    if sess.section_id and sess.section_id != student.section_id:
        flash("This QR code belongs to a different class section.", "danger")
        return redirect(url_for("portals.student_dashboard") + "#attendance")
    if sess.require_location and not loc_note:
        flash("Campus location verification is enabled. Please allow location and try again.", "warning")
        return redirect(url_for("portals.student_dashboard") + "#attendance")

    # Anti-proxy: one scan per student per period/day
    if sess.period_no > 0:
        existing = PeriodAttendance.query.filter_by(student_id=student.id, attendance_date=sess.session_date, period_no=sess.period_no).first()
        if existing:
            flash("Already marked for this period (anti-proxy: one scan per student per period).", "info")
            return redirect(url_for("portals.student_dashboard") + "#attendance")
        db.session.add(
            PeriodAttendance(
                school_id=sid,
                student_id=student.id,
                class_id=student.class_id,
                section_id=student.section_id,
                subject_id=sess.subject_id,
                attendance_date=sess.session_date,
                period_no=sess.period_no,
                status="Present",
                marked_by=current_user.id,
                source="QR",
                remarks=f"QR {sess.token}" + (f" · {loc_note}" if loc_note else ""),
            )
        )
        db.session.flush()
        sync_daily_from_period(sid, student, sess.session_date, marked_by=current_user.id, subject_id=sess.subject_id, source="QR")
    else:
        existing = AttendanceStudent.query.filter_by(student_id=student.id, attendance_date=sess.session_date).first()
        if existing:
            flash("Already marked Present today (anti-proxy: one scan per student).", "info")
            return redirect(url_for("portals.student_dashboard") + "#attendance")
        db.session.add(
            AttendanceStudent(
                school_id=sid,
                student_id=student.id,
                class_id=student.class_id,
                section_id=student.section_id,
                subject_id=sess.subject_id,
                attendance_date=sess.session_date,
                status="Present",
                marked_by=current_user.id,
                source="QR",
                remarks=f"QR {sess.token}" + (f" · {loc_note}" if loc_note else ""),
            )
        )

    log_attendance_audit(sid, "student", student.id, student.full_name, sess.session_date, "Unmarked", "Present", f"QR Scan ({sess.token})", current_user, period_no=sess.period_no)
    db.session.commit()
    flash("Attendance marked Present via live QR code!", "success")
    return redirect(url_for("portals.student_dashboard") + "#attendance")


@portals_bp.route("/teacher/check-in", methods=["POST"])
@login_required
def teacher_self_checkin():
    from app.core.runtime.toggles import get_feature_toggles
    from app.models import AttendanceQRSession, AttendanceStaff, Staff
    from app.services.academic.attendance_service import log_attendance_audit

    if current_user.role_slug not in ("teacher", "school_admin", "vice_principal", "super_admin"):
        flash("Access restricted to faculty.", "danger")
        return redirect(url_for("public.home"))

    sid = current_school_id()
    toggles = get_feature_toggles(sid)
    if not toggles.get("enable_teacher_self_checkin", True):
        flash("Teacher Self Check-In is currently turned OFF in Admin Settings.", "warning")
        return redirect(url_for("portals.teacher_dashboard"))

    staff = Staff.query.filter_by(school_id=sid, user_id=current_user.id).first()
    if not staff:
        flash("No linked Staff profile found for your account. Ask Admin to link your Staff record.", "warning")
        return redirect(url_for("portals.teacher_dashboard"))

    qr_token = (request.form.get("qr_token") or "").strip().upper()
    loc_note = (request.form.get("location_note") or "").strip()
    if toggles.get("teacher_checkin_location_check", False) and not loc_note:
        flash("Location verification is required for Teacher Check-In.", "warning")
        return redirect(url_for("portals.teacher_dashboard"))

    source = "Self-CheckIn"
    if qr_token:
        sess = AttendanceQRSession.query.filter_by(school_id=sid, session_type="staff", token=qr_token, is_active=True).first()
        if not sess or sess.expires_at <= datetime.utcnow():
            flash("Invalid or expired Staff Check-In QR token.", "danger")
            return redirect(url_for("portals.teacher_dashboard"))
        source = "QR"

    ist_now = datetime.utcnow() + timedelta(hours=5, minutes=30)
    today = ist_now.date()
    ts_str = ist_now.strftime("%H:%M IST")
    status_val = "Late" if (ist_now.hour > 9 or (ist_now.hour == 9 and ist_now.minute > 15)) else "Present"

    rec = AttendanceStaff.query.filter_by(staff_id=staff.id, attendance_date=today).first()
    if rec:
        flash(f"Already checked in today as {rec.status} at {rec.check_in_time or ts_str}.", "info")
        return redirect(url_for("portals.teacher_dashboard"))

    db.session.add(
        AttendanceStaff(
            school_id=sid,
            staff_id=staff.id,
            attendance_date=today,
            status=status_val,
            check_in_time=ts_str,
            source=source,
            location_note=loc_note[:120],
            marked_by=current_user.id,
        )
    )
    log_attendance_audit(sid, "staff", staff.id, staff.full_name, today, "Unmarked", status_val, f"{source} at {ts_str}", current_user)
    db.session.commit()
    flash(f"Checked in as {status_val} at {ts_str} ({source}).", "success")
    return redirect(url_for("portals.teacher_dashboard"))


@portals_bp.route("/teacher/leave/apply", methods=["POST"])
@login_required
def teacher_leave_apply():
    from app.models import LeaveRequest, Role, Staff, User
    from app.services.messaging.notification_service import notify_user

    if current_user.role_slug not in ("teacher", "school_admin", "vice_principal", "super_admin"):
        flash("Access restricted to faculty.", "danger")
        return redirect(url_for("public.home"))

    sid = current_school_id()
    staff = Staff.query.filter_by(school_id=sid, user_id=current_user.id).first()
    if not staff:
        flash("No linked Staff profile found for leave submission.", "warning")
        return redirect(url_for("portals.teacher_dashboard"))

    try:
        from_d = datetime.strptime(request.form.get("from_date", ""), "%Y-%m-%d").date()
        to_d = datetime.strptime(request.form.get("to_date", ""), "%Y-%m-%d").date()
    except Exception:
        flash("Please provide valid From and To dates.", "danger")
        return redirect(url_for("portals.teacher_dashboard"))

    reason = (request.form.get("reason") or "").strip()
    if not reason or to_d < from_d:
        flash("Enter a valid date range and reason for leave.", "warning")
        return redirect(url_for("portals.teacher_dashboard"))

    lv = LeaveRequest(
        school_id=sid,
        applicant_type="staff",
        staff_id=staff.id,
        applied_by_user_id=current_user.id,
        from_date=from_d,
        to_date=to_d,
        reason=reason,
        status="Pending",
    )
    db.session.add(lv)
    db.session.commit()

    # Notify admins
    adm_roles = [r.id for r in Role.query.filter(Role.slug.in_(["school_admin", "vice_principal", "super_admin"])).all()]
    for adm in User.query.filter(User.school_id == sid, User.role_id.in_(adm_roles), User.is_active == True).limit(5).all():  # noqa: E712
        notify_user(
            sid, adm.id, "leave_request",
            f"Teacher Leave Request: {staff.full_name}",
            f"{staff.full_name} requested leave ({from_d.strftime('%d %b')} to {to_d.strftime('%d %b')}): {reason[:100]}",
            "/admin/attendance/teachers",
        )
    flash("Leave application submitted for Admin approval.", "success")
    return redirect(url_for("portals.teacher_dashboard"))


@portals_bp.route("/student/attendance")
@portals_bp.route("/student/fees")
@portals_bp.route("/student/timetable")
@portals_bp.route("/student/homework")
@portals_bp.route("/student/assignments")
@portals_bp.route("/student/materials")
@portals_bp.route("/student/study-materials")
@portals_bp.route("/student/library")
@portals_bp.route("/student/certificates")
@portals_bp.route("/student/exams")
@portals_bp.route("/student/notices")
@login_required
def student_tab_redirect():
    seg = request.path.rstrip("/").rsplit("/", 1)[-1].lower()
    tab_map = {
        "attendance": "attendance",
        "fees": "fees",
        "timetable": "timetable",
        "homework": "homework",
        "assignments": "homework",
        "materials": "materials",
        "study-materials": "materials",
        "library": "library",
        "certificates": "certificates",
        "exams": "exams",
        "notices": "notices",
    }
    return redirect(url_for("portals.student_dashboard") + "#" + tab_map.get(seg, "overview"))
