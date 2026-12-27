import io
import os
import textwrap
from datetime import datetime
import qrcode
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle
from reportlab.lib.utils import ImageReader


# VidyaSetu Institutional Palette
DEEP_GREEN = colors.HexColor("#0D3B26")
FOREST_DARK = colors.HexColor("#072216")
EMERALD = colors.HexColor("#059669")
EMERALD_SOFT = colors.HexColor("#ECFDF5")
EMERALD_BORDER = colors.HexColor("#A7F3D0")
AMBER = colors.HexColor("#F59E0B")
AMBER_SOFT = colors.HexColor("#FFFBEB")
IVORY = colors.HexColor("#F7F6F2")
SOFT_BG = colors.HexColor("#F4F7F5")
BORDER_GRAY = colors.HexColor("#D1D5DB")
BORDER_LIGHT = colors.HexColor("#E5E7EB")
TEXT_DARK = colors.HexColor("#111827")
TEXT_BODY = colors.HexColor("#374151")
TEXT_MUTED = colors.HexColor("#6B7280")
RED_DARK = colors.HexColor("#991B1B")
RED_SOFT = colors.HexColor("#FEE2E2")


def _draw_vidyasetu_book_logo(c, x, y, scale=1.0):
    """Draw VidyaSetu open book with Sunrise Amber sunburst emblem."""
    c.saveState()
    c.translate(x, y)
    c.scale(scale, scale)
    # Amber sun core & rays
    c.setFillColor(AMBER)
    c.circle(16, 15, 5.8, stroke=0, fill=1)
    c.setStrokeColor(AMBER)
    c.setLineWidth(1.5)
    for dx, dy in [(-10, 5), (-6, 10.5), (0, 12.5), (6, 10.5), (10, 5)]:
        c.line(16 + dx * 0.65, 15 + dy * 0.65, 16 + dx, 15 + dy)
    # Open book pages
    c.setFillColor(colors.white)
    c.setStrokeColor(DEEP_GREEN)
    c.setLineWidth(1.4)
    c.roundRect(2.5, 2.5, 13.5, 10.5, 1.5, fill=1, stroke=1)
    c.roundRect(16, 2.5, 13.5, 10.5, 1.5, fill=1, stroke=1)
    c.restoreState()


def _make_qr_reader(payload):
    qr = qrcode.QRCode(box_size=6, border=1)
    qr.add_data(payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0D3B26", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return ImageReader(buf)


def _draw_qr_box(c, payload, x, y, size=62, caption="Scan to Verify"):
    """Draw a clean framed QR verification badge."""
    c.saveState()
    c.setFillColor(colors.white)
    c.setStrokeColor(EMERALD_BORDER)
    c.setLineWidth(1)
    c.roundRect(x - 4, y - 4, size + 8, size + 8, 6, fill=1, stroke=1)
    c.drawImage(_make_qr_reader(payload), x, y, width=size, height=size)
    if caption:
        c.setFont("Helvetica-Bold", 6.8)
        c.setFillColor(TEXT_MUTED)
        c.drawCentredString(x + size / 2, y - 13, caption)
    c.restoreState()


def _draw_official_seal(c, cx, cy, radius=32, top_text="OFFICIAL SEAL", mid_text="VERIFIED", bottom_text="VIDYASETU"):
    """Draw a crisp circular institutional seal."""
    c.saveState()
    c.setStrokeColor(EMERALD)
    c.setLineWidth(1.6)
    c.circle(cx, cy, radius, stroke=1, fill=0)
    c.setLineWidth(0.7)
    c.circle(cx, cy, radius - 4, stroke=1, fill=0)
    c.setFillColor(EMERALD_SOFT)
    c.circle(cx, cy, radius - 5, stroke=0, fill=1)

    c.setFillColor(DEEP_GREEN)
    c.setFont("Helvetica-Bold", 6.2)
    c.drawCentredString(cx, cy + 12, top_text[:18])
    c.setFillColor(EMERALD)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawCentredString(cx, cy - 2, mid_text[:14])
    c.setFillColor(TEXT_MUTED)
    c.setFont("Helvetica", 5.8)
    c.drawCentredString(cx, cy - 13, bottom_text[:18])
    c.restoreState()


def _draw_status_stamp(c, x, y, label="PAID", color_hex="#059669", bg_hex="#ECFDF5"):
    """Draw an angled verification stamp (e.g. PAID / ELIGIBLE)."""
    c.saveState()
    c.translate(x, y)
    c.rotate(12)
    c.setFillColor(colors.HexColor(bg_hex))
    c.setStrokeColor(colors.HexColor(color_hex))
    c.setLineWidth(1.8)
    c.roundRect(-36, -12, 72, 24, 5, fill=1, stroke=1)
    c.setFont("Helvetica-Bold", 11)
    c.setFillColor(colors.HexColor(color_hex))
    c.drawCentredString(0, -4, label)
    c.restoreState()


def _draw_header(c, school, title, subtitle="", session_badge=True):
    w, h = A4
    # Deep Forest Emerald header banner
    c.setFillColor(DEEP_GREEN)
    c.rect(0, h - 88, w, 88, fill=1, stroke=0)
    # Sunrise Amber thin accent strip
    c.setFillColor(AMBER)
    c.rect(0, h - 91, w, 3, fill=1, stroke=0)

    _draw_vidyasetu_book_logo(c, 36, h - 63, scale=1.22)
    school_name = (school.name if school else "VidyaSetu Academy").upper()
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 16.5)
    c.drawString(84, h - 37, school_name[:46])

    c.setFont("Helvetica", 8.8)
    c.setFillColor(colors.HexColor("#D1FAE5"))
    addr_line = f"{getattr(school, 'address', '') or 'Institutional Campus'}  |  Tel: {getattr(school, 'phone', '') or 'N/A'}"
    c.drawString(84, h - 53, addr_line[:82])
    tagline = getattr(school, "tagline", "") or "Smart School. Brighter Future."
    c.setFillColor(colors.HexColor("#A7F3D0"))
    c.drawString(84, h - 67, f"{tagline}  •  Powered by VidyaSetu ERP")

    if session_badge:
        sess_txt = f"SESSION {getattr(school, 'academic_year_label', '2026-27')}"
        c.setFillColor(colors.HexColor("#134E35"))
        c.setStrokeColor(colors.HexColor("#34D399"))
        c.setLineWidth(0.7)
        c.roundRect(w - 138, h - 50, 102, 20, 10, fill=1, stroke=1)
        c.setFillColor(colors.HexColor("#A7F3D0"))
        c.setFont("Helvetica-Bold", 7.8)
        c.drawCentredString(w - 87, h - 43, sess_txt)

    # Document Title Ribbon
    c.setFillColor(EMERALD)
    c.roundRect(36, h - 126, w - 72, 26, 6, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 11)
    c.drawCentredString(w / 2, h - 117, title.upper())

    if subtitle:
        c.setFillColor(TEXT_MUTED)
        c.setFont("Helvetica-Bold", 8.8)
        c.drawCentredString(w / 2, h - 142, subtitle)


def _draw_footer(c, school, doc_ref=""):
    w, _ = A4
    c.saveState()
    c.setStrokeColor(BORDER_LIGHT)
    c.setLineWidth(0.8)
    c.line(36, 46, w - 36, 46)
    c.setFont("Helvetica", 7.8)
    c.setFillColor(TEXT_MUTED)
    from datetime import timedelta as _td
    left_txt = f"Generated on {(datetime.utcnow() + _td(hours=5, minutes=30)).strftime('%d %b %Y, %I:%M %p IST')}  •  {school.name if school else 'VidyaSetu'}"
    c.drawString(36, 33, left_txt)
    right_txt = f"{doc_ref + '  •  ' if doc_ref else ''}Powered by VidyaSetu"
    c.drawRightString(w - 36, 33, right_txt)
    # Bottom emerald bar
    c.setFillColor(DEEP_GREEN)
    c.rect(0, 0, w, 10, fill=1, stroke=0)
    c.setFillColor(AMBER)
    c.rect(0, 10, w, 2, fill=1, stroke=0)
    c.restoreState()


def generate_fee_receipt_pdf(school, receipt):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    _draw_header(c, school, "Official Fee Payment Receipt", f"Receipt No: {receipt.receipt_no}")

    student = receipt.student
    payment = receipt.payment
    invoice = payment.invoice if payment else None
    parent = student.primary_parent if student else None

    # Status stamp
    _draw_status_stamp(c, w - 92, h - 168, "PAID", "#059669", "#ECFDF5")

    y = h - 175
    rows = [
        ["Receipt Number", receipt.receipt_no, "Payment Date", receipt.created_at.strftime("%d %b %Y, %I:%M %p")],
        ["Student Name", student.full_name if student else "-", "Roll Number", student.roll_number if student else "-"],
        ["Class & Section", student.class_section if student else "-", "Admission No", student.admission_no if student else "-"],
        ["Parent / Guardian", parent.father_name if parent else "-", "Fee Description", invoice.fee_label if invoice else "Tuition Fee"],
        ["Payment Mode", receipt.mode, "Transaction Ref", payment.gateway_payment_id if payment else "DIRECT"],
    ]
    tbl = Table(rows, colWidths=[108, 156, 108, 151])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), IVORY),
        ("BACKGROUND", (2, 0), (2, -1), IVORY),
        ("TEXTCOLOR", (0, 0), (0, -1), DEEP_GREEN),
        ("TEXTCOLOR", (2, 0), (2, -1), DEEP_GREEN),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
        ("FONTNAME", (1, 0), (1, -1), "Helvetica"),
        ("FONTNAME", (3, 0), (3, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 9.2),
        ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GRAY),
        ("PADDING", (0, 0), (-1, -1), 8),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    tbl.wrapOn(c, w, h)
    tbl.drawOn(c, 36, y - 142)

    # Highlighted Amount Summary Box
    box_y = y - 228
    c.setFillColor(EMERALD_SOFT)
    c.setStrokeColor(EMERALD)
    c.setLineWidth(1.2)
    c.roundRect(36, box_y, w - 72, 66, 10, fill=1, stroke=1)

    c.setFillColor(TEXT_MUTED)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(52, box_y + 46, "TOTAL AMOUNT PAID")
    c.setFillColor(DEEP_GREEN)
    c.setFont("Helvetica-Bold", 19)
    c.drawString(52, box_y + 20, f"INR {receipt.amount:,.2f}")

    bal = invoice.balance_due if invoice else 0.0
    c.setFont("Helvetica-Bold", 9)
    c.setFillColor(TEXT_BODY)
    c.drawRightString(w - 52, box_y + 42, f"Invoice: {invoice.invoice_no if invoice else '-'}")
    c.setFillColor(EMERALD if bal <= 0 else RED_DARK)
    c.drawRightString(w - 52, box_y + 22, f"Remaining Balance: INR {bal:,.2f}")

    # Verification QR + Signature Area
    qr_payload = f"VIDYASETU|RECEIPT|{receipt.receipt_no}|{student.admission_no if student else ''}|{receipt.amount:.2f}"
    _draw_qr_box(c, qr_payload, 44, 118, size=62, caption="Verify Receipt")
    _draw_official_seal(c, w / 2, 148, radius=30, top_text="ACCOUNTS DESK", mid_text="PAID", bottom_text="OFFICIAL")

    c.setStrokeColor(BORDER_GRAY)
    c.line(w - 195, 134, w - 40, 134)
    c.setFont("Helvetica-Bold", 9.5)
    c.setFillColor(DEEP_GREEN)
    c.drawCentredString(w - 117, 120, "Authorized Signatory")
    c.setFont("Helvetica", 8)
    c.setFillColor(TEXT_MUTED)
    c.drawCentredString(w - 117, 108, "Accounts Department")

    c.setFont("Helvetica-Oblique", 8.2)
    c.setFillColor(TEXT_MUTED)
    c.drawString(36, 72, "Note: This is a digitally verified computer-generated receipt and does not require a physical stamp.")

    _draw_footer(c, school, f"Receipt {receipt.receipt_no}")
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
    parent = student.primary_parent if student else None
    y = h - 166

    # Student profile info table
    info = [
        ["Student Name", student.full_name, "Roll Number", student.roll_number],
        ["Class & Section", student.class_section, "Admission No", student.admission_no],
        ["Parent / Guardian", parent.father_name if parent else "-", "Academic Session", school.academic_year_label],
    ]
    t1 = Table(info, colWidths=[108, 156, 108, 151])
    t1.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), IVORY),
        ("BACKGROUND", (2, 0), (2, -1), IVORY),
        ("TEXTCOLOR", (0, 0), (0, -1), DEEP_GREEN),
        ("TEXTCOLOR", (2, 0), (2, -1), DEEP_GREEN),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9.2),
        ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GRAY),
        ("PADDING", (0, 0), (-1, -1), 7),
    ]))
    t1.wrapOn(c, w, h)
    t1.drawOn(c, 36, y - 78)

    # 3 KPI Highlight Cards
    kpi_y = y - 144
    card_w = (w - 72 - 20) / 3.0
    kpis = [
        ("PERCENTAGE & GRADE", f"{report_card.percentage:.1f}% ({report_card.overall_grade})", EMERALD_SOFT, EMERALD),
        ("CLASS RANK", f"Rank #{report_card.class_rank}", AMBER_SOFT, AMBER),
        ("ATTENDANCE", f"{report_card.attendance_pct:.1f}%", IVORY, DEEP_GREEN),
    ]
    for idx, (k_lbl, k_val, bg, accent) in enumerate(kpis):
        kx = 36 + idx * (card_w + 10)
        c.setFillColor(bg)
        c.setStrokeColor(accent)
        c.setLineWidth(1)
        c.roundRect(kx, kpi_y, card_w, 48, 8, fill=1, stroke=1)
        c.setFillColor(TEXT_MUTED)
        c.setFont("Helvetica-Bold", 7.2)
        c.drawCentredString(kx + card_w / 2, kpi_y + 33, k_lbl)
        c.setFillColor(DEEP_GREEN)
        c.setFont("Helvetica-Bold", 13.5)
        c.drawCentredString(kx + card_w / 2, kpi_y + 13, k_val)

    # Marks table with alternating zebra rows
    m_rows = [["Subject", "Max Marks", "Marks Obtained", "Grade", "Result"]]
    for m in marks:
        subj_name = m.subject.name if m.subject else "Subject"
        st_lbl = "PASS" if m.marks_obtained >= (m.subject.pass_marks if m.subject else 35) else "FAIL"
        m_rows.append([subj_name, f"{m.max_marks:.0f}", f"{m.marks_obtained:.0f}", m.grade or "-", st_lbl])
    m_rows.append([
        "GRAND TOTAL",
        f"{report_card.total_max:.0f}",
        f"{report_card.total_obtained:.0f}",
        report_card.overall_grade,
        f"{report_card.result_status}",
    ])
    t2 = Table(m_rows, colWidths=[183, 80, 100, 70, 90])
    style_cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), DEEP_GREEN),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("BACKGROUND", (0, -1), (-1, -1), EMERALD_SOFT),
        ("TEXTCOLOR", (0, -1), (-1, -1), DEEP_GREEN),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("ALIGN", (1, 1), (-1, -1), "CENTER"),
        ("FONTSIZE", (0, 0), (-1, -1), 9.2),
        ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GRAY),
        ("PADDING", (0, 0), (-1, -1), 7.5),
    ]
    for r_idx in range(1, len(m_rows) - 1):
        if r_idx % 2 == 0:
            style_cmds.append(("BACKGROUND", (0, r_idx), (-1, r_idx), IVORY))
        if m_rows[r_idx][4] == "FAIL":
            style_cmds.append(("TEXTCOLOR", (4, r_idx), (4, r_idx), RED_DARK))
        else:
            style_cmds.append(("TEXTCOLOR", (4, r_idx), (4, r_idx), EMERALD))
        style_cmds.append(("FONTNAME", (4, r_idx), (4, r_idx), "Helvetica-Bold"))
    t2.setStyle(TableStyle(style_cmds))
    tw, th = t2.wrapOn(c, w, h)
    table_y = kpi_y - 20 - th
    t2.drawOn(c, 36, table_y)

    # Remarks box
    rem_y = max(188, table_y - 62)
    c.setFillColor(IVORY)
    c.setStrokeColor(BORDER_LIGHT)
    c.roundRect(36, rem_y, w - 154, 48, 8, fill=1, stroke=1)
    c.setFont("Helvetica-Bold", 8.8)
    c.setFillColor(DEEP_GREEN)
    c.drawString(48, rem_y + 32, "CLASS TEACHER'S REMARKS")
    c.setFont("Helvetica", 9.2)
    c.setFillColor(TEXT_BODY)
    rem_text = (report_card.teacher_remarks or "Consistent effort, strong academic engagement, and commendable discipline.")[:95]
    c.drawString(48, rem_y + 15, rem_text)

    # Verification QR on right of remarks
    qr_payload = f"VIDYASETU|RESULT|{student.admission_no}|{exam_name}|{report_card.percentage:.1f}%"
    _draw_qr_box(c, qr_payload, w - 104, rem_y - 4, size=54, caption="Verify Result")

    # 3-Column Signatures
    sig_y = 92
    for sx, label in [(100, "Class Teacher"), (w / 2, "Parent / Guardian"), (w - 100, "Principal")]:
        c.setStrokeColor(BORDER_GRAY)
        c.line(sx - 58, sig_y + 12, sx + 58, sig_y + 12)
        c.setFont("Helvetica-Bold", 9)
        c.setFillColor(DEEP_GREEN)
        c.drawCentredString(sx, sig_y, label)

    _draw_footer(c, school, f"Roll {student.roll_number} • {exam_name}")
    c.showPage()
    c.save()
    buf.seek(0)
    return buf


def generate_student_id_card_pdf(school, student):
    """Generate a 2-page print-ready CR80 PVC Student Identity Card (Front + Back)."""
    buf = io.BytesIO()
    card_w, card_h = 86 * mm, 54 * mm
    c = canvas.Canvas(buf, pagesize=(card_w, card_h))
    parent = student.primary_parent

    # ================= PAGE 1: FRONT SIDE =================
    # Ivory background
    c.setFillColor(IVORY)
    c.rect(0, 0, card_w, card_h, fill=1, stroke=0)

    # Top Forest Emerald header band + Amber stripe
    c.setFillColor(DEEP_GREEN)
    c.rect(0, card_h - 14.5 * mm, card_w, 14.5 * mm, fill=1, stroke=0)
    c.setFillColor(AMBER)
    c.rect(0, card_h - 15.5 * mm, card_w, 1.0 * mm, fill=1, stroke=0)

    _draw_vidyasetu_book_logo(c, 4 * mm, card_h - 11.5 * mm, scale=0.42)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 8.2)
    c.drawString(16.5 * mm, card_h - 7.5 * mm, (school.name if school else "VIDYASETU").upper()[:28])
    c.setFont("Helvetica", 5.6)
    c.setFillColor(colors.HexColor("#A7F3D0"))
    c.drawString(16.5 * mm, card_h - 11.2 * mm, f"STUDENT IDENTITY CARD  •  {school.academic_year_label}")

    # Left Student Photo Box (or styled initials badge if no photo file)
    px, py, pw, ph = 4.5 * mm, 12.5 * mm, 21 * mm, 24.5 * mm
    c.setFillColor(colors.white)
    c.setStrokeColor(EMERALD)
    c.setLineWidth(1)
    c.roundRect(px, py, pw, ph, 2.2 * mm, fill=1, stroke=1)

    photo_drawn = False
    photo_path = getattr(student, "photo_path", None)
    if photo_path and os.path.exists(photo_path):
        try:
            c.drawImage(ImageReader(photo_path), px + 0.8 * mm, py + 0.8 * mm, width=pw - 1.6 * mm, height=ph - 1.6 * mm, preserveAspectRatio=True, anchor="c")
            photo_drawn = True
        except Exception:
            photo_drawn = False
    if not photo_drawn:
        c.setFillColor(EMERALD_SOFT)
        c.roundRect(px + 1 * mm, py + 1 * mm, pw - 2 * mm, ph - 2 * mm, 1.8 * mm, fill=1, stroke=0)
        initials = "".join([w[0].upper() for w in (student.full_name or "ST").split()[:2]])
        c.setFillColor(DEEP_GREEN)
        c.setFont("Helvetica-Bold", 14)
        c.drawCentredString(px + pw / 2, py + ph / 2 - 2 * mm, initials)
        c.setFont("Helvetica", 4.8)
        c.setFillColor(TEXT_MUTED)
        c.drawCentredString(px + pw / 2, py + 3.2 * mm, "STUDENT PHOTO")

    # Student Details (Center)
    tx = 28 * mm
    c.setFillColor(DEEP_GREEN)
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(tx, card_h - 21.5 * mm, (student.full_name or "-")[:22])

    # Class & Section Pill
    c.setFillColor(EMERALD_SOFT)
    c.setStrokeColor(EMERALD_BORDER)
    c.setLineWidth(0.6)
    c.roundRect(tx, card_h - 26.8 * mm, 33 * mm, 4.4 * mm, 2 * mm, fill=1, stroke=1)
    c.setFillColor(DEEP_GREEN)
    c.setFont("Helvetica-Bold", 6.2)
    c.drawString(tx + 2 * mm, card_h - 25.4 * mm, f"Class {student.class_section}  •  Roll {student.roll_number}")

    c.setFillColor(TEXT_BODY)
    c.setFont("Helvetica", 6.4)
    c.drawString(tx, card_h - 31.4 * mm, f"Adm No : {student.admission_no}")
    dob_val = getattr(student, "dob", None)
    dob_str = dob_val.strftime("%d %b %Y") if hasattr(dob_val, "strftime") else (str(dob_val) if dob_val else "N/A")
    c.drawString(tx, card_h - 35.4 * mm, f"D.O.B   : {dob_str}")

    # Blood group highlight
    bg_val = student.blood_group or "N/A"
    c.setFillColor(RED_SOFT)
    c.roundRect(tx, card_h - 41.2 * mm, 21 * mm, 4.3 * mm, 1.8 * mm, fill=1, stroke=0)
    c.setFillColor(RED_DARK)
    c.setFont("Helvetica-Bold", 6.0)
    c.drawString(tx + 1.8 * mm, card_h - 39.8 * mm, f"Blood: {bg_val}")

    # QR Code (Bottom Right)
    qr_payload = f"VIDYASETU|{student.admission_no}|{student.roll_number}|{student.full_name}"
    c.setFillColor(colors.white)
    c.setStrokeColor(BORDER_GRAY)
    c.setLineWidth(0.5)
    c.roundRect(card_w - 20.5 * mm, 7 * mm, 17 * mm, 17 * mm, 1.5 * mm, fill=1, stroke=1)
    c.drawImage(_make_qr_reader(qr_payload), card_w - 19.8 * mm, 7.7 * mm, width=15.6 * mm, height=15.6 * mm)

    # Bottom dual stripe
    c.setFillColor(DEEP_GREEN)
    c.rect(0, 0, card_w, 4.2 * mm, fill=1, stroke=0)
    c.setFillColor(AMBER)
    c.rect(0, 4.2 * mm, card_w, 0.8 * mm, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 5.4)
    c.drawString(4.5 * mm, 1.4 * mm, "VALID FOR ACADEMIC SESSION " + (school.academic_year_label or "2026-27"))
    c.drawRightString(card_w - 4.5 * mm, 1.4 * mm, "VIDYASETU ID")

    c.showPage()

    # ================= PAGE 2: BACK SIDE =================
    c.setFillColor(colors.white)
    c.rect(0, 0, card_w, card_h, fill=1, stroke=0)
    c.setFillColor(DEEP_GREEN)
    c.rect(0, card_h - 9 * mm, card_w, 9 * mm, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 7.2)
    c.drawCentredString(card_w / 2, card_h - 5.8 * mm, "EMERGENCY & GUARDIAN INFORMATION")

    by = card_h - 14.5 * mm
    c.setFont("Helvetica-Bold", 6.5)
    c.setFillColor(DEEP_GREEN)
    c.drawString(5 * mm, by, "Father / Guardian:")
    c.setFont("Helvetica", 6.5)
    c.setFillColor(TEXT_DARK)
    c.drawString(28 * mm, by, (parent.father_name if parent else "N/A")[:32])

    c.setFont("Helvetica-Bold", 6.5)
    c.setFillColor(DEEP_GREEN)
    c.drawString(5 * mm, by - 4.8 * mm, "Emergency Contact:")
    c.setFont("Helvetica-Bold", 6.8)
    c.setFillColor(RED_DARK)
    c.drawString(28 * mm, by - 4.8 * mm, (parent.primary_mobile if parent else "N/A"))

    addr = getattr(student, "address", "") or getattr(school, "address", "") or "Campus Address on Record"
    c.setFont("Helvetica-Bold", 6.5)
    c.setFillColor(DEEP_GREEN)
    c.drawString(5 * mm, by - 9.6 * mm, "Address:")
    c.setFont("Helvetica", 6.0)
    c.setFillColor(TEXT_BODY)
    wrapped_addr = textwrap.wrap(str(addr), width=42)[:2]
    for idx, line in enumerate(wrapped_addr):
        c.drawString(20 * mm, by - (9.6 + idx * 3.4) * mm, line)

    # Return notice box
    c.setFillColor(IVORY)
    c.setStrokeColor(BORDER_LIGHT)
    c.roundRect(5 * mm, 13.5 * mm, card_w - 10 * mm, 11 * mm, 2 * mm, fill=1, stroke=1)
    c.setFont("Helvetica-Bold", 5.8)
    c.setFillColor(DEEP_GREEN)
    c.drawCentredString(card_w / 2, 21.0 * mm, "IF FOUND, PLEASE RETURN TO THE SCHOOL OFFICE")
    c.setFont("Helvetica", 5.5)
    c.setFillColor(TEXT_MUTED)
    c.drawCentredString(card_w / 2, 17.5 * mm, (school.name if school else "VidyaSetu")[:45])
    c.drawCentredString(card_w / 2, 14.8 * mm, f"Helpline: {getattr(school, 'phone', '') or 'School Office'}")

    # Signature line
    c.setStrokeColor(BORDER_GRAY)
    c.line(card_w - 30 * mm, 8.2 * mm, card_w - 5 * mm, 8.2 * mm)
    c.setFont("Helvetica-Bold", 5.5)
    c.setFillColor(DEEP_GREEN)
    c.drawCentredString(card_w - 17.5 * mm, 5.5 * mm, "Principal Signature")

    c.setFillColor(DEEP_GREEN)
    c.rect(0, 0, card_w, 3 * mm, fill=1, stroke=0)

    c.showPage()
    c.save()
    buf.seek(0)
    return buf


def generate_certificate_pdf(school, cert):
    """Ceremonial double-framed Bonafide / TC / Character Certificate with QR & Official Seal."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4

    # Warm Ivory parchment canvas
    c.setFillColor(IVORY)
    c.rect(0, 0, w, h, fill=1, stroke=0)

    # Double ceremonial border (Outer Forest Emerald + Inner Sunrise Amber Gold)
    c.setFillColor(colors.white)
    c.setStrokeColor(DEEP_GREEN)
    c.setLineWidth(3.2)
    c.roundRect(24, 24, w - 48, h - 48, 10, fill=1, stroke=1)

    c.setStrokeColor(AMBER)
    c.setLineWidth(1.2)
    c.roundRect(32, 32, w - 64, h - 64, 7, fill=0, stroke=1)

    # Top Institutional Banner inside frame
    c.setFillColor(DEEP_GREEN)
    c.roundRect(42, h - 126, w - 84, 84, 8, fill=1, stroke=0)
    _draw_vidyasetu_book_logo(c, 58, h - 98, scale=1.18)

    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 17)
    c.drawCentredString(w / 2 + 16, h - 72, (school.name if school else "VIDYASETU ACADEMY").upper()[:40])
    c.setFont("Helvetica", 9)
    c.setFillColor(colors.HexColor("#D1FAE5"))
    c.drawCentredString(w / 2 + 16, h - 89, f"{getattr(school, 'address', '') or 'Institutional Campus'}  |  Phone: {getattr(school, 'phone', '') or ''}"[:78])
    c.setFont("Helvetica-Bold", 8.2)
    c.setFillColor(colors.HexColor("#FDE68A"))
    c.drawCentredString(w / 2 + 16, h - 106, f"Academic Session {school.academic_year_label}  •  Powered by VidyaSetu")

    # Metadata bar (Serial No & Date of Issue)
    meta_y = h - 154
    c.setFillColor(IVORY)
    c.setStrokeColor(BORDER_LIGHT)
    c.roundRect(48, meta_y, w - 96, 22, 5, fill=1, stroke=1)
    c.setFont("Helvetica-Bold", 8.8)
    c.setFillColor(DEEP_GREEN)
    c.drawString(58, meta_y + 7, f"Certificate Serial No: {cert.serial_no}")
    c.drawRightString(w - 58, meta_y + 7, f"Date of Issue: {cert.created_at.strftime('%d %B %Y')}")

    # Ceremonial Certificate Heading
    c.setFillColor(DEEP_GREEN)
    c.setFont("Helvetica-Bold", 21)
    c.drawCentredString(w / 2, h - 196, f"{cert.cert_type.upper()} CERTIFICATE")
    # Decorative gold underline
    c.setStrokeColor(AMBER)
    c.setLineWidth(2)
    c.line(w / 2 - 110, h - 204, w / 2 + 110, h - 204)

    c.setFont("Helvetica-Bold", 10)
    c.setFillColor(EMERALD)
    c.drawCentredString(w / 2, h - 224, "TO WHOMSOEVER IT MAY CONCERN")

    # Body Prose (wrapped cleanly to never overflow)
    student = cert.student
    parent = student.primary_parent if student else None
    father = parent.father_name if parent else "Parent / Guardian"
    dob_val = getattr(student, "dob", None)
    dob_str = dob_val.strftime("%d %B %Y") if hasattr(dob_val, "strftime") else (str(dob_val) if dob_val else "As per school records")

    para1 = (
        f"This is to certify that {student.full_name}, son/daughter of {father}, "
        f"bearing Admission No. {student.admission_no} and Roll No. {student.roll_number}, "
        f"is/was a bonafide student of Class {student.class_section} at {school.name} "
        f"during the academic session {school.academic_year_label}."
    )
    para2 = (
        f"According to the official institutional admission register, the student's date of birth is "
        f"{dob_str}. {cert.remarks or 'During the period of study, the student has maintained good conduct, regular attendance, and satisfactory academic discipline.'}"
    )

    y = h - 262
    c.setFont("Helvetica", 11.5)
    c.setFillColor(TEXT_DARK)
    for para in (para1, para2):
        for line in textwrap.wrap(para, width=76):
            c.drawString(58, y, line)
            y -= 21
        y -= 10

    # Structured Student Verification Summary Table
    y -= 6
    summary_rows = [
        ["Student Full Name", student.full_name, "Admission No", student.admission_no],
        ["Father / Guardian", father, "Roll Number", student.roll_number],
        ["Class & Section", student.class_section, "Certificate Type", cert.cert_type],
        ["Academic Session", school.academic_year_label, "Verification Status", "AUTHENTICATED"],
    ]
    st_tbl = Table(summary_rows, colWidths=[106, 148, 102, 123])
    st_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), IVORY),
        ("BACKGROUND", (2, 0), (2, -1), IVORY),
        ("TEXTCOLOR", (0, 0), (0, -1), DEEP_GREEN),
        ("TEXTCOLOR", (2, 0), (2, -1), DEEP_GREEN),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
        ("TEXTCOLOR", (3, 3), (3, 3), EMERALD),
        ("FONTNAME", (3, 3), (3, 3), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GRAY),
        ("PADDING", (0, 0), (-1, -1), 7.5),
    ]))
    _, sth = st_tbl.wrapOn(c, w, h)
    st_tbl.drawOn(c, 58, y - sth)

    # Bottom Verification Row: QR (left) + Official Seal (center) + Principal Signature (right)
    qr_payload = f"VIDYASETU|CERT|{cert.serial_no}|{cert.cert_type}|{student.admission_no}|{student.full_name}"
    _draw_qr_box(c, qr_payload, 62, 104, size=64, caption="Scan to Verify")
    _draw_official_seal(c, w / 2, 136, radius=34, top_text="INSTITUTIONAL SEAL", mid_text="BONAFIDE", bottom_text=cert.serial_no[:14])

    c.setStrokeColor(DEEP_GREEN)
    c.setLineWidth(1)
    c.line(w - 208, 126, w - 58, 126)
    c.setFont("Helvetica-Bold", 10.5)
    c.setFillColor(DEEP_GREEN)
    c.drawCentredString(w - 133, 111, "Principal")
    c.setFont("Helvetica", 8.5)
    c.setFillColor(TEXT_MUTED)
    c.drawCentredString(w - 133, 98, (school.name if school else "VidyaSetu")[:32])

    c.setFont("Helvetica", 7.8)
    c.setFillColor(TEXT_MUTED)
    c.drawCentredString(w / 2, 50, f"Digitally issued via VidyaSetu ERP  •  Serial {cert.serial_no}  •  Verify authenticity via QR code")

    c.showPage()
    c.save()
    buf.seek(0)
    return buf


def generate_admit_card_pdf(school, exam, student):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    _draw_header(c, school, f"Examination Admit Card — {exam.name}", f"Session: {school.academic_year_label}")

    parent = student.primary_parent if student else None
    _draw_status_stamp(c, w - 92, h - 168, "ELIGIBLE", "#059669", "#ECFDF5")

    rows = [
        ["Student Name", student.full_name, "Roll Number", student.roll_number],
        ["Class & Section", student.class_section, "Admission No", student.admission_no],
        ["Parent / Guardian", parent.father_name if parent else "-", "Exam Period", f"{exam.start_date or 'TBA'} to {exam.end_date or 'TBA'}"],
        ["Examination", exam.name, "Hall Status", "CONFIRMED / ELIGIBLE"],
    ]
    tbl = Table(rows, colWidths=[108, 156, 108, 151])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), IVORY),
        ("BACKGROUND", (2, 0), (2, -1), IVORY),
        ("TEXTCOLOR", (0, 0), (0, -1), DEEP_GREEN),
        ("TEXTCOLOR", (2, 0), (2, -1), DEEP_GREEN),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
        ("TEXTCOLOR", (3, 3), (3, 3), EMERALD),
        ("FONTNAME", (3, 3), (3, 3), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9.2),
        ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GRAY),
        ("PADDING", (0, 0), (-1, -1), 8),
    ]))
    tbl.wrapOn(c, w, h)
    tbl.drawOn(c, 36, h - 295)

    # Instructions Card
    inst_y = h - 445
    c.setFillColor(IVORY)
    c.setStrokeColor(BORDER_LIGHT)
    c.roundRect(36, inst_y, w - 158, 122, 8, fill=1, stroke=1)
    c.setFont("Helvetica-Bold", 9.5)
    c.setFillColor(DEEP_GREEN)
    c.drawString(48, inst_y + 102, "EXAMINATION HALL INSTRUCTIONS")
    instructions = [
        "1. Carry this Admit Card and your VidyaSetu Student ID Card to every exam.",
        "2. Report to the examination hall at least 15 minutes before the scheduled start.",
        "3. Electronic gadgets, smartwatches, and unauthorized notes are strictly prohibited.",
        "4. Write your Roll Number clearly on all answer booklets and supplementary sheets.",
    ]
    c.setFont("Helvetica", 8.6)
    c.setFillColor(TEXT_BODY)
    iy = inst_y + 82
    for item in instructions:
        c.drawString(48, iy, item)
        iy -= 18

    # QR Badge on right
    qr_payload = f"VIDYASETU|ADMIT|{exam.name}|{student.admission_no}|{student.roll_number}"
    _draw_qr_box(c, qr_payload, w - 106, inst_y + 28, size=64, caption="Hall Ticket QR")

    # Signatures
    sig_y = 110
    for sx, label in [(115, "Student Signature"), (w / 2, "Exam Invigilator"), (w - 115, "Controller / Principal")]:
        c.setStrokeColor(BORDER_GRAY)
        c.line(sx - 64, sig_y + 12, sx + 64, sig_y + 12)
        c.setFont("Helvetica-Bold", 9)
        c.setFillColor(DEEP_GREEN)
        c.drawCentredString(sx, sig_y, label)

    _draw_footer(c, school, f"Admit Card • Roll {student.roll_number}")
    c.showPage()
    c.save()
    buf.seek(0)
    return buf


def generate_payslip_pdf(school, payroll):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    _draw_header(c, school, f"Staff Salary Payslip — {payroll.month_label}", f"Employee Code: {payroll.staff.employee_code}")

    other_ded = payroll.esi_deduction + payroll.tds_deduction + payroll.other_deductions
    total_earnings = payroll.basic_salary + payroll.allowances
    total_deductions = payroll.pf_deduction + other_ded

    rows = [
        ["Employee Name", payroll.staff.full_name, "Designation", payroll.staff.designation],
        ["Department", payroll.staff.department, "Pay Period", payroll.month_label],
        ["Employee Code", payroll.staff.employee_code, "Payroll Status", payroll.status],
    ]
    t1 = Table(rows, colWidths=[108, 156, 108, 151])
    t1.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), IVORY),
        ("BACKGROUND", (2, 0), (2, -1), IVORY),
        ("TEXTCOLOR", (0, 0), (0, -1), DEEP_GREEN),
        ("TEXTCOLOR", (2, 0), (2, -1), DEEP_GREEN),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9.2),
        ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GRAY),
        ("PADDING", (0, 0), (-1, -1), 8),
    ]))
    t1.wrapOn(c, w, h)
    t1.drawOn(c, 36, h - 252)

    # Earnings vs Deductions table
    sal_rows = [
        ["EARNINGS", "AMOUNT (INR)", "DEDUCTIONS", "AMOUNT (INR)"],
        ["Basic Salary", f"{payroll.basic_salary:,.2f}", "Provident Fund (PF)", f"{payroll.pf_deduction:,.2f}"],
        ["Allowances & HRA", f"{payroll.allowances:,.2f}", "ESI / TDS / Other", f"{other_ded:,.2f}"],
        ["Gross Earnings", f"{total_earnings:,.2f}", "Total Deductions", f"{total_deductions:,.2f}"],
    ]
    t2 = Table(sal_rows, colWidths=[145, 116, 145, 117])
    t2.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), DEEP_GREEN),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("BACKGROUND", (0, -1), (-1, -1), IVORY),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("ALIGN", (1, 1), (1, -1), "RIGHT"),
        ("ALIGN", (3, 1), (3, -1), "RIGHT"),
        ("FONTSIZE", (0, 0), (-1, -1), 9.2),
        ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GRAY),
        ("PADDING", (0, 0), (-1, -1), 8),
    ]))
    t2.wrapOn(c, w, h)
    t2.drawOn(c, 36, h - 388)

    # Net Salary Highlight Banner
    box_y = h - 468
    c.setFillColor(EMERALD_SOFT)
    c.setStrokeColor(EMERALD)
    c.setLineWidth(1.2)
    c.roundRect(36, box_y, w - 72, 58, 10, fill=1, stroke=1)
    c.setFillColor(TEXT_MUTED)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(52, box_y + 39, "NET SALARY PAYABLE")
    c.setFillColor(DEEP_GREEN)
    c.setFont("Helvetica-Bold", 19)
    c.drawString(52, box_y + 14, f"INR {payroll.net_salary:,.2f}")

    c.setFont("Helvetica-Oblique", 8.2)
    c.setFillColor(TEXT_MUTED)
    c.drawString(36, 95, "Confidential: This is a system-generated salary slip issued by the HR & Accounts Department.")
    _draw_footer(c, school, f"Payslip {payroll.month_label}")
    c.showPage()
    c.save()
    buf.seek(0)
    return buf


def generate_generic_table_pdf(school, title, headers, rows):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    from datetime import timedelta as _td
    _draw_header(c, school, title, f"Records: {len(rows)}  •  Exported on {(datetime.utcnow() + _td(hours=5, minutes=30)).strftime('%d %b %Y, %I:%M %p IST')}")
    data = [headers] + [[str(col)[:36] for col in row] for row in rows[:35]]
    col_w = (w - 72) / max(len(headers), 1)
    tbl = Table(data, colWidths=[col_w] * len(headers))
    style_cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), DEEP_GREEN),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.4, BORDER_GRAY),
        ("PADDING", (0, 0), (-1, -1), 5.5),
    ]
    for r_idx in range(1, len(data)):
        if r_idx % 2 == 0:
            style_cmds.append(("BACKGROUND", (0, r_idx), (-1, r_idx), IVORY))
    tbl.setStyle(TableStyle(style_cmds))
    _, th = tbl.wrapOn(c, w, h)
    tbl.drawOn(c, 36, max(64, h - 160 - th))
    _draw_footer(c, school, title[:32])
    c.showPage()
    c.save()
    buf.seek(0)
    return buf


def generate_activity_receipt_pdf(school, activity_fee):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    cat_title = f"{(activity_fee.category or 'Activity').title()} Fee Receipt"
    _draw_header(c, school, cat_title, f"Receipt No: {activity_fee.receipt_no or '-'}")
    _draw_status_stamp(c, w - 92, h - 168, (activity_fee.status or "PAID").upper(), "#059669", "#ECFDF5")

    student = activity_fee.student
    rows = [
        ["Receipt Number", activity_fee.receipt_no or "-", "Payment Date", activity_fee.paid_at.strftime("%d %b %Y, %I:%M %p") if activity_fee.paid_at else "-"],
        ["Student Name", student.full_name if student else "-", "Class & Roll", f"{student.class_section} (Roll {student.roll_number})" if student else "-"],
        ["Fee Category", activity_fee.category or "-", "Particulars", activity_fee.item_label or "-"],
        ["Payment Mode", activity_fee.payment_mode or "Cash", "Status", activity_fee.status or "Paid"],
    ]
    tbl = Table(rows, colWidths=[108, 156, 108, 151])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), IVORY),
        ("BACKGROUND", (2, 0), (2, -1), IVORY),
        ("TEXTCOLOR", (0, 0), (0, -1), DEEP_GREEN),
        ("TEXTCOLOR", (2, 0), (2, -1), DEEP_GREEN),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9.2),
        ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GRAY),
        ("PADDING", (0, 0), (-1, -1), 8),
    ]))
    tbl.wrapOn(c, w, h)
    tbl.drawOn(c, 36, h - 295)

    box_y = h - 375
    c.setFillColor(EMERALD_SOFT)
    c.setStrokeColor(EMERALD)
    c.setLineWidth(1.2)
    c.roundRect(36, box_y, w - 72, 58, 10, fill=1, stroke=1)
    c.setFillColor(TEXT_MUTED)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(52, box_y + 39, "AMOUNT PAID")
    c.setFillColor(DEEP_GREEN)
    c.setFont("Helvetica-Bold", 19)
    c.drawString(52, box_y + 14, f"INR {activity_fee.amount:,.2f}")

    qr_payload = f"VIDYASETU|ACTIVITY|{activity_fee.receipt_no or ''}|{activity_fee.amount:.2f}"
    _draw_qr_box(c, qr_payload, 44, 118, size=62, caption="Verify Receipt")
    _draw_official_seal(c, w / 2, 148, radius=30, top_text="ACTIVITY DESK", mid_text="PAID", bottom_text="OFFICIAL")

    _draw_footer(c, school, f"Activity Receipt {activity_fee.receipt_no or ''}")
    c.showPage()
    c.save()
    buf.seek(0)
    return buf
