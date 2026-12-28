import json
from datetime import datetime, timedelta
from flask import (
    Blueprint,
    Response,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user
from app.core.runtime.extensions import db
from app.core.security.decorators import current_school_id, roles_required
from app.models import SchoolClass, Section, Student, Subject, User
from app.models.results import (
    ResultAuditLog,
    ResultSession,
    ResultSubject,
    StudentResultRecord,
    StudentSubjectMark,
)
from app.models.results.result_models import DEFAULT_GRADE_SCALE, ROUNDING_RULES
from app.services.results import (
    can_teacher_edit_subject,
    check_and_publish_scheduled_sessions,
    compute_session_analytics,
    dispatch_publish_notifications,
    ensure_session_records,
    export_session_backup_csv,
    generate_bulk_report_cards_zip,
    generate_marks_template_csv,
    generate_official_report_card_pdf,
    import_marks_from_file,
    log_result_audit,
    parse_grade_scale_input,
    recompute_session_results,
    snapshot_record,
    validate_session_for_publish,
)

official_results_bp = Blueprint("official_results", __name__, url_prefix="/admin/results")

PUBLISHER_ROLES = ("super_admin", "school_admin", "vice_principal")


def _parse_ist_dt_local(val: str):
    raw = (val or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"):
        try:
            dt_ist = datetime.strptime(raw, fmt)
            return dt_ist - timedelta(hours=5, minutes=30)
        except ValueError:
            continue
    return None


def _is_publisher() -> bool:
    return getattr(current_user, "role_slug", "") in PUBLISHER_ROLES


@official_results_bp.route("/", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def sessions():
    sid = current_school_id()
    check_and_publish_scheduled_sessions(sid, base_url=request.url_root.rstrip("/"))

    if request.method == "POST":
        action = (request.form.get("action") or "").strip()
        if action == "create_session":
            if not _is_publisher():
                flash("Only Campus Admin or Principal can create official result sessions.", "danger")
                return redirect(url_for("official_results.sessions"))
            name = (request.form.get("name") or "").strip()
            class_id = request.form.get("class_id", type=int)
            section_id = request.form.get("section_id", type=int) or None
            academic_year = (request.form.get("academic_year") or (g.school.academic_year_label if g.school else "2026-27")).strip()
            exam_type = (request.form.get("exam_type") or "Terminal").strip()
            rounding_rule = (request.form.get("rounding_rule") or "half_up_2").strip()
            if rounding_rule not in ROUNDING_RULES:
                rounding_rule = "half_up_2"
            grade_scale_raw = (request.form.get("grade_scale_input") or "").strip()
            grade_scale = parse_grade_scale_input(grade_scale_raw)
            sched_dt = _parse_ist_dt_local(request.form.get("scheduled_publish_at"))
            copy_from_id = request.form.get("copy_subjects_from", type=int)

            if not name or not class_id:
                flash("Session name and class are required.", "warning")
                return redirect(url_for("official_results.sessions"))

            sess = ResultSession(
                school_id=sid,
                name=name[:180],
                academic_year=academic_year[:30],
                exam_type=exam_type[:40],
                class_id=class_id,
                section_id=section_id,
                status="Draft",
                grade_scale_json=json.dumps(grade_scale),
                rounding_rule=rounding_rule,
                scheduled_publish_at=sched_dt,
                public_lookup_enabled=bool(request.form.get("public_lookup_enabled")),
                notify_in_app=bool(request.form.get("notify_in_app")),
                notify_whatsapp=bool(request.form.get("notify_whatsapp")),
                notify_email=bool(request.form.get("notify_email")),
                created_by_id=current_user.id,
            )
            db.session.add(sess)
            db.session.flush()

            copied_count = 0
            if copy_from_id:
                src_sess = ResultSession.query.filter_by(id=copy_from_id, school_id=sid).first()
                if src_sess:
                    for idx, s in enumerate(src_sess.subjects, start=1):
                        db.session.add(ResultSubject(
                            session_id=sess.id,
                            subject_id=s.subject_id,
                            subject_name=s.subject_name,
                            subject_code=s.subject_code,
                            max_marks=s.max_marks,
                            passing_marks=s.passing_marks,
                            display_order=idx,
                            teacher_user_id=s.teacher_user_id,
                        ))
                        copied_count += 1
            else:
                # Auto-populate school subjects if selected
                selected_subj_ids = request.form.getlist("subject_ids")
                for idx, sub_id_str in enumerate(selected_subj_ids, start=1):
                    try:
                        sub_obj = Subject.query.filter_by(id=int(sub_id_str), school_id=sid).first()
                    except ValueError:
                        sub_obj = None
                    if sub_obj:
                        db.session.add(ResultSubject(
                            session_id=sess.id,
                            subject_id=sub_obj.id,
                            subject_name=sub_obj.name,
                            subject_code=sub_obj.code or "",
                            max_marks=float(sub_obj.max_marks or 100),
                            passing_marks=float(sub_obj.pass_marks or 35),
                            display_order=idx,
                        ))
                        copied_count += 1

            ensure_session_records(sess)
            log_result_audit(
                sess,
                current_user,
                "create_session",
                reason=f"Created session '{sess.name}' with {copied_count} subject(s).",
                new_val={"status": "Draft", "class_id": class_id, "section_id": section_id, "exam_type": exam_type},
            )
            db.session.commit()
            flash(f"Result session '{sess.name}' created as Draft. Configure subjects & enter marks.", "success")
            return redirect(url_for("official_results.session_detail", session_id=sess.id))

        elif action == "delete_session":
            if not _is_publisher():
                flash("Only Campus Admin or Principal can delete draft result sessions.", "danger")
                return redirect(url_for("official_results.sessions"))
            sess_id = request.form.get("session_id", type=int)
            sess = ResultSession.query.filter_by(id=sess_id, school_id=sid).first()
            if sess:
                if sess.status in ("Published", "Locked"):
                    flash("Cannot delete a Published or Locked result session. Unpublish it first if needed.", "danger")
                else:
                    ResultAuditLog.query.filter_by(session_id=sess.id).delete()
                    title = sess.name
                    db.session.delete(sess)
                    db.session.commit()
                    flash(f"Deleted draft session '{title}'.", "info")
            return redirect(url_for("official_results.sessions"))

    status_filter = (request.args.get("status") or "all").strip()
    q = ResultSession.query.filter_by(school_id=sid)
    if status_filter != "all":
        q = q.filter_by(status=status_filter)
    session_list = q.order_by(ResultSession.created_at.desc()).all()

    classes = SchoolClass.query.filter_by(school_id=sid, is_archived=False).order_by(SchoolClass.numeric_order).all()
    sections = Section.query.filter_by(school_id=sid, is_archived=False).order_by(Section.class_id, Section.name).all()
    subjects = Subject.query.filter_by(school_id=sid).order_by(Subject.name).all()
    all_sessions = ResultSession.query.filter_by(school_id=sid).order_by(ResultSession.created_at.desc()).all()

    default_scale_str = ", ".join(f"{b['grade']}:{int(b['min_pct'])}" for b in DEFAULT_GRADE_SCALE)
    return render_template(
        "admin/results/sessions.html",
        sessions=session_list,
        all_sessions=all_sessions,
        classes=classes,
        sections=sections,
        subjects=subjects,
        rounding_rules=ROUNDING_RULES,
        default_scale_str=default_scale_str,
        status_filter=status_filter,
        is_publisher=_is_publisher(),
    )


@official_results_bp.route("/<int:session_id>", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def session_detail(session_id):
    sid = current_school_id()
    check_and_publish_scheduled_sessions(sid, base_url=request.url_root.rstrip("/"))
    sess = ResultSession.query.filter_by(id=session_id, school_id=sid).first_or_404()

    if request.method == "POST":
        action = (request.form.get("action") or "").strip()

        if action == "add_subject":
            if sess.is_marks_locked or not _is_publisher():
                flash("Subjects can only be modified by Admin/Principal while session is Draft or Under Review.", "warning")
                return redirect(url_for("official_results.session_detail", session_id=sess.id))
            subj_id = request.form.get("subject_id", type=int) or None
            subj_name = (request.form.get("subject_name") or "").strip()
            if subj_id and not subj_name:
                so = Subject.query.filter_by(id=subj_id, school_id=sid).first()
                if so:
                    subj_name = so.name
            if not subj_name:
                flash("Subject name is required.", "warning")
                return redirect(url_for("official_results.session_detail", session_id=sess.id))
            max_m = max(1.0, request.form.get("max_marks", 100.0, type=float) or 100.0)
            pass_m = max(0.0, min(max_m, request.form.get("passing_marks", 35.0, type=float) or 35.0))
            teacher_id = request.form.get("teacher_user_id", type=int) or None
            db.session.add(ResultSubject(
                session_id=sess.id,
                subject_id=subj_id,
                subject_name=subj_name[:120],
                subject_code=(request.form.get("subject_code") or "").strip()[:30],
                max_marks=max_m,
                passing_marks=pass_m,
                display_order=len(sess.subjects) + 1,
                teacher_user_id=teacher_id,
            ))
            db.session.flush()
            recompute_session_results(sess)
            log_result_audit(sess, current_user, "add_subject", reason=f"Added subject {subj_name} (Max {max_m:g}, Pass {pass_m:g}).")
            db.session.commit()
            flash(f"Added subject '{subj_name}'.", "success")

        elif action == "delete_subject":
            if sess.is_marks_locked or not _is_publisher():
                flash("Cannot remove subjects after publishing.", "warning")
                return redirect(url_for("official_results.session_detail", session_id=sess.id))
            rsub_id = request.form.get("result_subject_id", type=int)
            rsub = ResultSubject.query.filter_by(id=rsub_id, session_id=sess.id).first()
            if rsub:
                StudentSubjectMark.query.filter_by(result_subject_id=rsub.id).delete()
                sname = rsub.subject_name
                db.session.delete(rsub)
                db.session.flush()
                recompute_session_results(sess)
                log_result_audit(sess, current_user, "delete_subject", reason=f"Removed subject {sname}.")
                db.session.commit()
                flash(f"Removed subject '{sname}'.", "info")

        elif action == "copy_subjects":
            if sess.is_marks_locked or not _is_publisher():
                flash("Cannot modify subjects after publishing.", "warning")
                return redirect(url_for("official_results.session_detail", session_id=sess.id))
            src_id = request.form.get("source_session_id", type=int)
            src = ResultSession.query.filter_by(id=src_id, school_id=sid).first()
            if src and src.id != sess.id:
                existing_names = {s.subject_name.lower() for s in sess.subjects}
                added = 0
                for s in src.subjects:
                    if s.subject_name.lower() not in existing_names:
                        db.session.add(ResultSubject(
                            session_id=sess.id,
                            subject_id=s.subject_id,
                            subject_name=s.subject_name,
                            subject_code=s.subject_code,
                            max_marks=s.max_marks,
                            passing_marks=s.passing_marks,
                            display_order=len(sess.subjects) + added + 1,
                            teacher_user_id=s.teacher_user_id,
                        ))
                        added += 1
                db.session.flush()
                recompute_session_results(sess)
                log_result_audit(sess, current_user, "copy_subjects", reason=f"Copied {added} subject(s) from '{src.name}'.")
                db.session.commit()
                flash(f"Copied {added} subject(s) from '{src.name}'.", "success")

        elif action == "move_under_review":
            if not _is_publisher():
                flash("Only Admin/Principal can change session status.", "danger")
                return redirect(url_for("official_results.session_detail", session_id=sess.id))
            if sess.status == "Draft":
                old_st = sess.status
                sess.status = "Under Review"
                recompute_session_results(sess)
                log_result_audit(sess, current_user, "status_change", reason="Moved to Under Review", old_val={"status": old_st}, new_val={"status": "Under Review"})
                db.session.commit()
                flash("Session moved to Under Review. Verify validation checklist before publishing.", "info")

        elif action == "publish_now":
            if not _is_publisher():
                flash("Only Campus Admin or Principal can publish official results.", "danger")
                return redirect(url_for("official_results.session_detail", session_id=sess.id))
            recompute_session_results(sess)
            val = validate_session_for_publish(sess)
            if not val["can_publish"]:
                flash("Cannot publish: " + " ".join(val["blocking_errors"]), "danger")
                return redirect(url_for("official_results.session_detail", session_id=sess.id))
            old_st = sess.status
            sess.status = "Published"
            sess.published_at = datetime.utcnow()
            sess.published_by_id = current_user.id
            sess.unpublished_at = None
            sess.unpublish_reason = ""
            # Reset seen_at on fresh publish so dashboard banner appears for students
            if old_st in ("Draft", "Under Review"):
                for rec in sess.records:
                    rec.seen_at = None
            log_result_audit(
                sess,
                current_user,
                "publish",
                reason=request.form.get("reason", "").strip() or "Published official results to students.",
                old_val={"status": old_st},
                new_val={"status": "Published"},
            )
            sent = dispatch_publish_notifications(g.school, sess, base_url=request.url_root.rstrip("/"))
            try:
                from app.services.messaging.notification_service import notify_class_students
                notify_class_students(
                    sid,
                    sess.section_id,
                    f"Result Published: {sess.title}",
                    f"Official results for {sess.title} ({sess.class_label}) are now available in your portal.",
                    category="result",
                    link="/student?tab=results",
                    send_email_copy=False,
                )
            except Exception:
                pass
            sess.notifications_sent_at = datetime.utcnow()
            db.session.commit()
            flash(
                f"Official results published! Students in {sess.class_label} can now view their result "
                f"(In-app notice: {'Yes' if sent['in_app'] else 'No'}, WhatsApp: {sent['whatsapp']}, Email: {sent['email']}).",
                "success",
            )

        elif action == "schedule_publish":
            if not _is_publisher():
                flash("Only Campus Admin or Principal can schedule publication.", "danger")
                return redirect(url_for("official_results.session_detail", session_id=sess.id))
            dt_utc = _parse_ist_dt_local(request.form.get("scheduled_publish_at"))
            if not dt_utc:
                flash("Enter a valid publish date & time (IST).", "warning")
            else:
                sess.scheduled_publish_at = dt_utc
                if sess.status == "Draft":
                    sess.status = "Under Review"
                log_result_audit(sess, current_user, "schedule_publish", reason="Scheduled automatic publish.", new_val={"scheduled_publish_at_utc": dt_utc.isoformat()})
                db.session.commit()
                flash("Publish schedule saved. Results will automatically publish at the scheduled IST time.", "success")

        elif action == "unpublish":
            if not _is_publisher():
                flash("Only Campus Admin or Principal can unpublish results.", "danger")
                return redirect(url_for("official_results.session_detail", session_id=sess.id))
            reason = (request.form.get("reason") or "").strip()
            if len(reason) < 3:
                flash("A reason (at least 3 characters) is required to unpublish results.", "warning")
                return redirect(url_for("official_results.session_detail", session_id=sess.id))
            old_st = sess.status
            sess.status = "Under Review"
            sess.unpublished_at = datetime.utcnow()
            sess.unpublish_reason = reason[:300]
            sess.scheduled_publish_at = None
            log_result_audit(sess, current_user, "unpublish", reason=reason, old_val={"status": old_st}, new_val={"status": "Under Review"})
            db.session.commit()
            flash("Results unpublished and hidden from students and public lookup.", "warning")

        elif action == "lock_session":
            if not _is_publisher():
                flash("Only Campus Admin or Principal can lock a published session.", "danger")
                return redirect(url_for("official_results.session_detail", session_id=sess.id))
            if sess.status != "Published":
                flash("Only Published sessions can be Locked.", "warning")
            else:
                sess.status = "Locked"
                sess.locked_at = datetime.utcnow()
                sess.locked_by_id = current_user.id
                log_result_audit(sess, current_user, "lock", reason="Session permanently locked after verification.", old_val={"status": "Published"}, new_val={"status": "Locked"})
                db.session.commit()
                flash("Result session locked. Only audited Admin Corrections are permitted.", "success")

        elif action == "update_settings":
            if not _is_publisher():
                flash("Only Admin/Principal can update session settings.", "danger")
                return redirect(url_for("official_results.session_detail", session_id=sess.id))
            sess.public_lookup_enabled = bool(request.form.get("public_lookup_enabled"))
            sess.notify_in_app = bool(request.form.get("notify_in_app"))
            sess.notify_whatsapp = bool(request.form.get("notify_whatsapp"))
            sess.notify_email = bool(request.form.get("notify_email"))
            if not sess.is_marks_locked:
                rr = (request.form.get("rounding_rule") or sess.rounding_rule).strip()
                if rr in ROUNDING_RULES:
                    sess.rounding_rule = rr
                gs_raw = (request.form.get("grade_scale_input") or "").strip()
                if gs_raw:
                    sess.grade_scale_json = json.dumps(parse_grade_scale_input(gs_raw))
                recompute_session_results(sess)
            log_result_audit(sess, current_user, "update_settings", reason="Updated session publish/public/notification settings.")
            db.session.commit()
            flash("Session settings saved.", "success")

        return redirect(url_for("official_results.session_detail", session_id=sess.id))

    analytics = recompute_session_results(sess)
    db.session.commit()
    validation = validate_session_for_publish(sess)
    records = sorted(
        sess.records,
        key=lambda r: (r.class_rank or 9999, -(r.percentage or 0), r.student.roll_number if r.student else ""),
    )
    audit_logs = (
        ResultAuditLog.query.filter_by(session_id=sess.id)
        .order_by(ResultAuditLog.created_at.desc())
        .limit(50)
        .all()
    )
    subjects_catalog = Subject.query.filter_by(school_id=sid).order_by(Subject.name).all()
    teachers = (
        User.query.filter_by(school_id=sid, is_active=True)
        .order_by(User.full_name.asc())
        .all()
    )
    other_sessions = (
        ResultSession.query.filter(ResultSession.school_id == sid, ResultSession.id != sess.id)
        .order_by(ResultSession.created_at.desc())
        .all()
    )
    scale_str = ", ".join(f"{b['grade']}:{int(b['min_pct'])}" for b in sess.grade_scale)

    return render_template(
        "admin/results/session_detail.html",
        session_obj=sess,
        records=records,
        analytics=analytics,
        validation=validation,
        audit_logs=audit_logs,
        subjects_catalog=subjects_catalog,
        teachers=teachers,
        other_sessions=other_sessions,
        rounding_rules=ROUNDING_RULES,
        scale_str=scale_str,
        is_publisher=_is_publisher(),
    )


def _serialize_student_record(rec, subjects):
    st = rec.student
    m_map = rec.marks_by_subject_id
    marks_out = {}
    missing_subjects = []
    for s in subjects:
        m = m_map.get(s.id)
        if not m or (not m.is_absent and not m.is_exempt and m.marks_obtained is None):
            missing_subjects.append(s.subject_name)
        val = (
            "AB" if (m and m.is_absent)
            else ("EX" if (m and m.is_exempt)
                  else (("%g" % m.marks_obtained) if (m and m.marks_obtained is not None) else ""))
        )
        marks_out[str(s.id)] = {
            "value": val,
            "grace_marks": float(m.grace_marks or 0) if m else 0.0,
            "grace_reason": (m.grace_reason or "") if m else "",
            "teacher_remark": (m.teacher_remark or "") if m else "",
            "is_absent": bool(m.is_absent) if m else False,
            "is_exempt": bool(m.is_exempt) if m else False,
        }
    u = st.user if st else None
    full_name = st.full_name if st else "Student"
    parts = [p for p in full_name.split() if p]
    initials = ((parts[0][0] + parts[-1][0]).upper() if len(parts) >= 2 else (full_name[:2].upper() if full_name else "ST"))
    photo_url = (u.photo_url if (u and getattr(u, "photo_url", "")) else (("/" + st.photo_path.lstrip("/")) if (st and getattr(st, "photo_path", "")) else ""))
    return {
        "record_id": rec.id,
        "student_id": rec.student_id,
        "roll_number": (st.roll_number or "") if st else "",
        "admission_no": (st.admission_no or "") if st else "",
        "full_name": full_name,
        "initials": initials,
        "photo_url": photo_url,
        "class_section": (st.class_section if st else ""),
        "overall_remarks": rec.overall_remarks or "",
        "attendance_present": rec.attendance_present,
        "attendance_total": rec.attendance_total,
        "total_obtained": float(rec.total_obtained or 0),
        "total_max": float(rec.total_max or 0),
        "percentage": float(rec.percentage or 0),
        "grade": rec.grade or "—",
        "division": rec.division or "",
        "result_status": rec.result_status or "Incomplete",
        "class_rank": rec.class_rank,
        "version": int(rec.version or 1),
        "is_updated": bool(rec.is_updated),
        "marks": marks_out,
        "missing_subjects": missing_subjects,
        "is_complete": len(subjects) > 0 and len(missing_subjects) == 0,
    }


@official_results_bp.route("/<int:session_id>/marks", methods=["GET"])
@roles_required("school_admin", "vice_principal", "teacher")
def marks_grid(session_id):
    sid = current_school_id()
    sess = ResultSession.query.filter_by(id=session_id, school_id=sid).first_or_404()
    analytics = recompute_session_results(sess)
    validation = validate_session_for_publish(sess)
    db.session.commit()

    records = sorted(
        sess.records,
        key=lambda r: (r.student.roll_number if r.student else "", r.student.full_name if r.student else ""),
    )
    subjects = list(sess.subjects)
    editable_subject_ids = {s.id for s in subjects if can_teacher_edit_subject(current_user, sess, s)}

    students_payload = [_serialize_student_record(r, subjects) for r in records]
    subjects_payload = [
        {
            "id": s.id,
            "name": s.subject_name,
            "code": s.subject_code or "",
            "max_marks": float(s.max_marks),
            "passing_marks": float(s.passing_marks),
            "can_edit": (not sess.is_marks_locked) and (s.id in editable_subject_ids),
        }
        for s in subjects
    ]

    return render_template(
        "admin/results/marks_grid.html",
        session_obj=sess,
        records=records,
        subjects=subjects,
        analytics=analytics,
        validation=validation,
        editable_subject_ids=editable_subject_ids,
        is_publisher=_is_publisher(),
        students_payload=students_payload,
        subjects_payload=subjects_payload,
        grade_scale=sess.grade_scale,
        initial_record_id=request.args.get("record_id", type=int),
    )


@official_results_bp.route("/<int:session_id>/marks/save-student", methods=["POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def marks_save_student(session_id):
    """Atomically validate and save all subjects + grace + remarks for ONE student (used by Save & Next)."""
    sid = current_school_id()
    sess = ResultSession.query.filter_by(id=session_id, school_id=sid).first_or_404()
    if sess.is_marks_locked:
        return jsonify({"ok": False, "error": "Marks are locked after publication. Use the Correction flow instead."}), 403

    data = request.get_json(silent=True) or {}
    record_id = data.get("record_id")
    rec = StudentResultRecord.query.filter_by(id=record_id, session_id=sess.id, school_id=sid).first()
    if not rec:
        return jsonify({"ok": False, "error": "Student record not found."}), 404

    subjects = list(sess.subjects)
    subj_map = {s.id: s for s in subjects}
    entries = data.get("entries") or []
    field_errors = {}

    # Pass 1: validate all entries before mutating
    parsed_entries = []
    for item in entries:
        rsub_id = item.get("result_subject_id")
        rsub = subj_map.get(rsub_id)
        if not rsub or not can_teacher_edit_subject(current_user, sess, rsub):
            continue
        raw_val = str(item.get("value", "") or "").strip()
        grace_raw = str(item.get("grace_marks", 0) or "0").strip()
        grace_reason = str(item.get("grace_reason", "") or "").strip()[:255]
        up = raw_val.upper()
        if up in ("AB", "ABSENT"):
            parsed_entries.append((rsub, "AB", 0.0, 0.0, ""))
        elif up in ("EX", "EXEMPT"):
            parsed_entries.append((rsub, "EX", None, 0.0, ""))
        elif raw_val == "":
            parsed_entries.append((rsub, "EMPTY", None, 0.0, ""))
        else:
            try:
                num = float(raw_val)
            except ValueError:
                field_errors[str(rsub.id)] = f"Invalid value '{raw_val}'. Enter 0–{rsub.max_marks:g}, AB, or EX."
                continue
            if num < 0 or num > float(rsub.max_marks):
                field_errors[str(rsub.id)] = f"Must be between 0 and {rsub.max_marks:g}."
                continue
            try:
                gval = max(0.0, float(grace_raw or 0))
            except ValueError:
                field_errors[str(rsub.id)] = "Grace marks must be a valid number."
                continue
            if gval > 0 and not grace_reason:
                field_errors[str(rsub.id)] = "Enter a reason when awarding grace marks."
                continue
            if num + gval > float(rsub.max_marks):
                field_errors[str(rsub.id)] = f"Marks + Grace ({num + gval:g}) exceeds max ({rsub.max_marks:g})."
                continue
            parsed_entries.append((rsub, "NUM", round(num, 2), round(gval, 2), grace_reason if gval > 0 else ""))

    if field_errors:
        first_err = next(iter(field_errors.values()))
        return jsonify({"ok": False, "error": first_err, "field_errors": field_errors}), 400

    # Pass 2: persist cleanly
    changes = []
    for rsub, mode, num_val, gval, greason in parsed_entries:
        m = StudentSubjectMark.query.filter_by(record_id=rec.id, result_subject_id=rsub.id).first()
        if not m:
            m = StudentSubjectMark(
                record_id=rec.id,
                session_id=sess.id,
                result_subject_id=rsub.id,
                student_id=rec.student_id,
            )
            db.session.add(m)
        old_s = (m.marks_obtained, m.grace_marks, m.is_absent, m.is_exempt)
        if mode == "AB":
            m.is_absent, m.is_exempt, m.marks_obtained, m.grace_marks, m.grace_reason = True, False, 0.0, 0.0, ""
        elif mode == "EX":
            m.is_absent, m.is_exempt, m.marks_obtained, m.grace_marks, m.grace_reason = False, True, None, 0.0, ""
        elif mode == "EMPTY":
            m.is_absent, m.is_exempt, m.marks_obtained, m.grace_marks, m.grace_reason = False, False, None, 0.0, ""
        else:
            m.is_absent, m.is_exempt, m.marks_obtained, m.grace_marks, m.grace_reason = False, False, num_val, gval, greason
        m.entered_by_id = current_user.id
        new_s = (m.marks_obtained, m.grace_marks, m.is_absent, m.is_exempt)
        if old_s != new_s:
            changes.append(rsub.subject_name)

    if "overall_remarks" in data:
        rec.overall_remarks = str(data.get("overall_remarks") or "").strip()[:500]

    db.session.flush()
    analytics = recompute_session_results(sess)
    validation = validate_session_for_publish(sess)
    if changes:
        log_result_audit(
            sess,
            current_user,
            "edit_marks",
            reason=f"Saved marks for {', '.join(changes[:6])}",
            student_id=rec.student_id,
            new_val={"subjects": changes, "total": rec.total_obtained, "pct": rec.percentage},
        )
    db.session.commit()

    return jsonify({
        "ok": True,
        "student": _serialize_student_record(rec, subjects),
        "complete_students": validation["complete_students"],
        "total_students": validation["total_students"],
        "summary": {
            "avg_pct": analytics["avg_pct"],
            "highest_pct": analytics["highest_pct"],
            "pass_pct": analytics["pass_pct"],
        },
    })


@official_results_bp.route("/<int:session_id>/marks/autosave", methods=["POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def marks_autosave(session_id):
    sid = current_school_id()
    sess = ResultSession.query.filter_by(id=session_id, school_id=sid).first_or_404()
    if sess.is_marks_locked:
        return jsonify({"ok": False, "error": "Marks are locked after publication. Use the Correction flow instead."}), 403

    data = request.get_json(silent=True) or {}
    record_id = data.get("record_id")
    rec = StudentResultRecord.query.filter_by(id=record_id, session_id=sess.id, school_id=sid).first()
    if not rec:
        return jsonify({"ok": False, "error": "Student record not found."}), 404

    kind = data.get("kind", "mark")
    if kind == "overall_remarks":
        if not _is_publisher() and not any(can_teacher_edit_subject(current_user, sess, s) for s in sess.subjects):
            return jsonify({"ok": False, "error": "Not permitted to edit remarks for this class."}), 403
        old_rem = rec.overall_remarks or ""
        new_rem = str(data.get("overall_remarks", "") or "").strip()[:500]
        rec.overall_remarks = new_rem
        if old_rem != new_rem:
            log_result_audit(sess, current_user, "edit_remarks", student_id=rec.student_id, old_val={"remarks": old_rem}, new_val={"remarks": new_rem})
        db.session.commit()
        return jsonify({"ok": True})

    if kind == "attendance":
        if not _is_publisher() and not any(can_teacher_edit_subject(current_user, sess, s) for s in sess.subjects):
            return jsonify({"ok": False, "error": "Not permitted."}), 403
        ap = data.get("attendance_present")
        at = data.get("attendance_total")
        rec.attendance_present = int(ap) if str(ap or "").strip() != "" else None
        rec.attendance_total = int(at) if str(at or "").strip() != "" else None
        db.session.commit()
        return jsonify({"ok": True})

    rsub_id = data.get("result_subject_id")
    rsub = ResultSubject.query.filter_by(id=rsub_id, session_id=sess.id).first()
    if not rsub:
        return jsonify({"ok": False, "error": "Subject not found in this session."}), 404
    if not can_teacher_edit_subject(current_user, sess, rsub):
        return jsonify({"ok": False, "error": f"Permission denied: you are not assigned to {rsub.subject_name}."}), 403

    m = StudentSubjectMark.query.filter_by(record_id=rec.id, result_subject_id=rsub.id).first()
    if not m:
        m = StudentSubjectMark(
            record_id=rec.id,
            session_id=sess.id,
            result_subject_id=rsub.id,
            student_id=rec.student_id,
        )
        db.session.add(m)

    old_state = {
        "marks": m.marks_obtained,
        "grace": m.grace_marks,
        "absent": m.is_absent,
        "exempt": m.is_exempt,
    }

    raw_val = str(data.get("value", "") or "").strip()
    grace_raw = str(data.get("grace_marks", m.grace_marks if m.grace_marks is not None else 0) or "0").strip()
    grace_reason = str(data.get("grace_reason", m.grace_reason or "") or "").strip()[:255]
    teacher_remark = str(data.get("teacher_remark", m.teacher_remark or "") or "").strip()[:255]

    up = raw_val.upper()
    if up in ("AB", "ABSENT"):
        m.is_absent = True
        m.is_exempt = False
        m.marks_obtained = 0.0
        m.grace_marks = 0.0
        m.grace_reason = ""
    elif up in ("EX", "EXEMPT"):
        m.is_exempt = True
        m.is_absent = False
        m.marks_obtained = None
        m.grace_marks = 0.0
        m.grace_reason = ""
    elif raw_val == "":
        m.is_absent = False
        m.is_exempt = False
        m.marks_obtained = None
        m.grace_marks = 0.0
        m.grace_reason = ""
    else:
        try:
            num = float(raw_val)
        except ValueError:
            return jsonify({"ok": False, "error": f"Invalid marks '{raw_val}'. Enter a number, AB, or EX."}), 400
        if num < 0 or num > float(rsub.max_marks):
            return jsonify({"ok": False, "error": f"Marks {num:g} exceed maximum ({rsub.max_marks:g}) or are negative."}), 400
        try:
            grace_val = max(0.0, float(grace_raw or 0))
        except ValueError:
            grace_val = 0.0
        if grace_val > 0 and not grace_reason:
            return jsonify({"ok": False, "error": "Please enter a reason when awarding grace marks."}), 400
        if num + grace_val > float(rsub.max_marks):
            return jsonify({"ok": False, "error": f"Marks + Grace ({num + grace_val:g}) cannot exceed max ({rsub.max_marks:g})."}), 400
        m.is_absent = False
        m.is_exempt = False
        m.marks_obtained = round(num, 2)
        m.grace_marks = round(grace_val, 2)
        m.grace_reason = grace_reason if grace_val > 0 else ""

    m.teacher_remark = teacher_remark
    m.entered_by_id = current_user.id
    db.session.flush()
    analytics = recompute_session_results(sess)

    new_state = {
        "marks": m.marks_obtained,
        "grace": m.grace_marks,
        "absent": m.is_absent,
        "exempt": m.is_exempt,
    }
    if old_state != new_state:
        log_result_audit(
            sess,
            current_user,
            "edit_marks",
            reason=f"{rsub.subject_name}",
            student_id=rec.student_id,
            old_val=old_state,
            new_val=new_state,
        )
    db.session.commit()

    return jsonify({
        "ok": True,
        "record": {
            "id": rec.id,
            "total_obtained": rec.total_obtained,
            "total_max": rec.total_max,
            "percentage": rec.percentage,
            "grade": rec.grade,
            "division": rec.division,
            "result_status": rec.result_status,
            "class_rank": rec.class_rank,
        },
        "summary": {
            "avg_pct": analytics["avg_pct"],
            "highest_pct": analytics["highest_pct"],
            "pass_pct": analytics["pass_pct"],
            "pass_count": analytics["pass_count"],
            "fail_count": analytics["fail_count"],
        },
    })


@official_results_bp.route("/<int:session_id>/marks/import", methods=["POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def marks_import(session_id):
    sid = current_school_id()
    sess = ResultSession.query.filter_by(id=session_id, school_id=sid).first_or_404()
    if sess.is_marks_locked:
        flash("Marks are locked after publishing. Unpublish or use Correction flow.", "danger")
        return redirect(url_for("official_results.marks_grid", session_id=sess.id))

    f = request.files.get("marks_file")
    if not f or not f.filename:
        flash("Please choose a CSV or Excel (.xlsx) file to import.", "warning")
        return redirect(url_for("official_results.marks_grid", session_id=sess.id))

    allowed_ids = None
    if not _is_publisher():
        allowed_ids = {s.id for s in sess.subjects if can_teacher_edit_subject(current_user, sess, s)}

    res = import_marks_from_file(sess, f, current_user, allowed_subject_ids=allowed_ids)
    if res["errors"]:
        preview_errs = " | ".join(res["errors"][:5])
        more = f" (+{len(res['errors']) - 5} more)" if len(res["errors"]) > 5 else ""
        flash(
            f"Imported {res['imported_cells']} cell(s) across {res['updated_students']} student(s) with {len(res['errors'])} error(s): {preview_errs}{more}",
            "warning",
        )
    else:
        flash(f"Successfully imported {res['imported_cells']} mark cell(s) across {res['updated_students']} student(s).", "success")
    return redirect(url_for("official_results.marks_grid", session_id=sess.id))


@official_results_bp.route("/<int:session_id>/marks/template", methods=["GET"])
@roles_required("school_admin", "vice_principal", "teacher")
def marks_template(session_id):
    sid = current_school_id()
    sess = ResultSession.query.filter_by(id=session_id, school_id=sid).first_or_404()
    csv_data = generate_marks_template_csv(sess)
    return Response(
        csv_data,
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=marks_template_session_{sess.id}.csv"},
    )


@official_results_bp.route("/<int:session_id>/export", methods=["GET"])
@roles_required("school_admin", "vice_principal", "teacher")
def export_backup(session_id):
    sid = current_school_id()
    sess = ResultSession.query.filter_by(id=session_id, school_id=sid).first_or_404()
    recompute_session_results(sess)
    db.session.commit()
    csv_data = export_session_backup_csv(sess)
    return Response(
        csv_data,
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=official_results_session_{sess.id}_backup.csv"},
    )


@official_results_bp.route("/<int:session_id>/correction/<int:record_id>", methods=["POST"])
@roles_required("school_admin", "vice_principal")
def apply_correction(session_id, record_id):
    """Post-publish audited Correction flow: snapshots previous version, marks record Updated, recomputes ranks."""
    sid = current_school_id()
    sess = ResultSession.query.filter_by(id=session_id, school_id=sid).first_or_404()
    rec = StudentResultRecord.query.filter_by(id=record_id, session_id=sess.id, school_id=sid).first_or_404()

    reason = (request.form.get("reason") or "").strip()
    if len(reason) < 3:
        flash("A detailed correction reason (min 3 characters) is required for audit trail.", "warning")
        return redirect(url_for("official_results.marks_grid", session_id=sess.id))

    old_snap = snapshot_record(rec)
    m_map = rec.marks_by_subject_id

    for rsub in sess.subjects:
        raw_val = (request.form.get(f"sub_{rsub.id}") or "").strip()
        grace_raw = (request.form.get(f"grace_{rsub.id}") or "0").strip()
        grace_reason = (request.form.get(f"grace_reason_{rsub.id}") or "").strip()[:255]
        remark = (request.form.get(f"remark_{rsub.id}") or "").strip()[:255]
        if raw_val == "" and f"sub_{rsub.id}" not in request.form:
            continue

        m = m_map.get(rsub.id)
        if not m:
            m = StudentSubjectMark(
                record_id=rec.id,
                session_id=sess.id,
                result_subject_id=rsub.id,
                student_id=rec.student_id,
            )
            db.session.add(m)
            m_map[rsub.id] = m

        up = raw_val.upper()
        if up in ("AB", "ABSENT"):
            m.is_absent = True
            m.is_exempt = False
            m.marks_obtained = 0.0
            m.grace_marks = 0.0
        elif up in ("EX", "EXEMPT"):
            m.is_exempt = True
            m.is_absent = False
            m.marks_obtained = None
            m.grace_marks = 0.0
        elif raw_val != "":
            try:
                num = float(raw_val)
            except ValueError:
                flash(f"Invalid marks '{raw_val}' for {rsub.subject_name}.", "danger")
                return redirect(url_for("official_results.marks_grid", session_id=sess.id))
            if num < 0 or num > float(rsub.max_marks):
                flash(f"Marks {num:g} exceed max ({rsub.max_marks:g}) for {rsub.subject_name}.", "danger")
                return redirect(url_for("official_results.marks_grid", session_id=sess.id))
            try:
                gv = max(0.0, float(grace_raw or 0))
            except ValueError:
                gv = 0.0
            if num + gv > float(rsub.max_marks):
                flash(f"Marks + Grace exceed max ({rsub.max_marks:g}) for {rsub.subject_name}.", "danger")
                return redirect(url_for("official_results.marks_grid", session_id=sess.id))
            m.is_absent = False
            m.is_exempt = False
            m.marks_obtained = round(num, 2)
            m.grace_marks = round(gv, 2)
            m.grace_reason = grace_reason if gv > 0 else ""
        if f"remark_{rsub.id}" in request.form:
            m.teacher_remark = remark
        m.entered_by_id = current_user.id

    if "overall_remarks" in request.form:
        rec.overall_remarks = (request.form.get("overall_remarks") or "").strip()[:500]

    hist = rec.version_history
    hist.append(old_snap)
    rec.snapshot_history_json = json.dumps(hist[-25:])
    rec.version = int(rec.version or 1) + 1
    rec.is_updated = True
    rec.last_corrected_at = datetime.utcnow()
    rec.seen_at = None  # Re-notify student on dashboard that result was updated

    db.session.flush()
    recompute_session_results(sess)
    new_snap = snapshot_record(rec)

    log_result_audit(
        sess,
        current_user,
        "correction",
        reason=reason,
        student_id=rec.student_id,
        old_val=old_snap,
        new_val=new_snap,
    )
    db.session.commit()
    flash(f"Correction v{rec.version} saved for {rec.student.full_name}. Student will see an 'Updated' badge.", "success")
    return redirect(url_for("official_results.marks_grid", session_id=sess.id))


@official_results_bp.route("/<int:session_id>/preview/<int:record_id>", methods=["GET"])
@roles_required("school_admin", "vice_principal", "teacher")
def preview_card(session_id, record_id):
    sid = current_school_id()
    sess = ResultSession.query.filter_by(id=session_id, school_id=sid).first_or_404()
    rec = StudentResultRecord.query.filter_by(id=record_id, session_id=sess.id, school_id=sid).first_or_404()
    verify_url = url_for("public_results.verify_result", token=rec.verify_token, _external=True)
    return render_template(
        "admin/results/preview_card.html",
        session_obj=sess,
        record=rec,
        verify_url=verify_url,
    )


@official_results_bp.route("/<int:session_id>/pdf/<int:record_id>", methods=["GET"])
@roles_required("school_admin", "vice_principal", "teacher")
def download_student_pdf(session_id, record_id):
    sid = current_school_id()
    sess = ResultSession.query.filter_by(id=session_id, school_id=sid).first_or_404()
    rec = StudentResultRecord.query.filter_by(id=record_id, session_id=sess.id, school_id=sid).first_or_404()
    verify_url = url_for("public_results.verify_result", token=rec.verify_token, _external=True)
    pdf_bytes = generate_official_report_card_pdf(g.school, sess, rec, verify_url)
    roll = (rec.student.roll_number if rec.student else str(rec.student_id)).replace("/", "-")
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=ReportCard_{roll}_Session{sess.id}.pdf"},
    )


@official_results_bp.route("/<int:session_id>/bulk-pdf", methods=["GET"])
@roles_required("school_admin", "vice_principal")
def download_bulk_zip(session_id):
    sid = current_school_id()
    sess = ResultSession.query.filter_by(id=session_id, school_id=sid).first_or_404()
    recompute_session_results(sess)
    db.session.commit()
    zip_bytes = generate_bulk_report_cards_zip(
        g.school,
        sess,
        lambda tok: url_for("public_results.verify_result", token=tok, _external=True),
    )
    return Response(
        zip_bytes,
        mimetype="application/zip",
        headers={"Content-Disposition": f"attachment; filename=ReportCards_Session_{sess.id}.zip"},
    )
