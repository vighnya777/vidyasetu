import io
import os
import zipfile
from datetime import datetime, timedelta
import qrcode
from flask import current_app
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

FOREST = colors.HexColor("#0D3B26")
EMERALD = colors.HexColor("#059669")
LIGHT_GREEN = colors.HexColor("#ECFDF5")
IVORY = colors.HexColor("#F7F6F2")
GOLD = colors.HexColor("#F59E0B")
SLATE = colors.HexColor("#374151")
MUTED = colors.HexColor("#6B7280")
RED = colors.HexColor("#B91C1C")
BORDER = colors.HexColor("#D1D5DB")


def _make_qr_reader(data_url: str) -> ImageReader:
    qr = qrcode.QRCode(version=1, box_size=5, border=2)
    qr.add_data(data_url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0D3B26", back_color="white").convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return ImageReader(buf)


def _try_student_photo(student) -> ImageReader | None:
    if not student:
        return None
    photo_rel = ""
    if getattr(student, "user", None) and getattr(student.user, "profile_photo", ""):
        photo_rel = student.user.profile_photo
    elif getattr(student, "photo_path", ""):
        photo_rel = student.photo_path
    if not photo_rel:
        return None
    candidates = [
        photo_rel,
        os.path.join(current_app.root_path, "static", photo_rel.lstrip("/")),
        os.path.join(current_app.root_path, "static", "uploads", os.path.basename(photo_rel)),
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            try:
                return ImageReader(path)
            except Exception:
                continue
    return None


def generate_official_report_card_pdf(school, session_obj, record, verify_url: str) -> bytes:
    """Generate print-friendly A4 Official Report Card PDF with QR code verification."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    student = record.student

    # Outer border
    c.setStrokeColor(FOREST)
    c.setLineWidth(1.5)
    c.rect(12 * mm, 12 * mm, w - 24 * mm, h - 24 * mm)
    c.setStrokeColor(GOLD)
    c.setLineWidth(0.6)
    c.rect(14 * mm, 14 * mm, w - 28 * mm, h - 28 * mm)

    # Top Header Banner
    banner_h = 28 * mm
    banner_y = h - 14 * mm - banner_h
    c.setFillColor(FOREST)
    c.rect(14 * mm, banner_y, w - 28 * mm, banner_h, fill=1, stroke=0)

    # School monogram circle
    c.setFillColor(GOLD)
    c.circle(26 * mm, banner_y + banner_h / 2, 8 * mm, fill=1, stroke=0)
    c.setFillColor(FOREST)
    c.setFont("Helvetica-Bold", 13)
    initials = "".join(p[0] for p in (school.name or "VS").split()[:2]).upper()
    c.drawCentredString(26 * mm, banner_y + banner_h / 2 - 4.5, initials)

    # School title & session info
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 15)
    c.drawString(38 * mm, banner_y + 18 * mm, (school.name or "VidyaSetu")[:52])
    c.setFont("Helvetica", 8.5)
    c.setFillColor(colors.HexColor("#D1FAE5"))
    c.drawString(38 * mm, banner_y + 12.5 * mm, (school.address or school.tagline or "Official Academic Transcript")[:75])
    c.setFillColor(GOLD)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(38 * mm, banner_y + 5.5 * mm, f"OFFICIAL REPORT CARD  •  {session_obj.name}  ({session_obj.academic_year})")

    # Updated badge if corrected post-publish
    if record.is_updated:
        c.setFillColor(GOLD)
        c.roundRect(w - 44 * mm, banner_y + 17 * mm, 26 * mm, 6.5 * mm, 2 * mm, fill=1, stroke=0)
        c.setFillColor(FOREST)
        c.setFont("Helvetica-Bold", 7.5)
        c.drawCentredString(w - 31 * mm, banner_y + 19.2 * mm, f"UPDATED v{record.version}")

    # Student Details Card
    y = banner_y - 6 * mm
    card_h = 30 * mm
    c.setFillColor(IVORY)
    c.setStrokeColor(BORDER)
    c.setLineWidth(0.6)
    c.roundRect(18 * mm, y - card_h, w - 36 * mm, card_h, 3 * mm, fill=1, stroke=1)

    photo_reader = _try_student_photo(student)
    photo_x = w - 42 * mm
    photo_y = y - card_h + 3.5 * mm
    if photo_reader:
        c.drawImage(photo_reader, photo_x, photo_y, width=21 * mm, height=23 * mm, preserveAspectRatio=True, mask="auto")
    else:
        c.setFillColor(LIGHT_GREEN)
        c.setStrokeColor(EMERALD)
        c.roundRect(photo_x, photo_y, 21 * mm, 23 * mm, 2 * mm, fill=1, stroke=1)
        c.setFillColor(FOREST)
        c.setFont("Helvetica-Bold", 14)
        st_init = "".join(p[0] for p in (student.full_name if student else "ST").split()[:2]).upper()
        c.drawCentredString(photo_x + 10.5 * mm, photo_y + 9.5 * mm, st_init)

    c.setFillColor(FOREST)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(22 * mm, y - 7 * mm, student.full_name if student else "Student")

    c.setFont("Helvetica", 8.5)
    c.setFillColor(SLATE)
    left_info = [
        f"Roll Number: {student.roll_number if student else '-'}",
        f"GR / Adm No: {(student.gr_number or student.admission_no) if student else '-'}",
        f"Class & Section: {student.class_section if student else session_obj.class_label}",
    ]
    att_str = (
        f"{record.attendance_present} / {record.attendance_total} days"
        if record.attendance_total
        else "—"
    )
    right_info = [
        f"Exam Type: {session_obj.exam_type}",
        f"Academic Year: {session_obj.academic_year}",
        f"Attendance: {att_str}",
    ]
    for i, txt in enumerate(left_info):
        c.drawString(22 * mm, y - 13.5 * mm - (i * 5.2 * mm), txt)
    for i, txt in enumerate(right_info):
        c.drawString(92 * mm, y - 13.5 * mm - (i * 5.2 * mm), txt)

    # Subject-wise Marks Table
    y = y - card_h - 7 * mm
    col_x = [18 * mm, 76 * mm, 94 * mm, 112 * mm, 131 * mm, 148 * mm, 166 * mm, w - 18 * mm]
    headers = ["Subject", "Max", "Pass", "Obtained", "Grace", "Total", "Grade / Status"]

    row_h = 7.5 * mm
    c.setFillColor(FOREST)
    c.rect(col_x[0], y - row_h, col_x[-1] - col_x[0], row_h, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 8.5)
    for i, hdr in enumerate(headers):
        c.drawString(col_x[i] + 2 * mm, y - 5.2 * mm, hdr)

    y -= row_h
    m_map = record.marks_by_subject_id
    subjects = list(session_obj.subjects)
    c.setFont("Helvetica", 8.5)
    for idx, rsub in enumerate(subjects):
        if y < 68 * mm:
            break
        m = m_map.get(rsub.id)
        bg = colors.white if idx % 2 == 0 else IVORY
        c.setFillColor(bg)
        c.setStrokeColor(BORDER)
        c.setLineWidth(0.4)
        c.rect(col_x[0], y - row_h, col_x[-1] - col_x[0], row_h, fill=1, stroke=1)

        if not m:
            obt_txt, grace_txt, tot_txt, st_txt = "—", "—", "—", "Pending"
            st_col = MUTED
        elif m.is_absent:
            obt_txt, grace_txt, tot_txt, st_txt = "AB", "0", "0", "AB (Fail)"
            st_col = RED
        elif m.is_exempt:
            obt_txt, grace_txt, tot_txt, st_txt = "EX", "—", "EX", "Exempt"
            st_col = MUTED
        else:
            obt_txt = "—" if m.marks_obtained is None else f"{m.marks_obtained:g}"
            grace_txt = f"+{m.grace_marks:g}" if (m.grace_marks or 0) > 0 else "0"
            tot_txt = f"{m.effective_marks:g}"
            st_txt = f"{m.subject_grade} ({'Pass' if m.is_pass else 'Fail'})"
            st_col = EMERALD if m.is_pass else RED

        c.setFillColor(FOREST)
        c.setFont("Helvetica-Bold", 8.5)
        c.drawString(col_x[0] + 2 * mm, y - 5.2 * mm, rsub.subject_name[:30])
        c.setFont("Helvetica", 8.5)
        c.setFillColor(SLATE)
        c.drawString(col_x[1] + 2 * mm, y - 5.2 * mm, f"{rsub.max_marks:g}")
        c.drawString(col_x[2] + 2 * mm, y - 5.2 * mm, f"{rsub.passing_marks:g}")
        c.drawString(col_x[3] + 2 * mm, y - 5.2 * mm, obt_txt)
        c.drawString(col_x[4] + 2 * mm, y - 5.2 * mm, grace_txt)
        c.setFont("Helvetica-Bold", 8.5)
        c.drawString(col_x[5] + 2 * mm, y - 5.2 * mm, tot_txt)
        c.setFillColor(st_col)
        c.drawString(col_x[6] + 2 * mm, y - 5.2 * mm, st_txt)
        y -= row_h

    # Summary KPI Strip
    y -= 6 * mm
    sum_h = 22 * mm
    c.setFillColor(LIGHT_GREEN)
    c.setStrokeColor(EMERALD)
    c.setLineWidth(0.8)
    c.roundRect(18 * mm, y - sum_h, w - 36 * mm, sum_h, 3 * mm, fill=1, stroke=1)

    metrics = [
        ("GRAND TOTAL", f"{record.total_obtained:g} / {record.total_max:g}"),
        ("PERCENTAGE", f"{record.percentage}%"),
        ("GRADE / DIV", f"{record.grade} · {record.division}"),
        ("CLASS RANK", f"#{record.class_rank}" if record.class_rank else "—"),
        ("RESULT", record.result_status.upper()),
    ]
    box_w = (w - 36 * mm) / len(metrics)
    for i, (lbl, val) in enumerate(metrics):
        bx = 18 * mm + i * box_w
        c.setFillColor(MUTED)
        c.setFont("Helvetica-Bold", 7)
        c.drawCentredString(bx + box_w / 2, y - 7 * mm, lbl)
        c.setFillColor(RED if (lbl == "RESULT" and record.result_status == "Fail") else FOREST)
        c.setFont("Helvetica-Bold", 10 if len(val) < 14 else 8.5)
        c.drawCentredString(bx + box_w / 2, y - 14.5 * mm, val)

    # Rounding & Grace Footnote
    y = y - sum_h - 5 * mm
    c.setFillColor(MUTED)
    c.setFont("Helvetica", 7.5)
    note = f"Rounding Rule: {session_obj.rounding_rule_label}  •  AB = Absent (0 marks)  •  EX = Exempt"
    if record.has_grace_marks:
        note += "  •  Includes approved Grace Marks"
    c.drawString(18 * mm, y, note[:110])

    # Remarks box
    y -= 6 * mm
    rem_h = 16 * mm
    c.setFillColor(colors.white)
    c.setStrokeColor(BORDER)
    c.roundRect(18 * mm, y - rem_h, w - 36 * mm, rem_h, 2 * mm, fill=1, stroke=1)
    c.setFillColor(FOREST)
    c.setFont("Helvetica-Bold", 8)
    c.drawString(21 * mm, y - 5.5 * mm, "Class Teacher / Principal Remarks:")
    c.setFillColor(SLATE)
    c.setFont("Helvetica", 8.5)
    c.drawString(21 * mm, y - 11.5 * mm, (record.overall_remarks or "Keep up the consistent effort and dedication.")[:105])

    # Bottom section: Signatures + QR Code Verification
    sig_y = 26 * mm
    qr_reader = _make_qr_reader(verify_url)
    c.drawImage(qr_reader, w - 46 * mm, sig_y - 2 * mm, width=26 * mm, height=26 * mm)
    c.setFillColor(MUTED)
    c.setFont("Helvetica-Bold", 6.5)
    c.drawCentredString(w - 33 * mm, sig_y - 5.5 * mm, "SCAN TO VERIFY")

    c.setStrokeColor(SLATE)
    c.setLineWidth(0.6)
    c.line(22 * mm, sig_y + 6 * mm, 66 * mm, sig_y + 6 * mm)
    c.line(84 * mm, sig_y + 6 * mm, 132 * mm, sig_y + 6 * mm)
    c.setFillColor(FOREST)
    c.setFont("Helvetica-Bold", 8)
    c.drawCentredString(44 * mm, sig_y + 1.5 * mm, "Class Teacher Signature")
    c.drawCentredString(108 * mm, sig_y + 1.5 * mm, "Principal Signature & Seal")

    ist_now = (datetime.utcnow() + timedelta(hours=5, minutes=30)).strftime("%d %b %Y, %I:%M %p IST")
    c.setFillColor(MUTED)
    c.setFont("Helvetica", 7)
    c.drawString(18 * mm, 16 * mm, f"Issued on {ist_now}  •  Verify ID: {record.verify_token[:12]}  •  Powered by VidyaSetu")

    c.showPage()
    c.save()
    return buf.getvalue()


def generate_bulk_report_cards_zip(school, session_obj, verify_url_builder) -> bytes:
    """Generate a ZIP archive containing A4 Report Card PDFs for every student in the session."""
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as zf:
        for rec in session_obj.records:
            st = rec.student
            roll = (st.roll_number if st else str(rec.student_id)).replace("/", "-")
            name = (st.full_name if st else "Student").replace(" ", "_")
            safe_name = "".join(ch for ch in f"{roll}_{name}" if ch.isalnum() or ch in ("_", "-"))[:60]
            v_url = verify_url_builder(rec.verify_token)
            pdf_bytes = generate_official_report_card_pdf(school, session_obj, rec, v_url)
            zf.writestr(f"{safe_name}_ReportCard.pdf", pdf_bytes)
    return zbuf.getvalue()
