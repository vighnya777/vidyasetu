import csv
import io
from datetime import date, datetime, timedelta
from flask import Blueprint, Response, flash, g, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from app.core.runtime.extensions import db
from app.core.runtime.toggles import get_feature_toggles
from app.models import (
    AttendanceAuditLog,
    AttendanceHoliday,
    AttendanceQRSession,
    AttendanceStaff,
    AttendanceStudent,
    LeaveRequest,
    PeriodAttendance,
    Section,
    Staff,
    Student,
    Subject,
)
from app.services.academic.attendance_service import (
    build_attendance_report,
    create_qr_session,
    fmt_ist,
    get_attendance_dashboard_widgets,
    get_teacher_attendance_dashboard,
    is_holiday_date,
    log_attendance_audit,
    make_qr_data_uri,
    sync_daily_from_period,
)
from app.services.academic.class_service import get_active_sections
from app.services.documents.export_service import generate_excel_bytes
from app.services.documents.pdf_service import generate_generic_table_pdf
from app.services.messaging.channels import send_whatsapp
from app.services.messaging.notification_service import notify_user
from app.services.system.audit_service import log_audit
from app.services.system.scheduler_jobs import send_daily_absence_alerts
from app.core.security.decorators import current_school_id, roles_required

attendance_bp = Blueprint("attendance", __name__, url_prefix="/admin/attendance")


@attendance_bp.route("/", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def index():
    sid = current_school_id()
    sections = get_active_sections(sid)
    if current_user.role_slug == "teacher":
        own = [s for s in sections if s.class_teacher_id == current_user.id]
        if own:
            sections = own

    subjects = Subject.query.filter_by(school_id=sid).order_by(Subject.name).all()
    selected_section_id = request.values.get("section_id", type=int) or (sections[0].id if sections else None)
    selected_subject_id = request.values.get("subject_id", type=int) or (subjects[0].id if subjects else None)
    period_no = request.values.get("period_no", type=int) or 0  # 0 = Daily Roll Call, 1..8 = Lecture Period
    att_date_str = request.values.get("att_date", date.today().isoformat())
    try:
        att_date = datetime.strptime(att_date_str, "%Y-%m-%d").date()
    except Exception:
        att_date = date.today()

    if request.method == "POST" and selected_section_id:
        sec = Section.query.filter_by(id=selected_section_id, school_id=sid).first_or_404()
        if is_holiday_date(sid, att_date, sec.id):
            flash(f"{att_date.strftime('%d %b %Y')} is marked as a Holiday / No-Class day. Unmark holiday first to record attendance.", "warning")
            return redirect(url_for("attendance.index", section_id=selected_section_id, subject_id=selected_subject_id, period_no=period_no, att_date=att_date.isoformat()))

        students = Student.query.filter_by(school_id=sid, section_id=sec.id, status="Active").all()
        edit_reason = (request.form.get("edit_reason") or "").strip()
        is_past = att_date < date.today()
        changes_logged = 0

        for st in students:
            st_status = request.form.get(f"status_{st.id}", "Present")
            if st_status not in ("Present", "Absent", "Late", "Half-day", "Leave"):
                st_status = "Present"

            if period_no > 0:
                rec = PeriodAttendance.query.filter_by(
                    student_id=st.id, attendance_date=att_date, period_no=period_no
                ).first()
                old_st = rec.status if rec else None
                if rec:
                    if rec.status != st_status:
                        rec.status = st_status
                        rec.subject_id = selected_subject_id
                        rec.marked_by = current_user.id
                        rec.edit_reason = edit_reason
                        log_attendance_audit(sid, "student", st.id, st.full_name, att_date, old_st, st_status, edit_reason or ("Past attendance edit" if is_past else "Updated"), current_user, period_no=period_no)
                        changes_logged += 1
                else:
                    db.session.add(
                        PeriodAttendance(
                            school_id=sid,
                            student_id=st.id,
                            class_id=sec.class_id,
                            section_id=sec.id,
                            subject_id=selected_subject_id,
                            attendance_date=att_date,
                            period_no=period_no,
                            status=st_status,
                            marked_by=current_user.id,
                            source="Manual",
                            edit_reason=edit_reason,
                        )
                    )
                    if is_past:
                        log_attendance_audit(sid, "student", st.id, st.full_name, att_date, "Unmarked", st_status, edit_reason or "Backdated entry", current_user, period_no=period_no)
                        changes_logged += 1
                db.session.flush()
                sync_daily_from_period(sid, st, att_date, marked_by=current_user.id, subject_id=selected_subject_id, source="Manual")
            else:
                rec = AttendanceStudent.query.filter_by(student_id=st.id, attendance_date=att_date).first()
                old_st = rec.status if rec else None
                if rec:
                    if rec.status != st_status:
                        rec.status = st_status
                        rec.subject_id = selected_subject_id
                        rec.marked_by = current_user.id
                        rec.edit_reason = edit_reason
                        log_attendance_audit(sid, "student", st.id, st.full_name, att_date, old_st, st_status, edit_reason or ("Past attendance edit" if is_past else "Updated"), current_user, period_no=0)
                        changes_logged += 1
                else:
                    db.session.add(
                        AttendanceStudent(
                            school_id=sid,
                            student_id=st.id,
                            class_id=sec.class_id,
                            section_id=sec.id,
                            subject_id=selected_subject_id,
                            attendance_date=att_date,
                            status=st_status,
                            marked_by=current_user.id,
                            source="Manual",
                            edit_reason=edit_reason,
                        )
                    )
                    if is_past:
                        log_attendance_audit(sid, "student", st.id, st.full_name, att_date, "Unmarked", st_status, edit_reason or "Backdated entry", current_user, period_no=0)
                        changes_logged += 1

        db.session.commit()
        mode_lbl = f"Period {period_no}" if period_no > 0 else "Daily Roll Call"
        log_audit("MARK_ATTENDANCE", "AttendanceStudent", sec.id, f"Saved {mode_lbl} for {sec.full_name} on {att_date} ({changes_logged} edits)")

        # Notify students marked Absent or below 75%
        for st in students:
            if not st.user_id:
                continue
            st_status = request.form.get(f"status_{st.id}", "Present")
            if st_status == "Absent":
                notify_user(
                    sid, st.user_id, "attendance_absent",
                    f"Marked Absent ({att_date.strftime('%d %b')})",
                    f"You were marked Absent for {sec.full_name} ({mode_lbl}) on {att_date.strftime('%d %b %Y')}.",
                    "/student/#attendance",
                )
            recs = AttendanceStudent.query.filter_by(school_id=sid, student_id=st.id).all()
            if len(recs) >= 3:
                pct = round(sum(1 for a in recs if a.status in ("Present", "Late")) / len(recs) * 100, 1)
                if pct < 75.0:
                    notify_user(
                        sid, st.user_id, "attendance_low",
                        f"Attendance Alert: {pct}% (Below 75%)",
                        "Your attendance is below the 75% requirement. Check My Attendance to see lectures needed.",
                        "/student/#attendance",
                    )

        flash(f"Attendance saved for {sec.full_name} — {mode_lbl} ({att_date.strftime('%d %b %Y')}).", "success")
        return redirect(url_for("attendance.index", section_id=selected_section_id, subject_id=selected_subject_id, period_no=period_no, att_date=att_date.isoformat()))

    students = (
        Student.query.filter_by(school_id=sid, section_id=selected_section_id, status="Active")
        .order_by(Student.roll_number)
        .all()
        if selected_section_id
        else []
    )
    if selected_section_id and period_no > 0:
        existing = {
            a.student_id: a
            for a in PeriodAttendance.query.filter_by(
                school_id=sid, section_id=selected_section_id, attendance_date=att_date, period_no=period_no
            ).all()
        }
    elif selected_section_id:
        existing = {
            a.student_id: a
            for a in AttendanceStudent.query.filter_by(
                school_id=sid, section_id=selected_section_id, attendance_date=att_date
            ).all()
        }
    else:
        existing = {}

    holiday = is_holiday_date(sid, att_date, selected_section_id)
    widgets = get_attendance_dashboard_widgets(sid, att_date)
    leaves = LeaveRequest.query.filter_by(school_id=sid).order_by(LeaveRequest.created_at.desc()).limit(15).all()
    audit_logs = (
        AttendanceAuditLog.query.filter_by(school_id=sid, target_type="student")
        .order_by(AttendanceAuditLog.created_at.desc())
        .limit(20)
        .all()
    )

    # Active QR session for current section/period today
    active_qr = None
    qr_data_uri = ""
    if selected_section_id:
        qrs = (
            AttendanceQRSession.query.filter_by(
                school_id=sid, session_type="student", section_id=selected_section_id, period_no=period_no, session_date=date.today(), is_active=True
            )
            .order_by(AttendanceQRSession.id.desc())
            .first()
        )
        if qrs and qrs.expires_at > datetime.utcnow():
            active_qr = qrs
            qr_data_uri = make_qr_data_uri(qrs.token)

    toggles = get_feature_toggles(sid)
    return render_template(
        "admin/attendance.html",
        sections=sections,
        subjects=subjects,
        selected_section_id=selected_section_id,
        selected_subject_id=selected_subject_id,
        period_no=period_no,
        att_date=att_date,
        is_past_date=(att_date < date.today()),
        holiday=holiday,
        students=students,
        existing=existing,
        widgets=widgets,
        defaulters=widgets["defaulters"],
        leaves=leaves,
        audit_logs=audit_logs,
        fmt_ist=fmt_ist,
        active_qr=active_qr,
        qr_data_uri=qr_data_uri,
        toggles=toggles,
    )


@attendance_bp.route("/copy-yesterday", methods=["POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def copy_yesterday():
    sid = current_school_id()
    section_id = request.form.get("section_id", type=int)
    subject_id = request.form.get("subject_id", type=int)
    period_no = request.form.get("period_no", type=int) or 0
    att_date = datetime.strptime(request.form.get("att_date", date.today().isoformat()), "%Y-%m-%d").date()
    prev_date = att_date - timedelta(days=1)

    if not section_id:
        flash("Select a class first.", "warning")
        return redirect(url_for("attendance.index"))

    prev_recs = AttendanceStudent.query.filter_by(school_id=sid, section_id=section_id, attendance_date=prev_date).all()
    if not prev_recs:
        flash(f"No attendance found on {prev_date.strftime('%d %b %Y')} to copy.", "warning")
        return redirect(url_for("attendance.index", section_id=section_id, subject_id=subject_id, period_no=period_no, att_date=att_date.isoformat()))

    copied = 0
    for pr in prev_recs:
        existing = AttendanceStudent.query.filter_by(student_id=pr.student_id, attendance_date=att_date).first()
        if existing:
            existing.status = pr.status
            existing.source = "Copy"
        else:
            db.session.add(
                AttendanceStudent(
                    school_id=sid,
                    student_id=pr.student_id,
                    class_id=pr.class_id,
                    section_id=pr.section_id,
                    subject_id=subject_id or pr.subject_id,
                    attendance_date=att_date,
                    status=pr.status,
                    marked_by=current_user.id,
                    source="Copy",
                )
            )
        copied += 1
    db.session.commit()
    log_audit("COPY_ATTENDANCE", "AttendanceStudent", section_id, f"Copied {copied} records from {prev_date} to {att_date}")
    flash(f"Copied {copied} student statuses from {prev_date.strftime('%d %b %Y')}.", "success")
    return redirect(url_for("attendance.index", section_id=section_id, subject_id=subject_id, period_no=period_no, att_date=att_date.isoformat()))


@attendance_bp.route("/holiday", methods=["POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def toggle_holiday():
    sid = current_school_id()
    section_id = request.form.get("section_id", type=int)
    att_date = datetime.strptime(request.form.get("att_date", date.today().isoformat()), "%Y-%m-%d").date()
    title = (request.form.get("title") or "College Holiday / No Class").strip()
    scope = request.form.get("scope", "class")  # class or campus
    action = request.form.get("action", "mark")

    if action == "unmark":
        AttendanceHoliday.query.filter_by(school_id=sid, holiday_date=att_date).delete(synchronize_session=False)
        db.session.commit()
        flash(f"Removed holiday marking for {att_date.strftime('%d %b %Y')}.", "info")
    else:
        db.session.add(
            AttendanceHoliday(
                school_id=sid,
                section_id=None if scope == "campus" else section_id,
                holiday_date=att_date,
                title=title,
                holiday_type="Holiday",
                created_by=current_user.id,
            )
        )
        db.session.commit()
        log_audit("MARK_HOLIDAY", "AttendanceHoliday", att_date.isoformat(), f"Marked {att_date} as {title}")
        flash(f"{att_date.strftime('%d %b %Y')} marked as '{title}' (excluded from attendance counts).", "success")
    return redirect(url_for("attendance.index", section_id=section_id, att_date=att_date.isoformat()))


@attendance_bp.route("/csv-template")
@roles_required("school_admin", "vice_principal", "teacher")
def csv_template():
    sid = current_school_id()
    section_id = request.args.get("section_id", type=int)
    att_date = request.args.get("att_date", date.today().isoformat())
    students = Student.query.filter_by(school_id=sid, section_id=section_id, status="Active").order_by(Student.roll_number).all() if section_id else []
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["roll_number", "date", "status", "remarks"])
    for st in students:
        w.writerow([st.roll_number, att_date, "Present", ""])
    if not students:
        w.writerow(["101", att_date, "Present", ""])
    return Response(buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=VidyaSetu_Attendance_Template.csv"})


@attendance_bp.route("/import-csv", methods=["POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def import_csv():
    sid = current_school_id()
    section_id = request.form.get("section_id", type=int)
    subject_id = request.form.get("subject_id", type=int)
    f = request.files.get("csv_file")
    if not f or not f.filename:
        flash("Please upload a CSV file.", "warning")
        return redirect(url_for("attendance.index", section_id=section_id))

    text_data = f.read().decode("utf-8", errors="ignore")
    reader = csv.DictReader(io.StringIO(text_data))
    imported = 0
    for row in reader:
        roll = (row.get("roll_number") or "").strip()
        d_str = (row.get("date") or date.today().isoformat()).strip()
        st_val = (row.get("status") or "Present").strip().title()
        if st_val not in ("Present", "Absent", "Late", "Half-Day", "Leave"):
            st_val = "Present"
        if st_val == "Half-Day":
            st_val = "Half-day"
        try:
            d_obj = datetime.strptime(d_str, "%Y-%m-%d").date()
        except Exception:
            d_obj = date.today()
        stu = Student.query.filter_by(school_id=sid, roll_number=roll, status="Active").first()
        if not stu:
            continue
        rec = AttendanceStudent.query.filter_by(student_id=stu.id, attendance_date=d_obj).first()
        if rec:
            if rec.status != st_val:
                log_attendance_audit(sid, "student", stu.id, stu.full_name, d_obj, rec.status, st_val, "Bulk CSV Import", current_user)
            rec.status = st_val
            rec.source = "CSV"
            rec.remarks = (row.get("remarks") or "")[:255]
        else:
            db.session.add(
                AttendanceStudent(
                    school_id=sid,
                    student_id=stu.id,
                    class_id=stu.class_id,
                    section_id=stu.section_id,
                    subject_id=subject_id,
                    attendance_date=d_obj,
                    status=st_val,
                    marked_by=current_user.id,
                    source="CSV",
                    remarks=(row.get("remarks") or "")[:255],
                )
            )
        imported += 1
    db.session.commit()
    log_audit("IMPORT_ATTENDANCE_CSV", "AttendanceStudent", section_id or 0, f"Imported {imported} attendance rows via CSV")
    flash(f"Imported {imported} attendance records from CSV.", "success")
    return redirect(url_for("attendance.index", section_id=section_id))


@attendance_bp.route("/qr-session", methods=["POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def generate_class_qr():
    sid = current_school_id()
    section_id = request.form.get("section_id", type=int)
    subject_id = request.form.get("subject_id", type=int)
    period_no = request.form.get("period_no", type=int) or 0
    ttl = request.form.get("ttl_minutes", 10, type=int)
    toggles = get_feature_toggles(sid)
    if not toggles.get("enable_qr_student_attendance", True):
        flash("Student QR Attendance is currently turned OFF in Admin Settings.", "warning")
        return redirect(url_for("attendance.index", section_id=section_id, subject_id=subject_id, period_no=period_no))

    sess = create_qr_session(
        school_id=sid,
        session_type="student",
        section_id=section_id,
        subject_id=subject_id,
        period_no=period_no,
        ttl_minutes=ttl,
        require_location=toggles.get("qr_attendance_location_check", False),
        created_by=current_user.id,
    )
    flash(f"Rotating QR code {sess.token} active for {ttl} minutes (anti-proxy: 1 scan per student).", "success")
    return redirect(url_for("attendance.index", section_id=section_id, subject_id=subject_id, period_no=period_no))


@attendance_bp.route("/alert-defaulters", methods=["POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def alert_defaulters():
    sid = current_school_id()
    widgets = get_attendance_dashboard_widgets(sid)
    sent = 0
    for d in widgets["defaulters"]:
        st = d["student"]
        msg = (
            f"Attendance Notice: {st.full_name} ({st.class_section}) currently has {d['pct']}% attendance "
            f"(below 75%). Attend the next {d['needed']} consecutive lectures to reach 75%."
        )
        if st.user_id:
            notify_user(sid, st.user_id, "attendance_low", f"Defaulter Alert: {d['pct']}%", msg, "/student/#attendance", send_email_copy=True)
        phone = st.alternate_mobile or (st.user.phone if st.user else "") or ""
        if phone:
            send_whatsapp(sid, phone, msg, template_code="attendance_defaulter", recipient_name=st.full_name, dedupe_key=f"def-{st.id}-{date.today().isoformat()}")
        sent += 1
    log_audit("DEFAULTER_ALERTS", "AttendanceStudent", sid, f"Dispatched defaulter alerts to {sent} students (<75%)")
    flash(f"Dispatched in-app, email & WhatsApp alerts to {sent} defaulter students (<75%).", "success")
    return redirect(url_for("attendance.index"))


@attendance_bp.route("/trigger-absence-alerts", methods=["POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def trigger_absence_alerts():
    sid = current_school_id()
    att_date_str = request.form.get("att_date", date.today().isoformat())
    att_date = datetime.strptime(att_date_str, "%Y-%m-%d").date()
    sent = send_daily_absence_alerts(sid, att_date)
    log_audit("ABSENCE_ALERT", "AttendanceStudent", att_date.isoformat(), f"Sent {sent} absence alerts")
    flash(f"Absence alert job completed: {sent} new alerts logged (duplicate-safe).", "success")
    return redirect(url_for("attendance.index", att_date=att_date.isoformat()))


@attendance_bp.route("/leave/<int:leave_id>/<decision>", methods=["POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def review_leave(leave_id, decision):
    sid = current_school_id()
    lv = LeaveRequest.query.filter_by(id=leave_id, school_id=sid).first_or_404()
    next_url = request.form.get("next") or url_for("attendance.index")
    if decision in ("Approved", "Rejected"):
        lv.status = decision
        lv.reviewed_by = current_user.id
        # If approved staff leave, mark AttendanceStaff as Leave across date range
        if decision == "Approved" and lv.applicant_type == "staff" and lv.staff_id:
            cur = lv.from_date
            while cur <= lv.to_date:
                rec = AttendanceStaff.query.filter_by(staff_id=lv.staff_id, attendance_date=cur).first()
                old_st = rec.status if rec else "Unmarked"
                if rec:
                    rec.status = "Leave"
                    rec.edit_reason = f"Approved Leave #{lv.id}"
                else:
                    db.session.add(
                        AttendanceStaff(
                            school_id=sid,
                            staff_id=lv.staff_id,
                            attendance_date=cur,
                            status="Leave",
                            source="LeaveApproval",
                            marked_by=current_user.id,
                            edit_reason=f"Approved Leave #{lv.id}",
                        )
                    )
                log_attendance_audit(sid, "staff", lv.staff_id, lv.staff.full_name if lv.staff else "", cur, old_st, "Leave", f"Leave approved: {lv.reason[:100]}", current_user)
                cur += timedelta(days=1)

        db.session.commit()
        target_uid = lv.applied_by_user_id or (lv.staff.user_id if lv.staff else (lv.student.user_id if lv.student else None))
        if target_uid:
            link = "/teacher" if lv.applicant_type == "staff" else "/student/#attendance"
            notify_user(
                sid, target_uid, "leave_status",
                f"Leave Request {decision}",
                f"Your leave ({lv.from_date.strftime('%d %b')} to {lv.to_date.strftime('%d %b')}) has been {decision}.",
                link,
                send_email_copy=True,
            )
        flash(f"Leave request {decision} and applicant notified.", "success")
    return redirect(next_url)


@attendance_bp.route("/export/<fmt>")
@roles_required("school_admin", "vice_principal", "teacher")
def export_attendance(fmt):
    sid = current_school_id()
    report_type = request.args.get("report_type", "class")
    section_id = request.args.get("section_id", type=int)
    subject_id = request.args.get("subject_id", type=int)
    student_id = request.args.get("student_id", type=int)
    try:
        from_date = datetime.strptime(request.args.get("from_date", ""), "%Y-%m-%d").date()
    except Exception:
        from_date = date.today() - timedelta(days=30)
    try:
        to_date = datetime.strptime(request.args.get("to_date", ""), "%Y-%m-%d").date()
    except Exception:
        to_date = date.today()

    title, headers, rows = build_attendance_report(
        sid, report_type=report_type, section_id=section_id, subject_id=subject_id, student_id=student_id, from_date=from_date, to_date=to_date
    )
    if fmt == "xlsx":
        buf = generate_excel_bytes("Attendance", headers, rows)
        return send_file(buf, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", as_attachment=True, download_name=f"VidyaSetu_Attendance_{report_type}.xlsx")
    buf = generate_generic_table_pdf(g.school, title, headers, rows)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=f"VidyaSetu_Attendance_{report_type}.pdf")


# ===================== PART B: TEACHER ATTENDANCE =====================

@attendance_bp.route("/teachers", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal", "hr_manager")
def teachers():
    sid = current_school_id()
    att_date_str = request.values.get("att_date", date.today().isoformat())
    try:
        att_date = datetime.strptime(att_date_str, "%Y-%m-%d").date()
    except Exception:
        att_date = date.today()

    month_str = request.values.get("month", att_date.strftime("%Y-%m"))
    try:
        yr, mo = [int(x) for x in month_str.split("-")]
    except Exception:
        yr, mo = att_date.year, att_date.month

    dept_filter = (request.args.get("department") or "").strip()
    status_filter = (request.args.get("status") or "").strip()
    search_q = (request.args.get("q") or "").strip()

    if request.method == "POST":
        staff_list = Staff.query.filter_by(school_id=sid, status="Active").all()
        edit_reason = (request.form.get("edit_reason") or "").strip()
        for st in staff_list:
            new_st = request.form.get(f"staff_status_{st.id}")
            if new_st not in ("Present", "Absent", "Late", "Leave", "Half-day"):
                continue
            cin = (request.form.get(f"checkin_{st.id}") or "").strip()
            rec = AttendanceStaff.query.filter_by(staff_id=st.id, attendance_date=att_date).first()
            old_st = rec.status if rec else "Unmarked"
            if rec:
                if rec.status != new_st or (cin and rec.check_in_time != cin):
                    rec.status = new_st
                    if cin:
                        rec.check_in_time = cin
                    rec.marked_by = current_user.id
                    rec.edit_reason = edit_reason
                    log_attendance_audit(sid, "staff", st.id, st.full_name, att_date, old_st, new_st, edit_reason or "Updated by Admin", current_user)
            else:
                db.session.add(
                    AttendanceStaff(
                        school_id=sid,
                        staff_id=st.id,
                        attendance_date=att_date,
                        status=new_st,
                        check_in_time=cin or (datetime.utcnow() + timedelta(hours=5, minutes=30)).strftime("%H:%M") if new_st in ("Present", "Late") else "",
                        source="Manual",
                        marked_by=current_user.id,
                        edit_reason=edit_reason,
                    )
                )
                log_attendance_audit(sid, "staff", st.id, st.full_name, att_date, "Unmarked", new_st, edit_reason or "Marked by Admin", current_user)
        db.session.commit()
        log_audit("MARK_TEACHER_ATTENDANCE", "AttendanceStaff", att_date.isoformat(), f"Saved teacher attendance for {att_date}")
        flash(f"Teacher attendance saved for {att_date.strftime('%d %b %Y')}.", "success")
        return redirect(url_for("attendance.teachers", att_date=att_date.isoformat(), month=f"{yr:04d}-{mo:02d}"))

    data = get_teacher_attendance_dashboard(sid, att_date, yr, mo, dept_filter=dept_filter, status_filter=status_filter, search_q=search_q)
    staff_leaves = LeaveRequest.query.filter_by(school_id=sid, applicant_type="staff").order_by(LeaveRequest.created_at.desc()).limit(20).all()
    audit_logs = (
        AttendanceAuditLog.query.filter_by(school_id=sid, target_type="staff")
        .order_by(AttendanceAuditLog.created_at.desc())
        .limit(20)
        .all()
    )
    active_qr = (
        AttendanceQRSession.query.filter_by(school_id=sid, session_type="staff", session_date=date.today(), is_active=True)
        .order_by(AttendanceQRSession.id.desc())
        .first()
    )
    qr_data_uri = make_qr_data_uri(active_qr.token) if (active_qr and active_qr.expires_at > datetime.utcnow()) else ""
    if active_qr and active_qr.expires_at <= datetime.utcnow():
        active_qr = None

    toggles = get_feature_toggles(sid)
    return render_template(
        "admin/teacher_attendance.html",
        att_date=att_date,
        month_str=f"{yr:04d}-{mo:02d}",
        dept_filter=dept_filter,
        status_filter=status_filter,
        search_q=search_q,
        data=data,
        staff_leaves=staff_leaves,
        audit_logs=audit_logs,
        fmt_ist=fmt_ist,
        active_qr=active_qr,
        qr_data_uri=qr_data_uri,
        toggles=toggles,
    )


@attendance_bp.route("/teachers/qr", methods=["POST"])
@roles_required("school_admin", "vice_principal", "hr_manager")
def generate_staff_qr():
    sid = current_school_id()
    toggles = get_feature_toggles(sid)
    if not toggles.get("enable_teacher_self_checkin", True):
        flash("Teacher Self Check-In is currently OFF in Admin Settings.", "warning")
        return redirect(url_for("attendance.teachers"))
    sess = create_qr_session(
        school_id=sid,
        session_type="staff",
        ttl_minutes=60,
        require_location=toggles.get("teacher_checkin_location_check", False),
        created_by=current_user.id,
    )
    flash(f"Staff Check-In QR code {sess.token} generated (valid 60 min).", "success")
    return redirect(url_for("attendance.teachers"))


@attendance_bp.route("/teachers/export/<fmt>")
@roles_required("school_admin", "vice_principal", "hr_manager")
def export_teacher_attendance(fmt):
    sid = current_school_id()
    month_str = request.args.get("month", date.today().strftime("%Y-%m"))
    try:
        yr, mo = [int(x) for x in month_str.split("-")]
    except Exception:
        yr, mo = date.today().year, date.today().month
    data = get_teacher_attendance_dashboard(sid, date.today(), yr, mo)
    headers = ["Emp Code", "Teacher Name", "Department", "Today", "Month Present", "Late", "Absent", "Leave", "Month %", "Leave Balance"]
    rows = [
        [
            r["staff"].employee_code or "-",
            r["staff"].full_name,
            r["staff"].department or "General",
            r["today_status"],
            r["month_present"],
            r["month_late"],
            r["month_absent"],
            r["month_leave"],
            f"{r['month_pct']}%",
            f"{r['leave_balance']} days",
        ]
        for r in data["teacher_rows"]
    ]
    if fmt == "xlsx":
        buf = generate_excel_bytes("TeacherAttendance", headers, rows)
        return send_file(buf, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", as_attachment=True, download_name=f"VidyaSetu_Teacher_Attendance_{month_str}.xlsx")
    buf = generate_generic_table_pdf(g.school, f"Teacher Monthly Attendance Register ({month_str})", headers, rows)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=f"VidyaSetu_Teacher_Attendance_{month_str}.pdf")
