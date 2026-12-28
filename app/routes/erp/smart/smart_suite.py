import csv
import io
import json
import os
from datetime import date, datetime, timedelta
from flask import Blueprint, jsonify, Response, current_app, flash, g, redirect, render_template, request, send_file, url_for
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
    QuizAdminAuditLog,
    QuizAttempt,
    QuizAttemptGrant,
    QuizQuestion,
    Route,
    SchoolClass,
    Section,
    SessionAttempt,
    Student,
    StudyMaterial,
    Subject,
    TestSession,
    TransportAssignment,
    TransportTripAlert,
)
from app.services.system.audit_service import log_audit
from app.services.messaging.channels import send_whatsapp, send_whatsapp_with_fallback
from app.services.documents.pdf_service import generate_activity_receipt_pdf, generate_certificate_pdf
from app.services.smart.quiz_service import (
    auto_submit_if_expired,
    ensure_attempt_orders,
    get_active_grant,
    log_quiz_admin_action,
    score_and_finalize_attempt,
    server_remaining_seconds,
)
from app.services.smart.session_service import (
    auto_submit_expired_sessions,
    build_session_analytics,
    is_global_sessions_enabled,
    quiz_has_active_sessions,
    validate_quiz_sessions_for_publish,
)

smart_bp = Blueprint("smart", __name__, url_prefix="/admin/smart")


def _allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in current_app.config["ALLOWED_EXTENSIONS"]


def _parse_qr_code_candidates(raw_code: str):
    """Extract clean roll/admission/employee candidates from VidyaSetu ID QR or raw codes."""
    raw = (raw_code or "").strip()
    cands = []
    if not raw:
        return cands
    cands.append(raw)
    if raw.upper().startswith("VIDYASETU|ID|"):
        parts = raw.split("|")
        if len(parts) >= 3 and parts[2].strip():
            cands.append(parts[2].strip())
        for part in parts[3:]:
            if part.upper().startswith("ROLL:"):
                val = part.split(":", 1)[1].strip()
                if val:
                    cands.append(val)
    for pref in ("VS:", "STAFF:", "EMP:", "ROLL:", "ID:"):
        if raw.upper().startswith(pref):
            val = raw[len(pref):].strip()
            if val:
                cands.append(val)
    # Deduplicate preserving order
    seen = set()
    out = []
    for c in cands:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def _process_admin_qr_scan(sid: int, raw_code: str, scan_type: str = "IN", method: str = "Camera QR", device: str = "Admin Camera", period_no: int = 0, subject_id=None):
    from datetime import timedelta as _td
    from app.models import AttendanceStaff, PeriodAttendance, Staff
    from app.services.academic.attendance_service import log_attendance_audit, sync_daily_from_period
    from app.services.messaging.notification_service import notify_user

    scan_type = "OUT" if (scan_type or "").upper() == "OUT" else "IN"
    cands = _parse_qr_code_candidates(raw_code)
    if not cands:
        return {"ok": False, "message": "Empty QR code. Please point the camera at a valid Student or Staff QR."}

    ist_now = datetime.utcnow() + _td(hours=5, minutes=30)
    today = ist_now.date()
    ist_time_str = ist_now.strftime("%I:%M %p IST")

    # 1. Try matching Student (Roll No or Admission No)
    st = Student.query.filter(
        Student.school_id == sid,
        db.or_(Student.roll_number.in_(cands), Student.admission_no.in_(cands)),
    ).first()
    if st:
        scan = AttendanceScanLog(
            school_id=sid,
            student_id=st.id,
            scan_date=today,
            scan_time=datetime.utcnow(),
            scan_type=scan_type,
            method=method or "Camera QR",
            device_label=device or "Admin Camera",
        )
        if scan_type == "IN":
            if period_no and period_no > 0:
                prec = PeriodAttendance.query.filter_by(student_id=st.id, attendance_date=today, period_no=period_no).first()
                if not prec:
                    db.session.add(PeriodAttendance(
                        school_id=sid, student_id=st.id, class_id=st.class_id, section_id=st.section_id,
                        subject_id=subject_id, attendance_date=today, period_no=period_no,
                        status="Present", marked_by=current_user.id, source="QR", remarks=f"{method} ({device})",
                    ))
                else:
                    prec.status = "Present"
                db.session.flush()
                sync_daily_from_period(sid, st, today, marked_by=current_user.id, subject_id=subject_id, source="QR")
            else:
                rec = AttendanceStudent.query.filter_by(school_id=sid, student_id=st.id, attendance_date=today).first()
                if not rec:
                    db.session.add(AttendanceStudent(
                        school_id=sid, student_id=st.id, class_id=st.class_id, section_id=st.section_id,
                        subject_id=subject_id, attendance_date=today, status="Present",
                        marked_by=current_user.id, source="QR", remarks=f"{method} ({device})",
                    ))
                else:
                    rec.status = "Present"
                    rec.source = "QR"
            log_attendance_audit(sid, "student", st.id, st.full_name, today, "Scan", "Present", f"{method} {scan_type} ({device})", current_user, period_no=period_no or 0)

        if st.user_id:
            verb = "checked IN" if scan_type == "IN" else "checked OUT"
            notify_user(
                sid, st.user_id, "campus_scan",
                f"Campus QR {scan_type}: {ist_time_str}",
                f"You {verb} via {method} ({device}) on {today.strftime('%d %b %Y')}.",
                "/student/#attendance",
            )
            scan.parent_notified = True

        db.session.add(scan)
        db.session.commit()
        mode_lbl = f"Period {period_no}" if (period_no and period_no > 0 and scan_type == "IN") else f"Gate {scan_type}"
        return {
            "ok": True,
            "kind": "student",
            "name": st.full_name,
            "subtitle": f"Roll {st.roll_number} · {st.class_section}",
            "status": f"{scan_type} ({mode_lbl})",
            "time_ist": ist_time_str,
            "method": method,
            "device": device,
            "message": f"Recorded {scan_type} for {st.full_name} ({st.class_section}) at {ist_time_str}.",
        }

    # 2. Try matching Faculty / Staff (Employee Code)
    staff = Staff.query.filter(
        Staff.school_id == sid,
        Staff.employee_code.in_(cands),
    ).first()
    if staff:
        rec = AttendanceStaff.query.filter_by(staff_id=staff.id, attendance_date=today).first()
        ts_short = ist_now.strftime("%H:%M IST")
        if scan_type == "IN":
            st_val = "Late" if (ist_now.hour > 9 or (ist_now.hour == 9 and ist_now.minute > 15)) else "Present"
            old_st = rec.status if rec else "Unmarked"
            if not rec:
                db.session.add(AttendanceStaff(
                    school_id=sid, staff_id=staff.id, attendance_date=today, status=st_val,
                    check_in_time=ts_short, source="QR", marked_by=current_user.id, remarks=device,
                ))
            else:
                rec.status = st_val
                if not rec.check_in_time:
                    rec.check_in_time = ts_short
                rec.source = "QR"
            log_attendance_audit(sid, "staff", staff.id, staff.full_name, today, old_st, st_val, f"{method} IN ({device})", current_user)
            db.session.commit()
            return {
                "ok": True,
                "kind": "staff",
                "name": staff.full_name,
                "subtitle": f"{staff.employee_code} · {staff.department or 'Faculty'}",
                "status": f"Faculty {st_val}",
                "time_ist": ist_time_str,
                "method": method,
                "device": device,
                "message": f"Faculty check-in recorded for {staff.full_name} ({st_val} at {ts_short}).",
            }
        else:
            if rec:
                rec.check_out_time = ts_short
                db.session.commit()
            return {
                "ok": True,
                "kind": "staff",
                "name": staff.full_name,
                "subtitle": f"{staff.employee_code} · {staff.department or 'Faculty'}",
                "status": "Faculty OUT",
                "time_ist": ist_time_str,
                "method": method,
                "device": device,
                "message": f"Faculty check-out recorded for {staff.full_name} at {ts_short}.",
            }

    return {"ok": False, "message": f"No student or faculty matched QR code '{raw_code[:60]}'."}


@smart_bp.route("/qr-attendance", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal", "teacher", "receptionist")
def qr_attendance():
    sid = current_school_id()
    if request.method == "POST":
        res = _process_admin_qr_scan(
            sid=sid,
            raw_code=request.form.get("scan_code", ""),
            scan_type=request.form.get("scan_type", "IN"),
            method=request.form.get("method", "QR"),
            device=request.form.get("device_label", "Main Gate Scanner"),
            period_no=request.form.get("period_no", 0, type=int),
            subject_id=request.form.get("subject_id", type=int),
        )
        flash(res["message"], "success" if res["ok"] else "danger")
        return redirect(url_for("smart.qr_attendance"))

    logs = AttendanceScanLog.query.filter_by(school_id=sid).order_by(AttendanceScanLog.scan_time.desc()).limit(40).all()
    students = Student.query.filter_by(school_id=sid, status="Active").order_by(Student.roll_number.asc()).limit(50).all()
    subjects = Subject.query.filter_by(school_id=sid).order_by(Subject.name).all()
    return render_template("admin/smart/qr_attendance.html", logs=logs, students=students, subjects=subjects)


@smart_bp.route("/qr-attendance/api-scan", methods=["POST"])
@roles_required("school_admin", "vice_principal", "teacher", "receptionist")
def qr_attendance_api_scan():
    sid = current_school_id()
    payload = request.get_json(silent=True) or request.form
    res = _process_admin_qr_scan(
        sid=sid,
        raw_code=str(payload.get("scan_code", "")),
        scan_type=str(payload.get("scan_type", "IN")),
        method=str(payload.get("method", "Camera QR")),
        device=str(payload.get("device_label", "Phone / Device Camera")),
        period_no=int(payload.get("period_no") or 0),
        subject_id=int(payload.get("subject_id")) if payload.get("subject_id") else None,
    )
    return jsonify(res), (200 if res["ok"] else 400)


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
    global_sessions_enabled = is_global_sessions_enabled(sid)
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
                enable_sessions=bool(request.form.get("enable_sessions")) if global_sessions_enabled else False,
                session_nav_mode="locked",
                session_timer_mode="per_session",
                allow_return_previous=False,
                break_minutes=0,
                auto_submit_session=True,
                is_published=False,
                visibility=(request.form.get("visibility") or "all_class").strip(),
                allowed_student_ids=json.dumps([int(x) for x in request.form.getlist("allowed_student_ids") if str(x).isdigit()]),
                is_archived=False,
                created_by=current_user.id,
            )
            db.session.add(q)
            db.session.flush()
            if q.enable_sessions:
                log_quiz_admin_action(sid, q.id, current_user.id, "toggle_quiz_sessions", "Enabled Test Sessions on exam creation")
            db.session.commit()
            flash(f"Exam draft '{q.title}' created. Add {'sessions & ' if q.enable_sessions else ''}questions, then schedule/publish when ready.", "success")
            return redirect(url_for("smart.edit_quiz", quiz_id=q.id))
        elif action == "add_subject_quick":
            sname = request.form.get("subject_name", "").strip()
            scode = request.form.get("subject_code", "").strip().upper()[:10]
            if sname:
                exists = Subject.query.filter(Subject.school_id == sid, db.func.lower(Subject.name) == sname.lower()).first()
                if exists:
                    flash(f"Subject '{exists.name}' already exists.", "info")
                else:
                    db.session.add(Subject(school_id=sid, name=sname, code=scode or sname[:3].upper()))
                    db.session.commit()
                    flash(f"Subject '{sname}' added and ready for MCQ exams.", "success")
            return redirect(url_for("smart.quizzes"))
        elif action == "toggle_publish":
            quiz_id = request.form.get("quiz_id", type=int)
            quiz = OnlineQuiz.query.filter_by(id=quiz_id, school_id=sid).first()
            if quiz:
                if not quiz.is_published and global_sessions_enabled and quiz.enable_sessions:
                    s_ok, s_blockers, _ = validate_quiz_sessions_for_publish(quiz)
                    if not s_ok:
                        flash("Cannot publish: " + " | ".join(s_blockers), "warning")
                    else:
                        quiz.is_published = True
                        db.session.commit()
                        flash(f"Exam '{quiz.title}' is now scheduled & published to students.", "success")
                elif not quiz.is_published and len(quiz.questions) == 0:
                    flash("Add at least 1 MCQ question with a correct answer before scheduling this exam.", "warning")
                else:
                    quiz.is_published = not quiz.is_published
                    db.session.commit()
                    state = "scheduled & published to students" if quiz.is_published else "moved back to Draft"
                    flash(f"Exam '{quiz.title}' is now {state}.", "success")
        elif action == "toggle_archive":
            quiz_id = request.form.get("quiz_id", type=int)
            quiz = OnlineQuiz.query.filter_by(id=quiz_id, school_id=sid).first()
            if quiz:
                quiz.is_archived = not bool(quiz.is_archived)
                if quiz.is_archived:
                    quiz.visibility = "hidden"
                elif quiz.visibility == "hidden":
                    quiz.visibility = "all_class"
                db.session.commit()
                log_audit("toggle_archive_quiz", "OnlineQuiz", quiz.id, f"is_archived={quiz.is_archived}")
                flash(f"Exam '{quiz.title}' {'archived & hidden from students' if quiz.is_archived else 'restored'}.", "info")
        elif action == "update_visibility":
            quiz_id = request.form.get("quiz_id", type=int)
            quiz = OnlineQuiz.query.filter_by(id=quiz_id, school_id=sid).first()
            if quiz:
                vis = (request.form.get("visibility") or "all_class").strip()
                if vis not in ("all_class", "selected_students", "hidden"):
                    vis = "all_class"
                quiz.visibility = vis
                quiz.is_archived = (vis == "hidden")
                sel_ids = [int(x) for x in request.form.getlist("allowed_student_ids") if str(x).isdigit()]
                quiz.allowed_student_ids = json.dumps(sel_ids)
                db.session.commit()
                log_audit("update_quiz_visibility", "OnlineQuiz", quiz.id, f"visibility={vis}, allowed={len(sel_ids)}")
                flash(f"Updated visibility for '{quiz.title}' to {vis.replace('_', ' ').title()}.", "success")
        elif action == "delete_quiz":
            quiz_id = request.form.get("quiz_id", type=int)
            quiz = OnlineQuiz.query.filter_by(id=quiz_id, school_id=sid).first()
            if quiz:
                att_ids = [a.id for a in QuizAttempt.query.filter_by(school_id=sid, quiz_id=quiz.id).all()]
                if att_ids:
                    SessionAttempt.query.filter(SessionAttempt.quiz_attempt_id.in_(att_ids)).delete(synchronize_session=False)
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
    counts_rows = (
        db.session.query(QuizAttempt.quiz_id, db.func.count(QuizAttempt.id))
        .filter(QuizAttempt.school_id == sid)
        .group_by(QuizAttempt.quiz_id)
        .all()
    )
    attempt_counts = {int(qid): int(cnt) for qid, cnt in counts_rows}
    total_attempts_count = sum(attempt_counts.get(q.id, 0) for q in quiz_list)
    attempts = QuizAttempt.query.filter_by(school_id=sid).order_by(QuizAttempt.updated_at.desc()).limit(50).all()
    classes = SchoolClass.query.filter_by(school_id=sid).order_by(SchoolClass.numeric_order).all()
    subjects = Subject.query.filter_by(school_id=sid).all()
    exams = Exam.query.filter_by(school_id=sid).all()
    flagged_count = sum(1 for a in attempts if a.flagged_for_cheating)
    live_count = sum(1 for a in attempts if a.status == "In Progress")
    active_students = Student.query.filter_by(school_id=sid, status="Active").order_by(Student.first_name, Student.last_name).all()
    return render_template(
        "admin/smart/quizzes.html",
        active_students=active_students,
        quizzes=quiz_list,
        attempt_counts=attempt_counts,
        total_attempts_count=total_attempts_count,
        attempts=attempts,
        classes=classes,
        subjects=subjects,
        exams=exams,
        flagged_count=flagged_count,
        live_count=live_count,
        global_sessions_enabled=global_sessions_enabled,
    )


@smart_bp.route("/quizzes/<int:quiz_id>/edit", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def edit_quiz(quiz_id):
    sid = current_school_id()
    quiz = OnlineQuiz.query.filter_by(id=quiz_id, school_id=sid).first_or_404()
    global_sessions_enabled = is_global_sessions_enabled(sid)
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
            if global_sessions_enabled:
                prev_en = bool(quiz.enable_sessions)
                new_en = bool(request.form.get("enable_sessions"))
                quiz.enable_sessions = new_en
                nav_mode = (request.form.get("session_nav_mode") or quiz.session_nav_mode or "locked").strip()
                quiz.session_nav_mode = nav_mode if nav_mode in ("free", "locked") else "locked"
                t_mode = (request.form.get("session_timer_mode") or quiz.session_timer_mode or "per_session").strip()
                quiz.session_timer_mode = t_mode if t_mode in ("per_session", "total") else "per_session"
                quiz.allow_return_previous = bool(request.form.get("allow_return_previous"))
                quiz.break_minutes = max(0, min(60, request.form.get("break_minutes", 0, type=int) or 0))
                quiz.auto_submit_session = bool(request.form.get("auto_submit_session"))
                if prev_en != new_en:
                    log_quiz_admin_action(
                        sid, quiz.id, current_user.id, "toggle_quiz_sessions",
                        f"Set Enable Sessions to {'ON' if new_en else 'OFF'} for '{quiz.title}'",
                        details=json.dumps({"enable_sessions": new_en}),
                    )
                    log_audit("TOGGLE_QUIZ_SESSIONS", "OnlineQuiz", quiz.id, f"enable_sessions={new_en}")
            want_publish = bool(request.form.get("is_published"))
            if want_publish and global_sessions_enabled and quiz.enable_sessions:
                s_ok, s_blockers, _ = validate_quiz_sessions_for_publish(quiz)
                if not s_ok:
                    quiz.is_published = False
                    flash("Settings saved as Draft — " + " | ".join(s_blockers), "warning")
                else:
                    quiz.is_published = True
                    flash("Exam & session settings updated and published.", "success")
            elif want_publish and len(quiz.questions) == 0:
                quiz.is_published = False
                flash("Settings saved as Draft — add at least 1 question before scheduling/publishing.", "warning")
            else:
                quiz.is_published = want_publish
                flash("Exam settings & schedule updated.", "success")
            db.session.commit()
        elif action == "add_session" and global_sessions_enabled:
            s_name = (request.form.get("session_name") or "").strip()
            if not s_name:
                flash("Please enter a session name (e.g. Mathematics, Physics).", "warning")
            else:
                next_order = (max([int(s.order_index or 0) for s in (quiz.sessions or [])]) + 1) if quiz.sessions else 1
                pass_raw = (request.form.get("passing_marks") or "").strip()
                pass_val = float(pass_raw) if pass_raw else None
                ts = TestSession(
                    school_id=sid,
                    quiz_id=quiz.id,
                    name=s_name[:120],
                    order_index=next_order,
                    duration_minutes=max(1, request.form.get("duration_minutes", 15, type=int) or 15),
                    marks_per_question=max(0.5, request.form.get("marks_per_question", 2.0, type=float) or 2.0),
                    negative_marks=max(0.0, request.form.get("negative_marks", 0.0, type=float) or 0.0),
                    passing_marks=pass_val,
                    instructions=(request.form.get("instructions") or "").strip(),
                )
                db.session.add(ts)
                db.session.flush()
                log_quiz_admin_action(
                    sid, quiz.id, current_user.id, "session_create",
                    f"Created session '{ts.name}' ({ts.duration_minutes} min)",
                    details=json.dumps({"session_id": ts.id, "name": ts.name, "duration_minutes": ts.duration_minutes}),
                )
                log_audit("CREATE_TEST_SESSION", "TestSession", ts.id, f"quiz={quiz.id} name={ts.name}")
                db.session.commit()
                flash(f"Session '{ts.name}' added.", "success")
        elif action == "update_session" and global_sessions_enabled:
            sess_id = request.form.get("session_id", type=int)
            ts = TestSession.query.filter_by(id=sess_id, quiz_id=quiz.id, school_id=sid).first()
            if ts:
                ts.name = (request.form.get("session_name") or ts.name).strip()[:120] or ts.name
                ts.duration_minutes = max(1, request.form.get("duration_minutes", ts.duration_minutes, type=int) or 15)
                ts.marks_per_question = max(0.5, request.form.get("marks_per_question", ts.marks_per_question, type=float) or 1.0)
                ts.negative_marks = max(0.0, request.form.get("negative_marks", ts.negative_marks, type=float) or 0.0)
                pass_raw = (request.form.get("passing_marks") or "").strip()
                ts.passing_marks = float(pass_raw) if pass_raw else None
                ts.instructions = (request.form.get("instructions") or "").strip()
                log_quiz_admin_action(
                    sid, quiz.id, current_user.id, "session_edit",
                    f"Updated session '{ts.name}' ({ts.duration_minutes} min)",
                    details=json.dumps({"session_id": ts.id, "name": ts.name, "duration_minutes": ts.duration_minutes}),
                )
                log_audit("UPDATE_TEST_SESSION", "TestSession", ts.id, f"quiz={quiz.id} name={ts.name}")
                db.session.commit()
                flash(f"Session '{ts.name}' updated.", "success")
        elif action == "delete_session" and global_sessions_enabled:
            sess_id = request.form.get("session_id", type=int)
            ts = TestSession.query.filter_by(id=sess_id, quiz_id=quiz.id, school_id=sid).first()
            if ts:
                has_submitted = SessionAttempt.query.filter(
                    SessionAttempt.session_id == ts.id,
                    SessionAttempt.status.in_(("Submitted", "Auto-Submitted")),
                ).first()
                if has_submitted:
                    flash(f"Cannot delete session '{ts.name}' because students have already submitted attempts for it.", "danger")
                else:
                    s_name = ts.name
                    QuizQuestion.query.filter_by(quiz_id=quiz.id, session_id=ts.id).update({"session_id": None})
                    SessionAttempt.query.filter_by(session_id=ts.id).delete()
                    db.session.delete(ts)
                    db.session.flush()
                    for idx, rem_s in enumerate(TestSession.query.filter_by(quiz_id=quiz.id).order_by(TestSession.order_index.asc(), TestSession.id.asc()).all(), start=1):
                        rem_s.order_index = idx
                    log_quiz_admin_action(
                        sid, quiz.id, current_user.id, "session_delete",
                        f"Deleted session '{s_name}'",
                        details=json.dumps({"session_id": sess_id, "name": s_name}),
                    )
                    log_audit("DELETE_TEST_SESSION", "TestSession", sess_id, f"quiz={quiz.id} name={s_name}")
                    db.session.commit()
                    flash(f"Session '{s_name}' removed (any questions were unassigned).", "info")
        elif action in ("move_session_up", "move_session_down") and global_sessions_enabled:
            sess_id = request.form.get("session_id", type=int)
            ordered = TestSession.query.filter_by(quiz_id=quiz.id, school_id=sid).order_by(TestSession.order_index.asc(), TestSession.id.asc()).all()
            pos = next((i for i, s in enumerate(ordered) if s.id == sess_id), None)
            if pos is not None:
                swap_with = pos - 1 if action == "move_session_up" else pos + 1
                if 0 <= swap_with < len(ordered):
                    ordered[pos], ordered[swap_with] = ordered[swap_with], ordered[pos]
                    for idx, s in enumerate(ordered, start=1):
                        s.order_index = idx
                    log_quiz_admin_action(sid, quiz.id, current_user.id, "session_reorder", f"Reordered session '{ordered[swap_with].name}'")
                    db.session.commit()
                    flash("Session order updated.", "success")
        elif action == "import_questions_csv":
            f = request.files.get("csv_file")
            if not f or not f.filename:
                flash("Select a CSV file to import questions.", "warning")
            else:
                try:
                    raw = f.read().decode("utf-8-sig", errors="replace")
                    reader = csv.DictReader(io.StringIO(raw))
                    sess_by_name = {s.name.strip().lower(): s for s in (quiz.sessions or [])}
                    first_sess = quiz.sessions[0] if (quiz.enable_sessions and quiz.sessions) else None
                    added = 0
                    for row in reader:
                        qt = (row.get("question_text") or row.get("question") or "").strip()
                        oa = (row.get("option_a") or row.get("a") or "").strip()
                        ob = (row.get("option_b") or row.get("b") or "").strip()
                        oc = (row.get("option_c") or row.get("c") or "").strip()
                        od = (row.get("option_d") or row.get("d") or "").strip()
                        corr = (row.get("correct_option") or row.get("answer") or "A").strip().upper()[:1]
                        if not qt or not oa or not ob:
                            continue
                        if corr not in ("A", "B", "C", "D"):
                            corr = "A"
                        s_col = (row.get("session") or row.get("section") or "").strip().lower()
                        target_sess = sess_by_name.get(s_col) if s_col else first_sess
                        if quiz.enable_sessions and not target_sess and first_sess:
                            target_sess = first_sess
                        try:
                            m_val = max(0.5, float(row.get("marks") or (target_sess.marks_per_question if target_sess else 2.0)))
                        except Exception:
                            m_val = 2.0
                        db.session.add(QuizQuestion(
                            quiz_id=quiz.id,
                            session_id=target_sess.id if (quiz.enable_sessions and target_sess) else None,
                            question_text=qt,
                            option_a=oa,
                            option_b=ob,
                            option_c=oc or "-",
                            option_d=od or "-",
                            correct_option=corr,
                            marks=m_val,
                            explanation=(row.get("explanation") or "").strip(),
                        ))
                        added += 1
                    db.session.commit()
                    flash(f"Imported {added} MCQ question(s) from CSV.", "success" if added else "warning")
                except Exception as exc:
                    db.session.rollback()
                    flash(f"CSV import failed: {exc}", "danger")
        elif action == "add_question":
            q_text = request.form.get("question_text", "").strip()
            if q_text:
                req_sid = request.form.get("session_id", type=int) or None
                valid_sids = {s.id for s in (quiz.sessions or [])}
                if req_sid not in valid_sids:
                    req_sid = quiz.sessions[0].id if (global_sessions_enabled and quiz.enable_sessions and quiz.sessions) else None
                sess_obj = next((s for s in (quiz.sessions or []) if s.id == req_sid), None)
                default_m = float(sess_obj.marks_per_question) if sess_obj else 2.0
                db.session.add(QuizQuestion(
                    quiz_id=quiz.id,
                    session_id=req_sid if (global_sessions_enabled and quiz.enable_sessions) else None,
                    question_text=q_text,
                    option_a=request.form.get("option_a", "").strip(),
                    option_b=request.form.get("option_b", "").strip(),
                    option_c=request.form.get("option_c", "").strip(),
                    option_d=request.form.get("option_d", "").strip(),
                    correct_option=request.form.get("correct_option", "A").upper()[:1],
                    marks=max(0.5, request.form.get("marks", default_m, type=float) or default_m),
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
                if global_sessions_enabled and quiz.enable_sessions and "session_id" in request.form:
                    req_sid = request.form.get("session_id", type=int) or None
                    valid_sids = {s.id for s in (quiz.sessions or [])}
                    qq.session_id = req_sid if req_sid in valid_sids else None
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
            if global_sessions_enabled and quiz.enable_sessions:
                s_ok, s_blockers, _ = validate_quiz_sessions_for_publish(quiz)
                if not s_ok:
                    flash("Cannot publish: " + " | ".join(s_blockers), "warning")
                else:
                    quiz.is_published = True
                    db.session.commit()
                    flash(f"Exam '{quiz.title}' is now scheduled and visible to enrolled {quiz.school_class.name if quiz.school_class else ''} students!", "success")
            elif len(quiz.questions) == 0:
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
    session_valid, session_blockers, session_summary = (
        validate_quiz_sessions_for_publish(quiz)
        if (global_sessions_enabled and quiz.enable_sessions)
        else (True, [], None)
    )
    session_filter = (request.args.get("session_filter") or "all").strip()
    if global_sessions_enabled and quiz.enable_sessions and session_filter != "all":
        if session_filter == "unassigned":
            filtered_questions = [q for q in quiz.questions if not q.session_id]
        else:
            try:
                sf_id = int(session_filter)
                filtered_questions = [q for q in quiz.questions if q.session_id == sf_id]
            except ValueError:
                filtered_questions = list(quiz.questions)
    else:
        filtered_questions = list(quiz.questions)
    return render_template(
        "admin/smart/quiz_editor.html",
        quiz=quiz,
        classes=classes,
        subjects=subjects,
        exams=exams,
        attempts=attempts,
        global_sessions_enabled=global_sessions_enabled,
        session_valid=session_valid,
        session_blockers=session_blockers,
        session_summary=session_summary,
        session_filter=session_filter,
        filtered_questions=filtered_questions,
    )


def _apply_student_quiz_action(sid, quiz, student, action, reason, counting_rule="best", extra_minutes=15, attempt_id=None):
    """Execute a single admin action on a student's quiz attempt and log to QuizAdminAuditLog."""
    reason = (reason or "").strip()
    if len(reason) < 3:
        return False, "A reason (at least 3 characters) is required for this action."
    if counting_rule not in ("best", "latest"):
        counting_rule = "best"

    in_prog = (
        QuizAttempt.query.filter_by(
            school_id=sid, quiz_id=quiz.id, student_id=student.id, status="In Progress"
        )
        .order_by(QuizAttempt.id.desc())
        .first()
    )
    target_att = None
    if attempt_id:
        target_att = QuizAttempt.query.filter_by(
            id=attempt_id, school_id=sid, quiz_id=quiz.id, student_id=student.id
        ).first()
    if not target_att:
        target_att = in_prog or (
            QuizAttempt.query.filter_by(school_id=sid, quiz_id=quiz.id, student_id=student.id)
            .order_by(QuizAttempt.id.desc())
            .first()
        )

    if action == "grant_extra":
        if in_prog:
            return False, f"{student.full_name} currently has an In Progress attempt. Terminate or Reset it first."
        # Deactivate any older unconsumed grant for this student/quiz
        QuizAttemptGrant.query.filter_by(
            school_id=sid, quiz_id=quiz.id, student_id=student.id, is_consumed=False
        ).update({"is_consumed": True})
        grant = QuizAttemptGrant(
            school_id=sid,
            quiz_id=quiz.id,
            student_id=student.id,
            granted_by_id=current_user.id,
            action_type="grant_extra",
            counting_rule=counting_rule,
            reason=reason,
            is_consumed=False,
        )
        db.session.add(grant)
        log_quiz_admin_action(
            sid,
            quiz.id,
            current_user.id,
            "grant_extra",
            reason,
            student_id=student.id,
            attempt_id=target_att.id if target_att else None,
            details=json.dumps({"counting_rule": counting_rule}),
        )
        return True, f"Granted extra attempt to {student.full_name} ({counting_rule} score counts)."

    if action == "reset_attempt":
        prior = QuizAttempt.query.filter_by(
            school_id=sid, quiz_id=quiz.id, student_id=student.id
        ).all()
        for p in prior:
            if p.status != "Archived":
                p.status = "Archived"
        QuizAttemptGrant.query.filter_by(
            school_id=sid, quiz_id=quiz.id, student_id=student.id, is_consumed=False
        ).update({"is_consumed": True})
        grant = QuizAttemptGrant(
            school_id=sid,
            quiz_id=quiz.id,
            student_id=student.id,
            granted_by_id=current_user.id,
            action_type="reset",
            counting_rule="latest",
            reason=reason,
            is_consumed=False,
        )
        db.session.add(grant)
        log_quiz_admin_action(
            sid,
            quiz.id,
            current_user.id,
            "reset_attempt",
            reason,
            student_id=student.id,
            attempt_id=target_att.id if target_att else None,
            details=json.dumps({"archived_count": len(prior)}),
        )
        return True, f"Reset attempt for {student.full_name} (archived {len(prior)} prior attempt(s))."

    if action == "extend_time":
        if not in_prog:
            return False, f"{student.full_name} does not have an active In Progress attempt to extend."
        mins = max(1, min(180, int(extra_minutes or 15)))
        now = datetime.utcnow()
        base_end = in_prog.ends_at if (in_prog.ends_at and in_prog.ends_at > now) else now
        in_prog.ends_at = base_end + timedelta(minutes=mins)
        log_quiz_admin_action(
            sid,
            quiz.id,
            current_user.id,
            "extend_time",
            reason,
            student_id=student.id,
            attempt_id=in_prog.id,
            details=json.dumps({"extra_minutes": mins, "new_ends_at": in_prog.ends_at.isoformat()}),
        )
        return True, f"Extended time for {student.full_name} by {mins} minute(s)."

    if action == "terminate_attempt":
        if not in_prog:
            return False, f"{student.full_name} does not have an active In Progress attempt to terminate."
        score_and_finalize_attempt(
            quiz,
            in_prog,
            auto_submitted=True,
            auto_reason=f"Terminated by admin ({reason[:120]})",
        )
        log_quiz_admin_action(
            sid,
            quiz.id,
            current_user.id,
            "terminate_attempt",
            reason,
            student_id=student.id,
            attempt_id=in_prog.id,
            details=json.dumps({"final_score": in_prog.score}),
        )
        return True, f"Terminated and auto-submitted attempt for {student.full_name}."

    return False, "Unknown action."


@smart_bp.route("/quizzes/<int:quiz_id>/attempts", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def quiz_attempts(quiz_id):
    sid = current_school_id()
    quiz = OnlineQuiz.query.filter_by(id=quiz_id, school_id=sid).first_or_404()

    # Auto-finalize any expired In Progress attempts on view
    for ip in QuizAttempt.query.filter_by(school_id=sid, quiz_id=quiz.id, status="In Progress").all():
        if quiz_has_active_sessions(quiz, sid, ip):
            if auto_submit_expired_sessions(quiz, ip):
                db.session.commit()
        else:
            auto_submit_if_expired(quiz, ip)

    if request.method == "POST":
        action = (request.form.get("action") or "").strip()

        if action == "toggle_results_published":
            quiz.results_published = not bool(quiz.results_published)
            log_quiz_admin_action(
                sid,
                quiz.id,
                current_user.id,
                "publish_results" if quiz.results_published else "unpublish_results",
                request.form.get("reason", "").strip() or (
                    "Published exam results to students" if quiz.results_published else "Unpublished exam results"
                ),
            )
            db.session.commit()
            state = "published to students" if quiz.results_published else "hidden (unpublished)"
            flash(f"Results for '{quiz.title}' are now {state}.", "success")
            return redirect(url_for("smart.quiz_attempts", quiz_id=quiz.id))

        if action == "toggle_show_answers":
            quiz.show_answers_after_submit = not bool(quiz.show_answers_after_submit)
            log_quiz_admin_action(
                sid,
                quiz.id,
                current_user.id,
                "toggle_answer_key",
                f"Set show_answers_after_submit={quiz.show_answers_after_submit}",
            )
            db.session.commit()
            flash(
                f"Answer key visibility after result is now {'ENABLED' if quiz.show_answers_after_submit else 'DISABLED'}.",
                "success",
            )
            return redirect(url_for("smart.quiz_attempts", quiz_id=quiz.id))

        if action in ("grant_extra", "reset_attempt", "extend_time", "terminate_attempt"):
            st_id = request.form.get("student_id", type=int)
            att_id = request.form.get("attempt_id", type=int)
            reason = (request.form.get("reason") or "").strip()
            counting_rule = (request.form.get("counting_rule") or "best").strip().lower()
            extra_mins = request.form.get("extra_minutes", 15, type=int)
            st = Student.query.filter_by(id=st_id, school_id=sid).first()
            if not st:
                flash("Student not found.", "danger")
                return redirect(url_for("smart.quiz_attempts", quiz_id=quiz.id))
            ok, msg = _apply_student_quiz_action(
                sid, quiz, st, action, reason,
                counting_rule=counting_rule, extra_minutes=extra_mins, attempt_id=att_id,
            )
            if ok:
                db.session.commit()
                flash(msg, "success")
            else:
                db.session.rollback()
                flash(msg, "danger")
            return redirect(url_for("smart.quiz_attempts", quiz_id=quiz.id))

        if action in ("bulk_grant_extra", "bulk_reset"):
            reason = (request.form.get("reason") or "").strip()
            if len(reason) < 3:
                flash("Please provide a reason (min 3 characters) for bulk actions.", "danger")
                return redirect(url_for("smart.quiz_attempts", quiz_id=quiz.id))
            counting_rule = (request.form.get("counting_rule") or "best").strip().lower()
            section_id = request.form.get("section_id", type=int)
            selected_ids = request.form.getlist("student_ids", type=int)
            target_students = []
            if section_id:
                target_students = Student.query.filter_by(
                    school_id=sid, class_id=quiz.class_id, section_id=section_id, status="Active"
                ).all()
            elif selected_ids:
                target_students = Student.query.filter(
                    Student.school_id == sid, Student.id.in_(selected_ids)
                ).all()
            if not target_students:
                flash("Select at least one student or a class-section for bulk action.", "warning")
                return redirect(url_for("smart.quiz_attempts", quiz_id=quiz.id))
            single_action = "grant_extra" if action == "bulk_grant_extra" else "reset_attempt"
            ok_cnt = 0
            skip_cnt = 0
            for st in target_students:
                ok, _ = _apply_student_quiz_action(
                    sid, quiz, st, single_action, reason, counting_rule=counting_rule
                )
                if ok:
                    ok_cnt += 1
                else:
                    skip_cnt += 1
            db.session.commit()
            flash(
                f"Bulk {single_action.replace('_', ' ')} applied to {ok_cnt} student(s)"
                + (f" ({skip_cnt} skipped)." if skip_cnt else "."),
                "success",
            )
            return redirect(url_for("smart.quiz_attempts", quiz_id=quiz.id))

        return redirect(url_for("smart.quiz_attempts", quiz_id=quiz.id))

    all_attempts = (
        QuizAttempt.query.filter_by(school_id=sid, quiz_id=quiz.id)
        .order_by(QuizAttempt.updated_at.desc(), QuizAttempt.id.desc())
        .all()
    )

    # Compute the actual best submitted attempt per student so only the real best attempt gets the "Best" badge
    best_attempt_ids = set()
    by_student_submitted = {}
    for att in all_attempts:
        if att.status in ("Submitted", "Auto-Submitted"):
            by_student_submitted.setdefault(att.student_id, []).append(att)
    for _st_id, st_atts in by_student_submitted.items():
        best_att = max(
            st_atts,
            key=lambda x: (
                float(x.score or 0.0),
                float(x.percentage or 0.0),
                x.submitted_at or datetime.min,
                x.id or 0,
            ),
        )
        best_attempt_ids.add(best_att.id)

    # Search & filter params
    q_text = (request.args.get("q") or "").strip()
    status_filter = (request.args.get("status") or "all").strip()
    trust_filter = (request.args.get("trust") or "all").strip()
    q_low = q_text.lower()

    attempts = []
    for att in all_attempts:
        st = att.student
        if q_low:
            hay = f"{st.full_name if st else ''} {st.roll_number if st else ''} {st.admission_no if st else ''} {att.client_ip or ''}".lower()
            if q_low not in hay:
                continue
        if status_filter != "all" and att.status != status_filter:
            continue
        trust_val = att.trust_score if att.trust_score is not None else 100
        if trust_filter == "low" and trust_val >= 50:
            continue
        elif trust_filter == "medium" and not (50 <= trust_val < 85):
            continue
        elif trust_filter == "high" and trust_val < 85:
            continue
        attempts.append(att)

    quiz_sessions_list = list(quiz.sessions or [])
    att_ids_all = [a.id for a in all_attempts]
    sa_rows_all = SessionAttempt.query.filter(SessionAttempt.quiz_attempt_id.in_(att_ids_all)).all() if att_ids_all else []
    attempt_session_map = {}
    for sa in sa_rows_all:
        attempt_session_map.setdefault(sa.quiz_attempt_id, {})[sa.session_id] = sa
    has_sessions_ui = bool(quiz_sessions_list and (is_global_sessions_enabled(sid) or sa_rows_all))

    if request.args.get("export") == "csv":
        import csv as _csv
        import io as _io
        buf = _io.StringIO()
        w = _csv.writer(buf)
        header = [
            "Student Name", "Roll No", "Class", "Attempt #", "Status",
            "Is Best Attempt", "Score", "Max Score", "Percentage",
        ]
        if has_sessions_ui:
            for qs_item in quiz_sessions_list:
                header.append(f"Session: {qs_item.name} (Score)")
                header.append(f"Session: {qs_item.name} (%)")
        header.extend([
            "Warnings", "Trust Score (%)", "Save Errors", "Refreshes",
            "Started (IST)", "Submitted (IST)", "Client IP",
        ])
        w.writerow(header)
        for att in attempts:
            st = att.student
            s_ist = (att.started_at + timedelta(hours=5, minutes=30)).strftime("%d %b %Y %I:%M %p IST") if att.started_at else ""
            sub_ist = (att.submitted_at + timedelta(hours=5, minutes=30)).strftime("%d %b %Y %I:%M %p IST") if att.submitted_at else ""
            row = [
                st.full_name if st else "Unknown",
                st.roll_number if st else "",
                st.class_section if st else "",
                att.attempt_number or 1,
                att.status,
                "Yes" if att.id in best_attempt_ids else "No",
                att.score,
                att.max_score,
                att.percentage,
            ]
            if has_sessions_ui:
                sa_m = attempt_session_map.get(att.id, {})
                for qs_item in quiz_sessions_list:
                    sa_row = sa_m.get(qs_item.id)
                    row.append(f"{sa_row.score}/{sa_row.max_score}" if sa_row else "-")
                    row.append(f"{sa_row.percentage}%" if sa_row else "-")
            row.extend([
                att.violation_count or 0,
                att.trust_score if att.trust_score is not None else 100,
                att.save_failures_count or 0,
                att.refresh_events_count or 0,
                s_ist,
                sub_ist,
                att.client_ip or "",
            ])
            w.writerow(row)
        from flask import Response as _Resp
        return _Resp(
            buf.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": f'attachment; filename="quiz-{quiz.id}-attempts.csv"'},
        )

    enrolled_students = (
        Student.query.filter_by(school_id=sid, class_id=quiz.class_id, status="Active")
        .order_by(Student.roll_number.asc())
        .all()
    )
    sections = Section.query.filter_by(school_id=sid, class_id=quiz.class_id).order_by(Section.name.asc()).all()
    active_grants = {
        g_row.student_id: g_row
        for g_row in QuizAttemptGrant.query.filter_by(school_id=sid, quiz_id=quiz.id, is_consumed=False).all()
    }
    audit_logs = (
        QuizAdminAuditLog.query.filter_by(school_id=sid, quiz_id=quiz.id)
        .order_by(QuizAdminAuditLog.created_at.desc())
        .limit(50)
        .all()
    )
    return render_template(
        "admin/smart/quiz_attempts.html",
        quiz=quiz,
        attempts=attempts,
        total_attempts_count=len(all_attempts),
        best_attempt_ids=best_attempt_ids,
        q_text=q_text,
        status_filter=status_filter,
        trust_filter=trust_filter,
        enrolled_students=enrolled_students,
        sections=sections,
        active_grants=active_grants,
        audit_logs=audit_logs,
        server_remaining_seconds=server_remaining_seconds,
        has_sessions_ui=has_sessions_ui,
        quiz_sessions_list=quiz_sessions_list,
        attempt_session_map=attempt_session_map,
        session_analytics=build_session_analytics(quiz) if has_sessions_ui else [],
    )


@smart_bp.route("/quizzes/<int:quiz_id>/attempts/<int:attempt_id>", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def quiz_attempt_detail(quiz_id, attempt_id):
    sid = current_school_id()
    quiz = OnlineQuiz.query.filter_by(id=quiz_id, school_id=sid).first_or_404()
    attempt = QuizAttempt.query.filter_by(id=attempt_id, school_id=sid, quiz_id=quiz.id).first_or_404()
    student = attempt.student

    if attempt.status == "In Progress":
        auto_submit_if_expired(quiz, attempt)

    if request.method == "POST":
        action = (request.form.get("action") or "").strip()
        reason = (request.form.get("reason") or "").strip()
        counting_rule = (request.form.get("counting_rule") or "best").strip().lower()
        extra_mins = request.form.get("extra_minutes", 15, type=int)
        ok, msg = _apply_student_quiz_action(
            sid, quiz, student, action, reason,
            counting_rule=counting_rule, extra_minutes=extra_mins, attempt_id=attempt.id,
        )
        if ok:
            db.session.commit()
            flash(msg, "success")
        else:
            db.session.rollback()
            flash(msg, "danger")
        return redirect(url_for("smart.quiz_attempt_detail", quiz_id=quiz.id, attempt_id=attempt.id))

    answers_map = attempt.answers_map
    try:
        per_q_secs = json.loads(attempt.per_question_seconds_json or "{}")
    except Exception:
        per_q_secs = {}
    q_order, _ = ensure_attempt_orders(quiz, attempt)
    q_by_id = {q.id: q for q in quiz.questions}
    neg = float(quiz.negative_marking or 0.0)

    question_rows = []
    neg_deducted = 0.0
    for idx, qid in enumerate(q_order, start=1):
        q = q_by_id.get(qid)
        if not q:
            continue
        chosen = (answers_map.get(str(q.id)) or "").strip().upper()
        if not chosen:
            status = "Unanswered"
            marks_awarded = 0.0
        elif chosen == q.correct_option:
            status = "Correct"
            marks_awarded = float(q.marks or 1.0)
        else:
            status = "Wrong"
            marks_awarded = -neg if neg > 0 else 0.0
            neg_deducted += neg
        question_rows.append({
            "index": idx,
            "question": q,
            "chosen": chosen,
            "status": status,
            "marks_awarded": round(marks_awarded, 2),
            "seconds_spent": int(per_q_secs.get(str(q.id), 0) or 0),
        })

    if request.args.get("export") == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["Exam", quiz.title, "Student", student.full_name if student else "", "Roll", student.roll_number if student else ""])
        w.writerow(["Attempt #", attempt.attempt_number or 1, "Status", attempt.status, "Score", f"{attempt.score}/{attempt.max_score}", "Percentage", f"{attempt.percentage}%", "Trust Score", f"{attempt.trust_score}%", "Warnings", attempt.violation_count or 0])
        w.writerow([])
        w.writerow(["Q#", "Question", "Student Answer", "Correct Answer", "Status", "Marks Awarded", "Time (sec)"])
        for row in question_rows:
            w.writerow([
                row["index"],
                row["question"].question_text,
                row["chosen"] or "Unanswered",
                row["question"].correct_option,
                row["status"],
                row["marks_awarded"],
                row["seconds_spent"],
            ])
        filename = f"test_details_quiz{quiz.id}_attempt{attempt.id}.csv"
        return Response(
            buf.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": f"attachment; filename={filename}"},
        )

    proctor_logs = attempt.violation_logs
    other_attempts = (
        QuizAttempt.query.filter_by(school_id=sid, quiz_id=quiz.id, student_id=attempt.student_id)
        .order_by(QuizAttempt.id.desc())
        .all()
    )
    active_grant = get_active_grant(sid, quiz.id, attempt.student_id)
    audit_logs = (
        QuizAdminAuditLog.query.filter_by(school_id=sid, quiz_id=quiz.id, student_id=attempt.student_id)
        .order_by(QuizAdminAuditLog.created_at.desc())
        .limit(20)
        .all()
    )
    remaining_sec = server_remaining_seconds(quiz, attempt) if attempt.status == "In Progress" else 0

    return render_template(
        "admin/smart/quiz_attempt_detail.html",
        quiz=quiz,
        attempt=attempt,
        student=student,
        question_rows=question_rows,
        neg_deducted=round(neg_deducted, 2),
        proctor_logs=proctor_logs,
        other_attempts=other_attempts,
        active_grant=active_grant,
        audit_logs=audit_logs,
        remaining_sec=remaining_sec,
        saved_count=len(answers_map),
        total_questions=len(question_rows),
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
                file_path=os.path.join("materials", fname) if fname else "",
                uploaded_by=current_user.id,
            ))
            db.session.commit()
            flash("Study material published.", "success")
        elif action == "review_submission":
            from app.services.messaging.notification_service import notify_user
            sub = HomeworkSubmission.query.filter_by(id=request.form.get("submission_id", type=int), school_id=sid).first()
            if sub:
                sub.teacher_remarks = request.form.get("teacher_remarks", "").strip()
                sub.grade = request.form.get("grade", "A").strip()
                marks_raw = request.form.get("marks_obtained", "").strip()
                if marks_raw != "":
                    try:
                        sub.marks_obtained = float(marks_raw)
                    except ValueError:
                        pass
                sub.status = "Graded"
                sub.graded_at = datetime.utcnow()
                sub.graded_by = current_user.id
                db.session.commit()
                if sub.student and sub.student.user_id:
                    score_txt = f"{sub.marks_obtained:g}/{sub.homework.max_marks:g}" if (sub.marks_obtained is not None and sub.homework) else sub.grade
                    notify_user(
                        sid,
                        sub.student.user_id,
                        category="assignment_graded",
                        title=f"Assignment Graded: {sub.homework.title if sub.homework else 'Assignment'}",
                        body=f"Marks/Grade: {score_txt}. Feedback: {sub.teacher_remarks or 'Reviewed by faculty.'}",
                        link_url="/student/#assignments",
                        send_email_copy=True,
                    )
                flash("Assignment graded and student notified.", "success")
        elif action == "delete_material":
            mat_id = request.form.get("material_id", type=int)
            mat = StudyMaterial.query.filter_by(id=mat_id, school_id=sid).first() if mat_id else None
            if mat:
                mat_title = mat.title
                if mat.file_path:
                    try:
                        fpath = os.path.join(current_app.config["UPLOAD_FOLDER"], mat.file_path)
                        if os.path.isfile(fpath):
                            os.remove(fpath)
                    except Exception:
                        pass
                db.session.delete(mat)
                db.session.commit()
                log_audit("DELETE_MATERIAL", "StudyMaterial", mat_id, f"Deleted study material: {mat_title}")
                flash(f"Study material '{mat_title}' deleted.", "success")
            else:
                flash("Study material not found.", "warning")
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
        if st:
            st_email = st.email or (st.user.email if st.user else "")
            msg = f"Academic Progress Alert ({g.school.name}): Hi {st.full_name} ({st.class_section}), please connect with your faculty advisor regarding: {reason}."
            _, fallbacks = send_whatsapp_with_fallback(
                sid,
                st.phone or "",
                msg,
                template_code="at_risk_alert",
                recipient_name=st.full_name,
                fallback_email=st_email,
                fallback_user_id=st.user_id,
                fallback_subject=f"Academic Progress Alert — {g.school.name}",
                fallback_link="/student/#results",
            )
            log_audit("send_at_risk_alert", "Student", st.id, f"At-risk alert sent ({reason})")
            fb_note = f" (delivered via {', '.join(fallbacks)})" if fallbacks else ""
            flash(f"Progress alert triggered for {st.full_name}{fb_note}.", "success")
        return redirect(url_for("smart.at_risk"))

    from app.models.results.result_models import StudentResultRecord, StudentSubjectMark
    students = Student.query.filter_by(school_id=sid, status="Active").order_by(Student.first_name, Student.last_name).all()
    student_ids = [s.id for s in students]

    # Bulk-load attendance, official results, MCQ attempts, and legacy marks to avoid N+1 queries
    att_by_st = {}
    for a in AttendanceStudent.query.filter(AttendanceStudent.school_id == sid, AttendanceStudent.student_id.in_(student_ids or [-1])).all():
        att_by_st.setdefault(a.student_id, []).append(a)

    marks_by_st = {}
    for m in Mark.query.filter(Mark.school_id == sid, Mark.student_id.in_(student_ids or [-1])).all():
        marks_by_st.setdefault(m.student_id, []).append(m)

    res_by_st = {}
    for rr in StudentResultRecord.query.filter(StudentResultRecord.school_id == sid, StudentResultRecord.student_id.in_(student_ids or [-1])).all():
        res_by_st.setdefault(rr.student_id, []).append(rr)

    quiz_by_st = {}
    for qa in QuizAttempt.query.filter(
        QuizAttempt.school_id == sid,
        QuizAttempt.student_id.in_(student_ids or [-1]),
        QuizAttempt.status == "Submitted",
        QuizAttempt.superseded_by_id.is_(None),
    ).all():
        quiz_by_st.setdefault(qa.student_id, []).append(qa)

    flagged = []
    for st in students:
        att = att_by_st.get(st.id, [])
        att_pct = round(sum(1 for a in att if a.status in ("Present", "Late")) / len(att) * 100, 1) if att else None
        reasons = []
        lowest_score = None

        if att_pct is not None and att_pct < 75.0:
            reasons.append(f"Low Attendance ({att_pct}%)")

        # 1. Official Result Records + Subject Marks (< 45% or Fail)
        low_official = []
        for rr in res_by_st.get(st.id, []):
            pct = round(float(rr.percentage or 0.0), 1)
            if lowest_score is None or pct < lowest_score:
                lowest_score = pct
            if pct < 45.0 or (rr.result_status or "").lower() == "fail":
                sess_name = rr.session.name if rr.session else "Official Exam"
                low_official.append(f"{sess_name} ({pct}%)")
            for sm in (rr.marks or []):
                rsub = sm.result_subject
                max_m = float(rsub.max_marks or 0.0) if rsub else 0.0
                if max_m > 0 and not sm.is_exempt:
                    obt = float(sm.effective_marks if sm.effective_marks is not None else (sm.marks_obtained or 0.0))
                    spct = round(obt / max_m * 100.0, 1)
                    if lowest_score is None or spct < lowest_score:
                        lowest_score = spct
                    if spct < 45.0 or (not sm.is_pass):
                        sname = rsub.subject_name if rsub else "Subject"
                        low_official.append(f"{sname} ({spct}%)")
        if low_official:
            reasons.append("Low Official Result: " + ", ".join(dict.fromkeys(low_official))[:140])

        # 2. Submitted MCQ Quiz Attempts (< 45%)
        low_quizzes = []
        for qa in quiz_by_st.get(st.id, []):
            qpct = round(float(qa.percentage or 0.0), 1)
            if lowest_score is None or qpct < lowest_score:
                lowest_score = qpct
            if qpct < 45.0:
                qtitle = qa.quiz.title if qa.quiz else f"Quiz #{qa.quiz_id}"
                low_quizzes.append(f"{qtitle} ({qpct}%)")
        if low_quizzes:
            reasons.append("Low MCQ Score: " + ", ".join(dict.fromkeys(low_quizzes))[:140])

        # 3. Legacy Gradebook Marks (< 45%)
        low_subjects = []
        for m in marks_by_st.get(st.id, []):
            if m.max_marks and (m.marks_obtained / m.max_marks * 100) < 45:
                mpct = round(m.marks_obtained / m.max_marks * 100, 1)
                if lowest_score is None or mpct < lowest_score:
                    lowest_score = mpct
                low_subjects.append(f"{m.subject.name if m.subject else 'Subject'} ({mpct}%)")
        if low_subjects:
            reasons.append("Weak Subjects: " + ", ".join(dict.fromkeys(low_subjects))[:140])

        if reasons:
            flagged.append({"student": st, "att_pct": att_pct, "lowest_score": lowest_score, "reasons": reasons})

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
                import secrets as _sec
                cnt = Certificate.query.filter_by(school_id=sid).count() + 101
                cr.certificate_no = f"CERT-{date.today().year}-{cnt:04d}"
                db.session.add(Certificate(
                    school_id=sid,
                    student_id=cr.student_id,
                    serial_no=cr.certificate_no,
                    cert_type=cr.cert_type,
                    remarks=cr.reason or "",
                    verify_token=_sec.token_hex(8),
                    issued_by=current_user.id,
                ))
            db.session.commit()
            if cr.student and cr.student.user_id:
                from app.services.messaging.notification_service import notify_user
                notify_user(
                    sid,
                    cr.student.user_id,
                    category="certificate_approved" if decision == "Approved" else "certificate_update",
                    title=f"{cr.cert_type} Request {decision}",
                    body=(f"Certificate {cr.certificate_no} is ready for PDF download in your Student Portal." if decision == "Approved" else "Your certificate request was reviewed by the college office."),
                    link_url="/student/#certificates",
                    send_email_copy=True,
                )
            flash(f"Certificate request marked {decision}." + (f" Certificate {cr.certificate_no} generated." if decision == "Approved" else ""), "success")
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
                if st:
                    stop_txt = f" near {stop_name}" if stop_name else ""
                    msg_sample = (
                        f"Campus Bus Alert ({g.school.name}): {st.full_name} — {alert_type} on {route.name}{stop_txt} at {datetime.now().strftime('%I:%M %p')}."
                    )
                    st_email = st.email or (st.user.email if st.user else "")
                    send_whatsapp_with_fallback(
                        sid,
                        st.phone or "",
                        msg_sample,
                        template_code="transport_alert",
                        recipient_name=st.full_name,
                        fallback_email=st_email,
                        fallback_user_id=st.user_id,
                        fallback_subject=f"Campus Bus Alert: {alert_type}",
                        fallback_link="/student/#notifications",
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
            flash(f"Transport alert '{alert_type}' triggered for {notified} student(s) (with Email/Bell fallback if WhatsApp is offline).", "success")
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


@smart_bp.route("/certificates/<int:req_id>/pdf")
@roles_required("school_admin", "vice_principal", "receptionist")
def download_certificate_pdf_admin(req_id):
    from app.services.documents.pdf_service import generate_certificate_pdf
    sid = current_school_id()
    cr = CertificateRequest.query.filter_by(id=req_id, school_id=sid).first_or_404()
    cert = Certificate.query.filter_by(school_id=sid, serial_no=cr.certificate_no).first() if cr.certificate_no else None
    if not cert:
        flash("Certificate PDF is available only after approval.", "warning")
        return redirect(url_for("smart.certificates"))
    buf = generate_certificate_pdf(g.school, cert)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=f"{cert.serial_no}.pdf")


@smart_bp.route("/lms/submission/<int:sub_id>/download")
@roles_required("school_admin", "vice_principal", "teacher")
def download_submission_file(sub_id):
    sid = current_school_id()
    sub = HomeworkSubmission.query.filter_by(id=sub_id, school_id=sid).first_or_404()
    rel = sub.attachment_path or (os.path.join("submissions", sub.attachment_name) if sub.attachment_name else "")
    full = os.path.join(current_app.config["UPLOAD_FOLDER"], rel) if rel else ""
    if not full or not os.path.isfile(full):
        flash("Submission attachment file not found.", "warning")
        return redirect(url_for("smart.lms"))
    return send_file(full, as_attachment=True, download_name=sub.attachment_name or os.path.basename(full))
