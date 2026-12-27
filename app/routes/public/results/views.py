from datetime import datetime
from flask import (
    Blueprint,
    Response,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required
from app.core.runtime.extensions import db
from app.core.security.decorators import current_school_id
from app.models import Parent, Student, StudentParent
from app.models.results import ResultSession, StudentResultRecord
from app.services.results import (
    check_and_publish_scheduled_sessions,
    generate_official_report_card_pdf,
)

public_results_bp = Blueprint("public_results", __name__)


def _resolve_logged_in_student(sid: int):
    if not current_user.is_authenticated:
        return None
    if current_user.role_slug == "student":
        return Student.query.filter_by(school_id=sid, user_id=current_user.id).first()
    return None


@public_results_bp.route("/student/results", methods=["GET"])
@login_required
def student_results_list():
    if current_user.role_slug != "student":
        abort(403)
    sid = current_school_id()
    check_and_publish_scheduled_sessions(sid, base_url=request.url_root.rstrip("/"))
    st = _resolve_logged_in_student(sid)
    if not st:
        flash("No enrolled student record found for your account.", "warning")
        return redirect(url_for("portals.student_dashboard"))

    # STRICT: ONLY Published or Locked sessions for THIS student's own record!
    records = (
        StudentResultRecord.query.join(ResultSession, StudentResultRecord.session_id == ResultSession.id)
        .filter(
            StudentResultRecord.school_id == sid,
            StudentResultRecord.student_id == st.id,
            ResultSession.status.in_(("Published", "Locked")),
        )
        .order_by(ResultSession.published_at.desc(), ResultSession.id.desc())
        .all()
    )

    # Chronological order for progress trend graph
    trend_points = [
        {
            "label": (r.session.name[:18] + "…") if len(r.session.name) > 19 else r.session.name,
            "full_label": r.session.name,
            "pct": float(r.percentage or 0.0),
            "grade": r.grade,
        }
        for r in reversed(records)
        if r.total_max > 0
    ]

    return render_template(
        "portals/results/list.html",
        student=st,
        records=records,
        trend_points=trend_points,
    )


@public_results_bp.route("/student/results/<int:session_id>", methods=["GET"])
@login_required
def student_result_detail(session_id):
    if current_user.role_slug != "student":
        abort(403)
    sid = current_school_id()
    check_and_publish_scheduled_sessions(sid, base_url=request.url_root.rstrip("/"))
    st = _resolve_logged_in_student(sid)
    if not st:
        abort(403)

    # IDOR-proof & Draft-proof: must belong to THIS student AND session must be Published/Locked
    rec = (
        StudentResultRecord.query.join(ResultSession, StudentResultRecord.session_id == ResultSession.id)
        .filter(
            StudentResultRecord.school_id == sid,
            StudentResultRecord.student_id == st.id,
            StudentResultRecord.session_id == session_id,
            ResultSession.status.in_(("Published", "Locked")),
        )
        .first()
    )
    if not rec:
        abort(404)

    # Mark seen so dashboard "Result Announced" banner clears once opened
    if rec.seen_at is None:
        rec.seen_at = datetime.utcnow()
        db.session.commit()

    return render_template(
        "portals/results/detail.html",
        student=st,
        session_obj=rec.session,
        record=rec,
        pdf_url=url_for("public_results.student_result_pdf", session_id=session_id),
        back_url=url_for("public_results.student_results_list"),
        is_parent_view=False,
    )


@public_results_bp.route("/student/results/<int:session_id>/pdf", methods=["GET"])
@login_required
def student_result_pdf(session_id):
    if current_user.role_slug != "student":
        abort(403)
    sid = current_school_id()
    st = _resolve_logged_in_student(sid)
    if not st:
        abort(403)

    rec = (
        StudentResultRecord.query.join(ResultSession, StudentResultRecord.session_id == ResultSession.id)
        .filter(
            StudentResultRecord.school_id == sid,
            StudentResultRecord.student_id == st.id,
            StudentResultRecord.session_id == session_id,
            ResultSession.status.in_(("Published", "Locked")),
        )
        .first()
    )
    if not rec:
        abort(404)

    verify_url = url_for("public_results.verify_result", token=rec.verify_token, _external=True)
    pdf_bytes = generate_official_report_card_pdf(g.school, rec.session, rec, verify_url)
    roll = (st.roll_number or str(st.id)).replace("/", "-")
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=Official_ReportCard_{roll}_{rec.session.id}.pdf"},
    )


def _verify_parent_owns_student(sid: int, student_id: int):
    parent = Parent.query.filter_by(school_id=sid, user_id=current_user.id).first()
    if not parent:
        return None
    link = StudentParent.query.filter_by(parent_id=parent.id, student_id=student_id).first()
    if not link:
        return None
    return Student.query.filter_by(id=student_id, school_id=sid).first()


@public_results_bp.route("/parent/results/<int:student_id>/<int:session_id>", methods=["GET"])
@login_required
def parent_result_detail(student_id, session_id):
    if current_user.role_slug != "parent":
        abort(403)
    sid = current_school_id()
    check_and_publish_scheduled_sessions(sid, base_url=request.url_root.rstrip("/"))
    st = _verify_parent_owns_student(sid, student_id)
    if not st:
        abort(403)

    rec = (
        StudentResultRecord.query.join(ResultSession, StudentResultRecord.session_id == ResultSession.id)
        .filter(
            StudentResultRecord.school_id == sid,
            StudentResultRecord.student_id == st.id,
            StudentResultRecord.session_id == session_id,
            ResultSession.status.in_(("Published", "Locked")),
        )
        .first()
    )
    if not rec:
        abort(404)

    return render_template(
        "portals/results/detail.html",
        student=st,
        session_obj=rec.session,
        record=rec,
        pdf_url=url_for("public_results.parent_result_pdf", student_id=st.id, session_id=session_id),
        back_url=url_for("portals.parent_dashboard"),
        is_parent_view=True,
    )


@public_results_bp.route("/parent/results/<int:student_id>/<int:session_id>/pdf", methods=["GET"])
@login_required
def parent_result_pdf(student_id, session_id):
    if current_user.role_slug != "parent":
        abort(403)
    sid = current_school_id()
    st = _verify_parent_owns_student(sid, student_id)
    if not st:
        abort(403)

    rec = (
        StudentResultRecord.query.join(ResultSession, StudentResultRecord.session_id == ResultSession.id)
        .filter(
            StudentResultRecord.school_id == sid,
            StudentResultRecord.student_id == st.id,
            StudentResultRecord.session_id == session_id,
            ResultSession.status.in_(("Published", "Locked")),
        )
        .first()
    )
    if not rec:
        abort(404)

    verify_url = url_for("public_results.verify_result", token=rec.verify_token, _external=True)
    pdf_bytes = generate_official_report_card_pdf(g.school, rec.session, rec, verify_url)
    roll = (st.roll_number or str(st.id)).replace("/", "-")
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=Official_ReportCard_{roll}_{rec.session.id}.pdf"},
    )


@public_results_bp.route("/results/verify/<string:token>", methods=["GET"])
def verify_result(token):
    """Public QR Code authenticity verification — strictly hides Draft/Unpublished sessions."""
    clean_tok = (token or "").strip()
    rec = (
        StudentResultRecord.query.join(ResultSession, StudentResultRecord.session_id == ResultSession.id)
        .filter(
            StudentResultRecord.verify_token == clean_tok,
            ResultSession.status.in_(("Published", "Locked")),
        )
        .first()
    )
    return render_template(
        "public/results/verify.html",
        record=rec,
        session_obj=rec.session if rec else None,
        student=rec.student if rec else None,
    )


@public_results_bp.route("/results/official", methods=["GET", "POST"])
def public_official_lookup():
    """Public official result lookup — ONLY for admin-enabled Published/Locked sessions, Roll + DOB or Mobile OTP, rate-limited, generic errors."""
    from app.services.messaging.channels import normalize_indian_mobile
    from app.services.messaging.otp_service import request_otp, verify_otp
    from app.services.security.rate_limit_service import (
        format_wait_time,
        get_client_ip,
        is_rate_limited,
        record_rate_hit,
    )

    school = g.school
    sid = school.id if school else None
    if sid:
        check_and_publish_scheduled_sessions(sid, base_url=request.url_root.rstrip("/"))

    enabled_sessions = (
        ResultSession.query.filter(
            ResultSession.school_id == sid,
            ResultSession.status.in_(("Published", "Locked")),
            ResultSession.public_lookup_enabled.is_(True),
        )
        .order_by(ResultSession.published_at.desc(), ResultSession.id.desc())
        .all()
        if sid
        else []
    )

    found_record = None
    error_msg = ""
    otp_sent_msg = ""
    selected_session_id = request.values.get("session_id", type=int)
    roll_input = (request.values.get("roll_number") or "").strip()
    dob_input = (request.values.get("dob") or "").strip()
    mobile_input = (request.values.get("mobile") or "").strip()
    verify_mode = (request.values.get("verify_mode") or "dob").strip()

    GENERIC_ERR = "No matching published result found for the details provided."

    if request.method == "POST" and enabled_sessions:
        ip = get_client_ip()
        rl_key = f"{ip}:{(roll_input or '').lower()[:32]}"
        limited_ip, wait_ip = is_rate_limited("public_result_lookup_ip", ip, limit=10, window_minutes=15)
        limited_key, wait_key = is_rate_limited("public_result_lookup", rl_key, limit=5, window_minutes=15)
        if limited_ip or limited_key:
            wait_s = max(wait_ip, wait_key)
            error_msg = f"Too many lookup attempts. Please wait {format_wait_time(wait_s)} and try again."
        else:
            record_rate_hit("public_result_lookup_ip", ip, ip=ip, commit=False)
            record_rate_hit("public_result_lookup", rl_key, ip=ip, commit=True)

            sess = next((s for s in enabled_sessions if s.id == selected_session_id), None)
            if not sess or not roll_input:
                error_msg = GENERIC_ERR
            else:
                st = (
                    Student.query.filter(
                        Student.school_id == sid,
                        Student.class_id == sess.class_id,
                        db.func.lower(Student.roll_number) == roll_input.lower(),
                    ).first()
                )
                rec = (
                    StudentResultRecord.query.filter_by(
                        school_id=sid, session_id=sess.id, student_id=st.id
                    ).first()
                    if st
                    else None
                )

                if verify_mode == "otp":
                    step = (request.form.get("otp_step") or "send").strip()
                    norm_mob = normalize_indian_mobile(mobile_input)
                    parent_mob = normalize_indian_mobile(
                        st.primary_parent.whatsapp_number
                        if (st and st.primary_parent and st.primary_parent.whatsapp_number)
                        else (st.user.phone if (st and st.user and st.user.phone) else "")
                    )
                    if step == "send":
                        if rec and norm_mob and parent_mob and norm_mob == parent_mob:
                            request_otp(sid, norm_mob, purpose="public_result_lookup", recipient_name=st.full_name)
                        # Always show generic confirmation to prevent enumeration
                        otp_sent_msg = "If the roll number and registered mobile match a published result, a verification OTP has been sent."
                    else:
                        otp_code = (request.form.get("otp_code") or "").strip()
                        if rec and norm_mob and parent_mob and norm_mob == parent_mob and verify_otp(norm_mob, "public_result_lookup", otp_code)[0]:
                            found_record = rec
                        else:
                            error_msg = GENERIC_ERR
                else:
                    # DOB verification
                    dob_ok = False
                    if rec and st and dob_input:
                        st_dob = st.dob or (st.user.dob if st.user else None)
                        if st_dob and st_dob.strftime("%Y-%m-%d") == dob_input:
                            dob_ok = True
                    if dob_ok:
                        found_record = rec
                    else:
                        error_msg = GENERIC_ERR

    return render_template(
        "public/results/lookup.html",
        enabled_sessions=enabled_sessions,
        found_record=found_record,
        error_msg=error_msg,
        otp_sent_msg=otp_sent_msg,
        selected_session_id=selected_session_id,
        roll_input=roll_input,
        dob_input=dob_input,
        mobile_input=mobile_input,
        verify_mode=verify_mode,
    )
