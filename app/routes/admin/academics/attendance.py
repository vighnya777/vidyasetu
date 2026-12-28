from datetime import date, datetime
from flask import Blueprint, flash, g, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from app.core.runtime.extensions import db
from app.models import AttendanceStaff, AttendanceStudent, LeaveRequest, Section, Staff, Student
from app.services.system.audit_service import log_audit
from app.services.documents.export_service import generate_excel_bytes
from app.services.documents.pdf_service import generate_generic_table_pdf
from app.services.system.scheduler_jobs import send_daily_absence_alerts
from app.core.security.decorators import current_school_id, roles_required

attendance_bp = Blueprint("attendance", __name__, url_prefix="/admin/attendance")


@attendance_bp.route("/", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def index():
    sid = current_school_id()
    sections = Section.query.filter_by(school_id=sid).all()
    # Teachers see only their own assigned sections if assigned
    if current_user.role_slug == "teacher":
        own = [s for s in sections if s.class_teacher_id == current_user.id]
        if own:
            sections = own

    selected_section_id = request.values.get("section_id", type=int) or (sections[0].id if sections else None)
    att_date_str = request.values.get("att_date", date.today().isoformat())
    att_date = datetime.strptime(att_date_str, "%Y-%m-%d").date()

    if request.method == "POST" and selected_section_id:
        sec = Section.query.filter_by(id=selected_section_id, school_id=sid).first_or_404()
        students = Student.query.filter_by(school_id=sid, section_id=sec.id, status="Active").all()
        for st in students:
            st_status = request.form.get(f"status_{st.id}", "Present")
            rec = AttendanceStudent.query.filter_by(student_id=st.id, attendance_date=att_date).first()
            if rec:
                rec.status = st_status
                rec.marked_by = current_user.id
            else:
                db.session.add(
                    AttendanceStudent(
                        school_id=sid,
                        student_id=st.id,
                        class_id=sec.class_id,
                        section_id=sec.id,
                        attendance_date=att_date,
                        status=st_status,
                        marked_by=current_user.id,
                    )
                )
        db.session.commit()
        log_audit("MARK_ATTENDANCE", "AttendanceStudent", sec.id, f"Saved attendance for {sec.full_name} on {att_date}")
        from app.services.messaging.notification_service import notify_user as _nuser
        for _st in students:
            if _st.user_id:
                _recs = AttendanceStudent.query.filter_by(school_id=sid, student_id=_st.id).all()
                if len(_recs) >= 3:
                    _pct = round(sum(1 for _a in _recs if _a.status in ("Present", "Late")) / len(_recs) * 100, 1)
                    if _pct < 75.0:
                        _nuser(sid, _st.user_id, "attendance_low", f"Attendance Alert: {_pct}% (Below 75%)", "Your overall attendance is below the 75% requirement. Please review My Attendance.", "/student/#attendance")
        flash(f"Attendance saved for {sec.full_name} ({att_date.strftime('%d %b %Y')}).", "success")
        return redirect(url_for("attendance.index", section_id=selected_section_id, att_date=att_date.isoformat()))

    students = (
        Student.query.filter_by(school_id=sid, section_id=selected_section_id, status="Active")
        .order_by(Student.roll_number)
        .all()
        if selected_section_id
        else []
    )
    existing = {
        a.student_id: a
        for a in AttendanceStudent.query.filter_by(school_id=sid, section_id=selected_section_id, attendance_date=att_date).all()
    } if selected_section_id else {}

    # Defaulter list (below 75%)
    defaulters = []
    for st in Student.query.filter_by(school_id=sid, status="Active").all():
        recs = AttendanceStudent.query.filter_by(school_id=sid, student_id=st.id).all()
        if recs:
            pct = round(sum(1 for r in recs if r.status in ("Present", "Late")) / len(recs) * 100, 1)
            if pct < 75.0:
                defaulters.append({"student": st, "pct": pct, "total": len(recs)})

    leaves = LeaveRequest.query.filter_by(school_id=sid).order_by(LeaveRequest.created_at.desc()).limit(15).all()
    staff_list = Staff.query.filter_by(school_id=sid, status="Active").all()

    return render_template(
        "admin/attendance.html",
        sections=sections,
        selected_section_id=selected_section_id,
        att_date=att_date,
        students=students,
        existing=existing,
        defaulters=defaulters,
        leaves=leaves,
        staff_list=staff_list,
    )


@attendance_bp.route("/trigger-absence-alerts", methods=["POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def trigger_absence_alerts():
    sid = current_school_id()
    att_date_str = request.form.get("att_date", date.today().isoformat())
    att_date = datetime.strptime(att_date_str, "%Y-%m-%d").date()
    sent = send_daily_absence_alerts(sid, att_date)
    log_audit("ABSENCE_ALERT", "AttendanceStudent", att_date.isoformat(), f"Sent {sent} absence alerts")
    flash(f"Absence alert job completed: {sent} new WhatsApp alerts logged (duplicate-safe).", "success")
    return redirect(url_for("attendance.index", att_date=att_date.isoformat()))


@attendance_bp.route("/leave/<int:leave_id>/<decision>", methods=["POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def review_leave(leave_id, decision):
    sid = current_school_id()
    lv = LeaveRequest.query.filter_by(id=leave_id, school_id=sid).first_or_404()
    if decision in ("Approved", "Rejected"):
        lv.status = decision
        lv.reviewed_by = current_user.id
        db.session.commit()
        flash(f"Leave request {decision}.", "success")
    return redirect(url_for("attendance.index"))


@attendance_bp.route("/export/<fmt>")
@roles_required("school_admin", "vice_principal", "teacher")
def export_attendance(fmt):
    sid = current_school_id()
    recs = AttendanceStudent.query.filter_by(school_id=sid).order_by(AttendanceStudent.attendance_date.desc()).limit(200).all()
    headers = ["Date", "Roll No", "Student", "Class", "Status", "Alert Sent"]
    rows = [[r.attendance_date.isoformat(), r.student.roll_number, r.student.full_name, r.student.class_section, r.status, "Yes" if r.alert_sent_at else "No"] for r in recs]
    if fmt == "xlsx":
        buf = generate_excel_bytes("Attendance", headers, rows)
        return send_file(buf, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", as_attachment=True, download_name="VidyaSetu_Attendance.xlsx")
    buf = generate_generic_table_pdf(g.school, "Attendance Report", headers, rows)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name="VidyaSetu_Attendance.pdf")
