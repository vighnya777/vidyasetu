import io
from datetime import datetime
import qrcode
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle
from reportlab.lib.utils import ImageReader


DEEP_GREEN = colors.HexColor("#0D3B26")
EMERALD = colors.HexColor("#059669")
AMBER = colors.HexColor("#F59E0B")
SOFT_BG = colors.HexColor("#F4F7F5")
TEXT_DARK = colors.HexColor("#111827")
TEXT_MUTED = colors.HexColor("#6B7280")


def _draw_vidyasetu_book_logo(c, x, y, scale=1.0):
    """Draw VidyaSetu open book with amber vidyasetu arc."""
    c.saveState()
    c.translate(x, y)
    c.scale(scale, scale)
    # Amber vidyasetu arc
    c.setFillColor(AMBER)
    c.circle(16, 15, 6, stroke=0, fill=1)
    c.setStrokeColor(AMBER)
    c.setLineWidth(1.5)
    for dx, dy in [(-10, 6), (-6, 11), (0, 13), (6, 11), (10, 6)]:
        c.line(16 + dx * 0.65, 15 + dy * 0.65, 16 + dx, 15 + dy)
    # Open book pages
    c.setFillColor(colors.white)
    c.setStrokeColor(DEEP_GREEN)
    c.setLineWidth(1.5)
    c.rect(3, 3, 13, 10, fill=1, stroke=1)
    c.rect(16, 3, 13, 10, fill=1, stroke=1)
    c.restoreState()


def _draw_header(c, school, title, subtitle=""):
    w, h = A4
    c.setFillColor(DEEP_GREEN)
    c.rect(0, h - 82, w, 82, fill=1, stroke=0)
    _draw_vidyasetu_book_logo(c, 36, h - 62, scale=1.15)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 17)
    c.drawString(82, h - 38, (school.name if school else "School").upper())
    c.setFont("Helvetica", 9.5)
    c.setFillColor(colors.HexColor("#D1FAE5"))
    c.drawString(82, h - 54, f"{school.address or ''}  |  Phone: {school.phone or ''}")
    c.drawString(82, h - 68, f"{school.tagline or 'Smart School. Brighter Future.'}  •  Powered by VidyaSetu")

    c.setFillColor(EMERALD)
    c.roundRect(36, h - 118, w - 72, 26, 6, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 11)
    c.drawCentredString(w / 2, h - 109, title.upper())
    if subtitle:
        c.setFillColor(TEXT_MUTED)
        c.setFont("Helvetica", 9)
        c.drawCentredString(w / 2, h - 134, subtitle)


def generate_fee_receipt_pdf(school, receipt):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    _draw_header(c, school, "Official Fee Payment Receipt", f"Receipt No: {receipt.receipt_no}")

    student = receipt.student
    payment = receipt.payment
    invoice = payment.invoice if payment else None

    y = h - 165
    rows = [
        ["Receipt Number", receipt.receipt_no, "Payment Date", receipt.created_at.strftime("%d %b %Y, %I:%M %p")],
        ["Student Name", student.full_name if student else "-", "Roll Number", student.roll_number if student else "-"],
        ["Class & Section", student.class_section if student else "-", "Admission No", student.admission_no if student else "-"],
        ["Fee Description", invoice.fee_label if invoice else "Tuition Fee", "Payment Mode", receipt.mode],
        ["Transaction Ref", payment.gateway_payment_id if payment else "-", "Status", "PAID"],
    ]
    tbl = Table(rows, colWidths=[110, 155, 110, 145])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), SOFT_BG),
        ("BACKGROUND", (2, 0), (2, -1), SOFT_BG),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9.5),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#D1D5DB")),
        ("PADDING", (0, 0), (-1, -1), 8),
    ]))
    tbl.wrapOn(c, w, h)
    tbl.drawOn(c, 36, y - 135)

    # Amount summary box
    box_y = y - 210
    c.setFillColor(SOFT_BG)
    c.roundRect(36, box_y, w - 72, 54, 8, fill=1, stroke=1)
    c.setFillColor(DEEP_GREEN)
    c.setFont("Helvetica-Bold", 13)
    c.drawString(52, box_y + 30, f"Amount Paid: INR {receipt.amount:,.2f}")
    c.setFont("Helvetica", 9.5)
    c.setFillColor(TEXT_MUTED)
    bal = invoice.balance_due if invoice else 0.0
    c.drawString(52, box_y + 12, f"Remaining Balance on Invoice: INR {bal:,.2f}")

    c.setFont("Helvetica", 9)
    c.setFillColor(TEXT_MUTED)
    c.drawString(36, 90, "This is a computer-generated receipt and does not require a physical signature.")
    c.drawString(36, 74, f"Generated on {datetime.utcnow().strftime('%d %b %Y')} via VidyaSetu ERP")
    c.drawRightString(w - 36, 90, "Authorized Signatory")
    c.showPage()
    c.save()
    buf.seek(0)
    return buf


def generate_report_card_pdf(school, report_card, marks):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    exam_name = report_card.exam.name if report_card.exam else "Examination"
    _draw_header(c, school, f"Student Progress Report Card — {exam_name}", f"Academic Year: {school.academic_year_label}")

    student = report_card.student
    y = h - 165
    info = [
        ["Student Name", student.full_name, "Roll Number", student.roll_number],
        ["Class & Section", student.class_section, "Admission No", student.admission_no],
        ["Attendance", f"{report_card.attendance_pct:.1f}%", "Class Rank", f"#{report_card.class_rank}"],
    ]
    t1 = Table(info, colWidths=[110, 155, 110, 145])
    t1.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), SOFT_BG),
        ("BACKGROUND", (2, 0), (2, -1), SOFT_BG),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9.5),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#D1D5DB")),
        ("PADDING", (0, 0), (-1, -1), 7),
    ]))
    t1.wrapOn(c, w, h)
    t1.drawOn(c, 36, y - 80)

    # Marks table
    m_rows = [["Subject", "Max Marks", "Marks Obtained", "Grade", "Status"]]
    for m in marks:
        subj_name = m.subject.name if m.subject else "Subject"
        st = "PASS" if m.marks_obtained >= (m.subject.pass_marks if m.subject else 35) else "FAIL"
        m_rows.append([subj_name, f"{m.max_marks:.0f}", f"{m.marks_obtained:.0f}", m.grade or "-", st])
    m_rows.append([
        "TOTAL",
        f"{report_card.total_max:.0f}",
        f"{report_card.total_obtained:.0f}",
        report_card.overall_grade,
        f"{report_card.result_status} ({report_card.percentage:.1f}%)",
    ])
    t2 = Table(m_rows, colWidths=[180, 80, 100, 70, 90])
    t2.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), DEEP_GREEN),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("BACKGROUND", (0, -1), (-1, -1), SOFT_BG),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("ALIGN", (1, 1), (-1, -1), "CENTER"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#D1D5DB")),
        ("PADDING", (0, 0), (-1, -1), 8),
    ]))
    t2.wrapOn(c, w, h)
    table_h = len(m_rows) * 26
    t2.drawOn(c, 36, y - 110 - table_h)

    rem_y = y - 155 - table_h
    c.setFont("Helvetica-Bold", 10)
    c.setFillColor(TEXT_DARK)
    c.drawString(36, rem_y, "Class Teacher's Remarks:")
    c.setFont("Helvetica", 10)
    c.setFillColor(TEXT_MUTED)
    c.drawString(36, rem_y - 16, report_card.teacher_remarks or "Consistent effort and good discipline.")

    c.setFont("Helvetica-Bold", 9.5)
    c.setFillColor(TEXT_DARK)
    c.drawString(50, 95, "Class Teacher")
    c.drawCentredString(w / 2, 95, "Parent Signature")
    c.drawRightString(w - 50, 95, "Principal")
    c.showPage()
    c.save()
    buf.seek(0)
    return buf


def generate_student_id_card_pdf(school, student):
    buf = io.BytesIO()
    card_w, card_h = 86 * mm, 54 * mm
    c = canvas.Canvas(buf, pagesize=(card_w, card_h))
    c.setFillColor(DEEP_GREEN)
    c.rect(0, card_h - 14 * mm, card_w, 14 * mm, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(6 * mm, card_h - 8 * mm, (school.name if school else "School").upper())
    c.setFont("Helvetica", 6.5)
    c.drawString(6 * mm, card_h - 12 * mm, f"STUDENT IDENTITY CARD • {school.academic_year_label}")

    c.setFillColor(TEXT_DARK)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(6 * mm, card_h - 22 * mm, student.full_name)
    c.setFont("Helvetica", 7.5)
    c.drawString(6 * mm, card_h - 27 * mm, f"Class: {student.class_section}   |   Roll: {student.roll_number}")
    c.drawString(6 * mm, card_h - 32 * mm, f"Adm No: {student.admission_no}")
    c.drawString(6 * mm, card_h - 37 * mm, f"Blood Group: {student.blood_group or 'N/A'}")
    parent = student.primary_parent
    if parent:
        c.drawString(6 * mm, card_h - 42 * mm, f"Emergency: {parent.primary_mobile}")

    # QR code
    qr_img = qrcode.make(f"VIDYASETU|{student.admission_no}|{student.roll_number}|{student.full_name}")
    qr_buf = io.BytesIO()
    qr_img.save(qr_buf, format="PNG")
    qr_buf.seek(0)
    c.drawImage(ImageReader(qr_buf), card_w - 22 * mm, 6 * mm, width=17 * mm, height=17 * mm)

    c.setFillColor(EMERALD)
    c.rect(0, 0, card_w, 3 * mm, fill=1, stroke=0)
    c.showPage()
    c.save()
    buf.seek(0)
    return buf


def generate_certificate_pdf(school, cert):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    _draw_header(c, school, f"{cert.cert_type} Certificate", f"Serial No: {cert.serial_no}")
    student = cert.student
    parent = student.primary_parent
    father = parent.father_name if parent else "Parent/Guardian"

    c.setStrokeColor(DEEP_GREEN)
    c.setLineWidth(1.5)
    c.roundRect(36, 120, w - 72, h - 290, 12, stroke=1, fill=0)

    c.setFont("Helvetica", 12)
    c.setFillColor(TEXT_DARK)
    y = h - 220
    lines = [
        f"Date of Issue: {cert.created_at.strftime('%d %B %Y')}",
        "",
        f"This is to certify that {student.full_name}, son/daughter of {father},",
        f"bearing Admission No. {student.admission_no} and Roll No. {student.roll_number},",
        f"is/was a bonafide student of Class {student.class_section} at {school.name}",
        f"during the academic session {school.academic_year_label}.",
        "",
        f"Certificate Category: {cert.cert_type}",
        f"Remarks: {cert.remarks or 'Conduct and character have been found satisfactory.'}",
    ]
    for line in lines:
        c.drawString(64, y, line)
        y -= 24

    c.setFont("Helvetica-Bold", 11)
    c.drawRightString(w - 64, 165, "Principal")
    c.setFont("Helvetica", 9.5)
    c.drawRightString(w - 64, 150, school.name)
    c.showPage()
    c.save()
    buf.seek(0)
    return buf


def generate_admit_card_pdf(school, exam, student):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    _draw_header(c, school, f"Examination Admit Card — {exam.name}", f"Session: {school.academic_year_label}")
    rows = [
        ["Student Name", student.full_name, "Roll Number", student.roll_number],
        ["Class & Section", student.class_section, "Admission No", student.admission_no],
        ["Exam Dates", f"{exam.start_date or 'TBA'} to {exam.end_date or 'TBA'}", "Status", "ELIGIBLE"],
    ]
    tbl = Table(rows, colWidths=[110, 155, 110, 145])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), SOFT_BG),
        ("BACKGROUND", (2, 0), (2, -1), SOFT_BG),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#D1D5DB")),
        ("PADDING", (0, 0), (-1, -1), 8),
    ]))
    tbl.wrapOn(c, w, h)
    tbl.drawOn(c, 36, h - 260)
    c.setFont("Helvetica", 9.5)
    c.drawString(36, h - 300, "Instructions: Please carry this admit card and school ID card to the examination hall.")
    c.drawRightString(w - 36, h - 350, "Controller of Examinations / Principal")
    c.showPage()
    c.save()
    buf.seek(0)
    return buf


def generate_payslip_pdf(school, payroll):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    _draw_header(c, school, f"Staff Salary Payslip — {payroll.month_label}", f"Employee Code: {payroll.staff.employee_code}")
    rows = [
        ["Employee Name", payroll.staff.full_name, "Designation", payroll.staff.designation],
        ["Department", payroll.staff.department, "Status", payroll.status],
        ["Basic Salary", f"INR {payroll.basic_salary:,.2f}", "PF Deduction", f"INR {payroll.pf_deduction:,.2f}"],
        ["Allowances", f"INR {payroll.allowances:,.2f}", "ESI / TDS / Other", f"INR {(payroll.esi_deduction + payroll.tds_deduction + payroll.other_deductions):,.2f}"],
        ["NET SALARY PAYABLE", f"INR {payroll.net_salary:,.2f}", "", ""],
    ]
    tbl = Table(rows, colWidths=[125, 135, 125, 135])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), SOFT_BG),
        ("BACKGROUND", (2, 0), (2, -1), SOFT_BG),
        ("BACKGROUND", (0, -1), (-1, -1), SOFT_BG),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#D1D5DB")),
        ("PADDING", (0, 0), (-1, -1), 8),
    ]))
    tbl.wrapOn(c, w, h)
    tbl.drawOn(c, 36, h - 310)
    c.showPage()
    c.save()
    buf.seek(0)
    return buf


def generate_generic_table_pdf(school, title, headers, rows):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    _draw_header(c, school, title, f"Exported on {datetime.utcnow().strftime('%d %b %Y %H:%M UTC')}")
    data = [headers] + [[str(col) for col in row] for row in rows[:35]]
    col_w = (w - 72) / max(len(headers), 1)
    tbl = Table(data, colWidths=[col_w] * len(headers))
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), DEEP_GREEN),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D1D5DB")),
        ("PADDING", (0, 0), (-1, -1), 5),
    ]))
    tbl.wrapOn(c, w, h)
    tbl_h = len(data) * 18
    tbl.drawOn(c, 36, max(60, h - 160 - tbl_h))
    c.showPage()
    c.save()
    buf.seek(0)
    return buf


def generate_activity_receipt_pdf(school, activity_fee):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    c.setFillColor(colors.HexColor("#0D3B26"))
    c.rect(0, h - 90, w, 90, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(40, h - 45, school.name)
    c.setFont("Helvetica", 10)
    c.drawString(40, h - 65, f"{activity_fee.category.upper()} / ACTIVITY FEE RECEIPT")

    c.setFillColor(colors.HexColor("#111827"))
    y = h - 135
    rows = [
        ("Receipt No", activity_fee.receipt_no or "-"),
        ("Date", activity_fee.paid_at.strftime("%d %b %Y %I:%M %p") if activity_fee.paid_at else "-"),
        ("Student Name", activity_fee.student.full_name if activity_fee.student else "-"),
        ("Class / Roll", f"{activity_fee.student.class_section} (Roll {activity_fee.student.roll_number})" if activity_fee.student else "-"),
        ("Category", activity_fee.category),
        ("Particulars", activity_fee.item_label),
        ("Amount Paid", f"INR {activity_fee.amount:,.2f}"),
        ("Payment Mode", activity_fee.payment_mode or "Cash"),
        ("Status", activity_fee.status),
    ]
    for label, val in rows:
        c.setFont("Helvetica-Bold", 10)
        c.drawString(45, y, f"{label}:")
        c.setFont("Helvetica", 10)
        c.drawString(180, y, str(val))
        y -= 24
    c.setFont("Helvetica-Oblique", 9)
    c.setFillColor(colors.HexColor("#6B7280"))
    c.drawString(45, 50, "Computer-generated receipt — Powered by VidyaSetu")
    c.showPage()
    c.save()
    buf.seek(0)
    return buf
