import csv
import io
import json
import secrets
from collections import Counter
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from app.core.runtime.extensions import db
from app.models import (
    AttendanceStudent,
    ClassSubject,
    Section,
    Student,
    TimetableSlot,
)
from app.models.results import (
    ResultAuditLog,
    ResultSession,
    ResultSubject,
    StudentResultRecord,
    StudentSubjectMark,
)
from app.models.results.result_models import DEFAULT_GRADE_SCALE


def round_percentage(value: float, rule: str = "half_up_2") -> float:
    """Apply fixed, deterministic half-up rounding according to session rounding_rule."""
    d = Decimal(str(value or 0.0))
    if rule == "nearest_int":
        return float(d.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if rule == "half_up_1":
        return float(d.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
    return float(d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def parse_grade_scale_input(raw_text: str) -> list:
    """Parse configurable grade scale lines 'A1:91, A2:81, B1:71, ...' or JSON into sorted bands."""
    raw = (raw_text or "").strip()
    if not raw:
        return list(DEFAULT_GRADE_SCALE)
    if raw.startswith("["):
        try:
            arr = json.loads(raw)
            parsed = []
            for item in arr:
                g = str(item.get("grade", "")).strip()[:10]
                m = float(item.get("min_pct", 0))
                lbl = str(item.get("label", g)).strip()[:40]
                if g:
                    parsed.append({"grade": g, "min_pct": m, "label": lbl})
            if parsed:
                return sorted(parsed, key=lambda x: x["min_pct"], reverse=True)
        except Exception:
            pass
    parsed = []
    for chunk in raw.replace("\n", ",").split(","):
        chunk = chunk.strip()
        if not chunk or ":" not in chunk:
            continue
        parts = chunk.split(":", 1)
        g = parts[0].strip()[:10]
        try:
            m = float(parts[1].strip().replace("%", ""))
        except ValueError:
            continue
        if g:
            parsed.append({"grade": g, "min_pct": m, "label": g})
    if not parsed:
        return list(DEFAULT_GRADE_SCALE)
    return sorted(parsed, key=lambda x: x["min_pct"], reverse=True)


def compute_grade(percentage: float, grade_scale: list) -> str:
    for band in grade_scale:
        if float(percentage) >= float(band.get("min_pct", 0)):
            return str(band.get("grade", "E"))
    return str(grade_scale[-1].get("grade", "E")) if grade_scale else "E"


def compute_division(percentage: float, result_status: str) -> str:
    if result_status == "Incomplete":
        return "Incomplete"
    if result_status == "Fail":
        return "Needs Improvement"
    if percentage >= 75.0:
        return "Distinction"
    if percentage >= 60.0:
        return "First Division"
    if percentage >= 45.0:
        return "Second Division"
    return "Pass"


def get_session_students(session_obj: ResultSession) -> list:
    q = Student.query.filter(
        Student.school_id == session_obj.school_id,
        Student.class_id == session_obj.class_id,
        db.func.lower(Student.status) == "active",
    )
    if session_obj.section_id:
        q = q.filter_by(section_id=session_obj.section_id)
    return q.order_by(Student.roll_number.asc(), Student.first_name.asc()).all()


def can_teacher_edit_subject(user, session_obj: ResultSession, rsub: ResultSubject) -> bool:
    """Enforce teacher subject/class scoping: admins/principals edit all; teachers only their assigned subject/class."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    role = getattr(user, "role_slug", "")
    if role in ("super_admin", "school_admin", "vice_principal"):
        return True
    if role != "teacher":
        return False
    if rsub.teacher_user_id and int(rsub.teacher_user_id) == int(user.id):
        return True
    # Check ClassSubject or TimetableSlot assignment
    if rsub.subject_id:
        cs = ClassSubject.query.filter_by(
            school_id=session_obj.school_id,
            class_id=session_obj.class_id,
            subject_id=rsub.subject_id,
            teacher_id=user.id,
        ).first()
        if cs:
            return True
        tt = TimetableSlot.query.filter_by(
            school_id=session_obj.school_id,
            class_id=session_obj.class_id,
            subject_id=rsub.subject_id,
            teacher_id=user.id,
        ).first()
        if tt:
            return True
    # Class teacher of the session's section can enter marks for their section
    if session_obj.section_id:
        sec = db.session.get(Section, session_obj.section_id)
        if sec and sec.class_teacher_id and int(sec.class_teacher_id) == int(user.id):
            return True
    return False


def ensure_session_records(session_obj: ResultSession) -> list:
    """Ensure every active student in the session's class/section has a StudentResultRecord."""
    students = get_session_students(session_obj)
    existing = {r.student_id: r for r in session_obj.records}
    created = False
    for st in students:
        if st.id not in existing:
            rec = StudentResultRecord(
                school_id=session_obj.school_id,
                session_id=session_obj.id,
                student_id=st.id,
                verify_token=secrets.token_urlsafe(18),
            )
            # Auto-fill attendance summary from AttendanceStudent if available
            total_att = AttendanceStudent.query.filter_by(
                school_id=session_obj.school_id, student_id=st.id
            ).count()
            if total_att > 0:
                present_att = AttendanceStudent.query.filter_by(
                    school_id=session_obj.school_id, student_id=st.id, status="Present"
                ).count()
                rec.attendance_present = present_att
                rec.attendance_total = total_att
            db.session.add(rec)
            existing[st.id] = rec
            created = True
    if created:
        db.session.flush()
    return [existing[st.id] for st in students if st.id in existing]


def recompute_session_results(session_obj: ResultSession) -> dict:
    """Authoritatively recompute totals, percentages, grades, pass/fail, division, and tie-aware class ranks."""
    records = ensure_session_records(session_obj)
    subjects = list(session_obj.subjects)
    scale = session_obj.grade_scale
    rule = session_obj.rounding_rule or "half_up_2"

    for rec in records:
        if not rec.verify_token:
            rec.verify_token = secrets.token_urlsafe(18)
        marks_map = {m.result_subject_id: m for m in rec.marks}
        total_obt = 0.0
        total_max = 0.0
        failed_cnt = 0
        entered_cnt = 0
        has_grace = False

        for rsub in subjects:
            m = marks_map.get(rsub.id)
            if not m:
                continue
            if m.is_exempt:
                m.effective_marks = 0.0
                m.subject_grade = "EX"
                m.is_pass = True
                entered_cnt += 1
                continue
            if m.is_absent:
                m.marks_obtained = 0.0
                m.grace_marks = 0.0
                m.effective_marks = 0.0
                m.subject_grade = "AB"
                m.is_pass = False
                total_max += float(rsub.max_marks or 0.0)
                failed_cnt += 1
                entered_cnt += 1
                continue
            if m.marks_obtained is None:
                continue

            entered_cnt += 1
            raw_m = max(0.0, min(float(rsub.max_marks), float(m.marks_obtained)))
            grace_m = max(0.0, float(m.grace_marks or 0.0))
            eff = min(float(rsub.max_marks), round(raw_m + grace_m, 2))
            if grace_m > 0:
                has_grace = True
            m.effective_marks = eff
            sub_pct = (eff / float(rsub.max_marks) * 100.0) if float(rsub.max_marks) > 0 else 0.0
            m.subject_grade = compute_grade(sub_pct, scale)
            m.is_pass = eff >= float(rsub.passing_marks or 0.0)
            if not m.is_pass:
                failed_cnt += 1
            total_obt += eff
            total_max += float(rsub.max_marks or 0.0)

        rec.total_obtained = round(total_obt, 2)
        rec.total_max = round(total_max, 2)
        raw_pct = (rec.total_obtained / rec.total_max * 100.0) if rec.total_max > 0 else 0.0
        rec.percentage = round_percentage(raw_pct, rule)
        rec.failed_subjects_count = failed_cnt
        rec.has_grace_marks = has_grace

        if len(subjects) == 0 or entered_cnt == 0:
            rec.result_status = "Incomplete"
            rec.grade = "—"
        elif failed_cnt > 0:
            rec.result_status = "Fail"
            rec.grade = compute_grade(rec.percentage, scale)
        elif entered_cnt < len(subjects):
            rec.result_status = "Incomplete"
            rec.grade = compute_grade(rec.percentage, scale)
        else:
            rec.result_status = "Pass"
            rec.grade = compute_grade(rec.percentage, scale)

        rec.division = compute_division(rec.percentage, rec.result_status)
        rec.class_rank = None

    # Standard competition ranking (1, 1, 3) on (percentage, total_obtained) among Pass students
    pass_recs = [r for r in records if r.result_status == "Pass" and r.total_max > 0]
    pass_recs.sort(key=lambda r: (float(r.percentage), float(r.total_obtained)), reverse=True)
    prev_key = None
    current_rank = 0
    for idx, rec in enumerate(pass_recs, start=1):
        score_key = (float(rec.percentage), float(rec.total_obtained))
        if score_key != prev_key:
            current_rank = idx
            prev_key = score_key
        rec.class_rank = current_rank

    db.session.flush()
    return compute_session_analytics(session_obj, records=records)


def validate_session_for_publish(session_obj: ResultSession) -> dict:
    """Return full pre-publish validation report: missing marks, >max errors, duplicate roll numbers, checklist."""
    students = get_session_students(session_obj)
    subjects = list(session_obj.subjects)
    records = ensure_session_records(session_obj)
    rec_by_st = {r.student_id: r for r in records}

    # 1. Duplicate roll numbers in class/section
    roll_counts = Counter((st.roll_number or "").strip() for st in students if (st.roll_number or "").strip())
    duplicate_rolls = [roll for roll, cnt in roll_counts.items() if cnt > 1]

    # 2. Missing marks & out-of-range marks
    missing_entries = []
    above_max_errors = []
    complete_students = 0

    for st in students:
        rec = rec_by_st.get(st.id)
        m_map = {m.result_subject_id: m for m in rec.marks} if rec else {}
        st_missing = []
        for rsub in subjects:
            m = m_map.get(rsub.id)
            if not m or (not m.is_absent and not m.is_exempt and m.marks_obtained is None):
                st_missing.append(rsub.subject_name)
            elif m and not m.is_absent and not m.is_exempt and m.marks_obtained is not None:
                if float(m.marks_obtained) > float(rsub.max_marks) or float(m.marks_obtained) < 0:
                    above_max_errors.append({
                        "student": st.full_name,
                        "roll": st.roll_number,
                        "subject": rsub.subject_name,
                        "marks": m.marks_obtained,
                        "max_marks": rsub.max_marks,
                    })
        if st_missing:
            missing_entries.append({
                "student_id": st.id,
                "student": st.full_name,
                "roll": st.roll_number,
                "missing_subjects": st_missing,
            })
        elif len(subjects) > 0:
            complete_students += 1

    blocking_errors = []
    if len(subjects) == 0:
        blocking_errors.append("Add at least one subject before publishing.")
    if len(students) == 0:
        blocking_errors.append("No active students found in this class/section.")
    if above_max_errors:
        blocking_errors.append(f"{len(above_max_errors)} mark entry exceeds maximum marks or is negative.")
    if duplicate_rolls:
        blocking_errors.append(f"Duplicate roll number(s) found: {', '.join(duplicate_rolls)}.")
    if missing_entries:
        sample = "; ".join(
            f"{m['student']} ({m['roll'] or 'No Roll'}): {', '.join(m['missing_subjects'])}"
            for m in missing_entries[:5]
        )
        more = f" (+{len(missing_entries) - 5} more)" if len(missing_entries) > 5 else ""
        blocking_errors.append(
            f"{len(missing_entries)} student(s) have missing marks — {sample}{more}."
        )

    checklist = [
        {"label": f"Subjects configured ({len(subjects)})", "ok": len(subjects) > 0},
        {"label": f"Enrolled students found ({len(students)})", "ok": len(students) > 0},
        {"label": f"All students marks entered ({complete_students}/{len(students)})", "ok": len(students) > 0 and complete_students == len(students)},
        {"label": "Zero marks above maximum", "ok": len(above_max_errors) == 0},
        {"label": "No duplicate roll numbers", "ok": len(duplicate_rolls) == 0},
    ]

    return {
        "total_students": len(students),
        "complete_students": complete_students,
        "missing_entries": missing_entries,
        "above_max_errors": above_max_errors,
        "duplicate_rolls": duplicate_rolls,
        "blocking_errors": blocking_errors,
        "checklist": checklist,
        "can_publish": len(blocking_errors) == 0,
        "all_complete": len(blocking_errors) == 0 and len(missing_entries) == 0,
    }


def compute_session_analytics(session_obj: ResultSession, records: list | None = None) -> dict:
    """Compute class summary, subject-wise average/topper, weak students list, and grade distribution."""
    if records is None:
        records = list(session_obj.records)
    subjects = list(session_obj.subjects)

    evaluated = [r for r in records if r.result_status in ("Pass", "Fail") and r.total_max > 0]
    pass_count = sum(1 for r in evaluated if r.result_status == "Pass")
    fail_count = sum(1 for r in evaluated if r.result_status == "Fail")
    incomplete_count = len(records) - len(evaluated)

    avg_pct = round(sum(float(r.percentage) for r in evaluated) / len(evaluated), 2) if evaluated else 0.0
    highest_pct = max((float(r.percentage) for r in evaluated), default=0.0)
    lowest_pct = min((float(r.percentage) for r in evaluated), default=0.0)
    pass_pct = round((pass_count / len(evaluated)) * 100.0, 1) if evaluated else 0.0

    # Grade distribution
    scale_grades = [b["grade"] for b in session_obj.grade_scale]
    grade_counts = {g: 0 for g in scale_grades}
    for r in evaluated:
        grade_counts[r.grade] = grade_counts.get(r.grade, 0) + 1

    # Subject-wise stats & toppers
    subject_stats = []
    for rsub in subjects:
        sub_marks = []
        sub_pass = 0
        sub_ab = 0
        for r in records:
            m = next((x for x in r.marks if x.result_subject_id == rsub.id), None)
            if not m or m.is_exempt:
                continue
            if m.is_absent:
                sub_ab += 1
                sub_marks.append((0.0, r.student))
                continue
            if m.marks_obtained is not None:
                sub_marks.append((float(m.effective_marks), r.student))
                if m.is_pass:
                    sub_pass += 1
        avg_m = round(sum(x[0] for x in sub_marks) / len(sub_marks), 2) if sub_marks else 0.0
        top_m = max((x[0] for x in sub_marks), default=0.0)
        toppers = [x[1].full_name for x in sub_marks if x[0] == top_m and top_m > 0 and x[1]]
        subject_stats.append({
            "subject": rsub,
            "count": len(sub_marks),
            "avg": avg_m,
            "highest": top_m,
            "toppers": toppers[:3],
            "pass_count": sub_pass,
            "pass_pct": round((sub_pass / len(sub_marks)) * 100.0, 1) if sub_marks else 0.0,
            "absent_count": sub_ab,
        })

    weak_students = [
        r for r in records
        if r.result_status == "Fail" or (r.result_status == "Pass" and float(r.percentage) < 45.0)
    ]
    weak_students.sort(key=lambda r: float(r.percentage))

    return {
        "total_students": len(records),
        "evaluated_count": len(evaluated),
        "pass_count": pass_count,
        "fail_count": fail_count,
        "incomplete_count": incomplete_count,
        "avg_pct": avg_pct,
        "highest_pct": highest_pct,
        "lowest_pct": lowest_pct,
        "pass_pct": pass_pct,
        "grade_counts": grade_counts,
        "subject_stats": subject_stats,
        "weak_students": weak_students,
    }


def snapshot_record(record: StudentResultRecord) -> dict:
    return {
        "version": int(record.version or 1),
        "at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC"),
        "total_obtained": float(record.total_obtained or 0.0),
        "total_max": float(record.total_max or 0.0),
        "percentage": float(record.percentage or 0.0),
        "grade": record.grade,
        "result_status": record.result_status,
        "class_rank": record.class_rank,
        "overall_remarks": record.overall_remarks or "",
        "marks": {
            str(m.result_subject_id): {
                "marks": m.marks_obtained,
                "grace": m.grace_marks,
                "grace_reason": m.grace_reason,
                "absent": m.is_absent,
                "exempt": m.is_exempt,
                "effective": m.effective_marks,
            }
            for m in record.marks
        },
    }


def log_result_audit(
    session_obj: ResultSession,
    actor_user,
    action: str,
    reason: str = "",
    student_id: int | None = None,
    old_val=None,
    new_val=None,
):
    db.session.add(ResultAuditLog(
        school_id=session_obj.school_id,
        session_id=session_obj.id,
        student_id=student_id,
        actor_user_id=actor_user.id if actor_user else None,
        action=action[:40],
        reason=(reason or "")[:300],
        old_value_json=json.dumps(old_val, default=str) if old_val is not None else "",
        new_value_json=json.dumps(new_val, default=str) if new_val is not None else "",
    ))


def generate_marks_template_csv(session_obj: ResultSession) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    subjects = list(session_obj.subjects)
    header = ["roll_number", "student_name"]
    for s in subjects:
        header.append(f"{s.subject_name} (Max {s.max_marks:g})")
    header.append("overall_remarks")
    w.writerow(header)

    records = ensure_session_records(session_obj)
    for rec in records:
        st = rec.student
        m_map = rec.marks_by_subject_id
        row = [st.roll_number if st else "", st.full_name if st else ""]
        for s in subjects:
            m = m_map.get(s.id)
            if not m:
                row.append("")
            elif m.is_absent:
                row.append("AB")
            elif m.is_exempt:
                row.append("EX")
            elif m.marks_obtained is not None:
                row.append(f"{m.marks_obtained:g}")
            else:
                row.append("")
        row.append(rec.overall_remarks or "")
        w.writerow(row)
    return buf.getvalue()


def export_session_backup_csv(session_obj: ResultSession) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    subjects = list(session_obj.subjects)
    header = ["Roll No", "Admission No", "Student Name", "Class/Section"]
    for s in subjects:
        header.extend([f"{s.subject_name} Marks", f"{s.subject_name} Grace", f"{s.subject_name} Grade"])
    header.extend(["Total Obtained", "Total Max", "Percentage", "Grade", "Division", "Rank", "Status", "Version", "Remarks"])
    w.writerow(header)

    records = ensure_session_records(session_obj)
    for rec in records:
        st = rec.student
        m_map = rec.marks_by_subject_id
        row = [
            st.roll_number if st else "",
            st.admission_no if st else "",
            st.full_name if st else "",
            st.class_section if st else "",
        ]
        for s in subjects:
            m = m_map.get(s.id)
            if not m:
                row.extend(["", "", ""])
            elif m.is_absent:
                row.extend(["AB", "0", "AB"])
            elif m.is_exempt:
                row.extend(["EX", "0", "EX"])
            else:
                row.extend([
                    "" if m.marks_obtained is None else f"{m.marks_obtained:g}",
                    f"{m.grace_marks or 0:g}",
                    m.subject_grade or "",
                ])
        row.extend([
            f"{rec.total_obtained:g}",
            f"{rec.total_max:g}",
            f"{rec.percentage}",
            rec.grade,
            rec.division,
            rec.class_rank or "",
            rec.result_status,
            rec.version,
            rec.overall_remarks or "",
        ])
        w.writerow(row)
    return buf.getvalue()


def import_marks_from_file(session_obj: ResultSession, file_storage, actor_user, allowed_subject_ids: set | None = None) -> dict:
    """Import marks from CSV or XLSX with strict validation and detailed row-level error report."""
    filename = (getattr(file_storage, "filename", "") or "").lower()
    raw_bytes = file_storage.read()
    rows = []

    if filename.endswith(".xlsx"):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True)
        ws = wb.active
        for r in ws.iter_rows(values_only=True):
            rows.append(["" if c is None else str(c).strip() for c in r])
    else:
        text = raw_bytes.decode("utf-8-sig", errors="replace")
        reader = csv.reader(io.StringIO(text))
        rows = [[c.strip() for c in r] for r in reader if any(c.strip() for c in r)]

    if len(rows) < 2:
        return {"imported_cells": 0, "updated_students": 0, "errors": ["File is empty or has no data rows."]}

    headers = [h.strip() for h in rows[0]]
    lower_headers = [h.lower() for h in headers]

    roll_col = None
    for idx, h in enumerate(lower_headers):
        if h in ("roll_number", "roll", "roll no", "roll_no", "rollno"):
            roll_col = idx
            break
    if roll_col is None:
        return {"imported_cells": 0, "updated_students": 0, "errors": ["Missing required 'roll_number' column in header."]}

    remarks_col = None
    for idx, h in enumerate(lower_headers):
        if h in ("overall_remarks", "remarks", "remark"):
            remarks_col = idx
            break

    # Map subject columns by matching subject name or code
    subjects = list(session_obj.subjects)
    col_to_subject = {}
    for idx, h in enumerate(headers):
        if idx == roll_col or idx == remarks_col:
            continue
        hl = h.lower()
        base_name = hl.split("(max")[0].strip()
        for s in subjects:
            if base_name == s.subject_name.lower() or (s.subject_code and base_name == s.subject_code.lower()):
                col_to_subject[idx] = s
                break

    if not col_to_subject:
        return {"imported_cells": 0, "updated_students": 0, "errors": ["No subject columns matched this session's subjects. Download the CSV template first."]}

    records = ensure_session_records(session_obj)
    rec_by_roll = {}
    for rec in records:
        if rec.student and rec.student.roll_number:
            rec_by_roll[rec.student.roll_number.strip().lower()] = rec

    errors = []
    imported_cells = 0
    touched_students = set()

    for row_num, r in enumerate(rows[1:], start=2):
        if roll_col >= len(r):
            continue
        roll_val = (r[roll_col] or "").strip()
        if not roll_val:
            continue
        rec = rec_by_roll.get(roll_val.lower())
        if not rec:
            errors.append(f"Row {row_num}: Roll number '{roll_val}' not found in {session_obj.class_label}.")
            continue

        m_map = {m.result_subject_id: m for m in rec.marks}
        for col_idx, rsub in col_to_subject.items():
            if allowed_subject_ids is not None and rsub.id not in allowed_subject_ids:
                continue
            val_str = r[col_idx].strip() if col_idx < len(r) else ""
            if val_str == "":
                continue
            m = m_map.get(rsub.id)
            if not m:
                m = StudentSubjectMark(
                    record_id=rec.id,
                    session_id=session_obj.id,
                    result_subject_id=rsub.id,
                    student_id=rec.student_id,
                )
                db.session.add(m)
                m_map[rsub.id] = m

            up = val_str.upper()
            if up in ("AB", "ABSENT"):
                m.is_absent = True
                m.is_exempt = False
                m.marks_obtained = 0.0
                m.grace_marks = 0.0
                m.entered_by_id = actor_user.id if actor_user else None
                imported_cells += 1
                touched_students.add(rec.student_id)
            elif up in ("EX", "EXEMPT"):
                m.is_exempt = True
                m.is_absent = False
                m.marks_obtained = None
                m.grace_marks = 0.0
                m.entered_by_id = actor_user.id if actor_user else None
                imported_cells += 1
                touched_students.add(rec.student_id)
            else:
                try:
                    num = float(val_str)
                except ValueError:
                    errors.append(f"Row {row_num} ({roll_val} / {rsub.subject_name}): Invalid value '{val_str}'. Use a number, AB, or EX.")
                    continue
                if num < 0 or num > float(rsub.max_marks):
                    errors.append(f"Row {row_num} ({roll_val} / {rsub.subject_name}): Marks {num:g} out of range (0 to {rsub.max_marks:g}).")
                    continue
                m.is_absent = False
                m.is_exempt = False
                m.marks_obtained = round(num, 2)
                m.entered_by_id = actor_user.id if actor_user else None
                imported_cells += 1
                touched_students.add(rec.student_id)

        if remarks_col is not None and remarks_col < len(r) and r[remarks_col].strip():
            rec.overall_remarks = r[remarks_col].strip()[:500]
            touched_students.add(rec.student_id)

    db.session.flush()
    recompute_session_results(session_obj)
    log_result_audit(
        session_obj,
        actor_user,
        "import_csv",
        reason=f"Imported {imported_cells} mark cells across {len(touched_students)} student(s); {len(errors)} error(s).",
        new_val={"imported_cells": imported_cells, "updated_students": len(touched_students), "error_count": len(errors)},
    )
    db.session.commit()
    return {
        "imported_cells": imported_cells,
        "updated_students": len(touched_students),
        "errors": errors,
    }


def check_and_publish_scheduled_sessions(school_id: int | None = None, base_url: str = "") -> int:
    """Auto-publish any scheduled session whose scheduled_publish_at <= now (UTC)."""
    now = datetime.utcnow()
    q = ResultSession.query.filter(
        ResultSession.status.in_(("Draft", "Under Review")),
        ResultSession.scheduled_publish_at.isnot(None),
        ResultSession.scheduled_publish_at <= now,
    )
    if school_id:
        q = q.filter_by(school_id=school_id)
    due = q.all()
    if not due:
        return 0
    count = 0
    from app.services.results.result_notifications import dispatch_publish_notifications
    for sess in due:
        val = validate_session_for_publish(sess)
        if not val["can_publish"]:
            continue
        recompute_session_results(sess)
        sess.status = "Published"
        sess.published_at = now
        sess.unpublished_at = None
        sess.unpublish_reason = ""
        log_result_audit(sess, None, "publish", reason="Auto-published on scheduled publish time.")
        if sess.school and not sess.notifications_sent_at:
            dispatch_publish_notifications(sess.school, sess, base_url=base_url)
            sess.notifications_sent_at = now
        count += 1
    if count:
        db.session.commit()
    return count
