from datetime import date, datetime
from flask import Blueprint, flash, g, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from app.core.runtime.extensions import csrf, db
from app.models import (
    Discount,
    Expense,
    FeeStructure,
    Invoice,
    Payment,
    Payroll,
    Receipt,
    SchoolClass,
    Staff,
    Student,
)
from app.services.system.audit_service import log_audit
from app.services.documents.export_service import generate_excel_bytes
from app.models import UPIPaymentOrder
from app.services.billing.payments import record_payment_and_receipt
from app.services.billing.upi_gateway import settle_upi_order, verify_upi_webhook_signature
from app.services.documents.pdf_service import generate_fee_receipt_pdf, generate_generic_table_pdf, generate_payslip_pdf
from app.services.system.scheduler_jobs import send_fee_due_reminders
from app.core.security.decorators import current_school_id, roles_required

finance_bp = Blueprint("finance", __name__, url_prefix="/admin/finance")


@finance_bp.route("/")
@roles_required("school_admin", "accountant")
def index():
    sid = current_school_id()
    fee_structures = FeeStructure.query.filter_by(school_id=sid).all()
    invoices = Invoice.query.filter_by(school_id=sid).order_by(Invoice.due_date.asc()).all()
    receipts = Receipt.query.filter_by(school_id=sid).order_by(Receipt.created_at.desc()).limit(30).all()
    expenses = Expense.query.filter_by(school_id=sid).order_by(Expense.expense_date.desc()).limit(25).all()
    discounts = Discount.query.filter_by(school_id=sid).order_by(Discount.created_at.desc()).all()
    payrolls = Payroll.query.filter_by(school_id=sid).order_by(Payroll.created_at.desc()).limit(20).all()
    classes = SchoolClass.query.filter_by(school_id=sid).order_by(SchoolClass.numeric_order).all()
    students = Student.query.filter_by(school_id=sid, status="Active").order_by(Student.roll_number).all()
    staff_list = Staff.query.filter_by(school_id=sid, status="Active").all()

    total_collected = sum(r.amount for r in Receipt.query.filter_by(school_id=sid).all())
    total_due = sum(i.balance_due for i in invoices if i.status in ("Due", "Partial"))
    total_expenses = sum(e.amount for e in Expense.query.filter_by(school_id=sid).all())

    if request.args.get("export") == "csv":
        import csv as _csv
        import io as _io
        from flask import Response as _Resp
        buf = _io.StringIO()
        w = _csv.writer(buf)
        w.writerow(["Invoice No", "Student", "Roll No", "Fee Label", "Total Amount", "Paid Amount", "Balance Due", "Due Date", "Status"])
        for inv in invoices:
            st = inv.student
            paid_amt = max(0.0, float(inv.total_amount or 0) - float(inv.balance_due or 0))
            w.writerow([
                inv.invoice_no,
                st.full_name if st else "",
                st.roll_number if st else "",
                inv.fee_label,
                f"{inv.total_amount:.2f}",
                f"{paid_amt:.2f}",
                f"{inv.balance_due:.2f}",
                inv.due_date.isoformat() if inv.due_date else "",
                inv.status,
            ])
        return _Resp(
            buf.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": 'attachment; filename="vidyasetu-invoices.csv"'},
        )

    return render_template(
        "admin/finance.html",
        fee_structures=fee_structures,
        invoices=invoices,
        receipts=receipts,
        expenses=expenses,
        discounts=discounts,
        payrolls=payrolls,
        classes=classes,
        students=students,
        staff_list=staff_list,
        total_collected=total_collected,
        total_due=total_due,
        total_expenses=total_expenses,
    )


@finance_bp.route("/structure/add", methods=["POST"])
@roles_required("school_admin", "accountant")
def add_structure():
    sid = current_school_id()
    fs = FeeStructure(
        school_id=sid,
        class_id=request.form.get("class_id", type=int),
        name=request.form.get("name", "Tuition Fee").strip(),
        category=request.form.get("category", "Tuition"),
        amount=request.form.get("amount", 0.0, type=float),
        frequency=request.form.get("frequency", "Monthly"),
        late_fee_per_day=request.form.get("late_fee_per_day", 10.0, type=float),
    )
    db.session.add(fs)
    db.session.commit()
    log_audit("CREATE", "FeeStructure", fs.id, f"{fs.name} INR {fs.amount}")
    flash("Fee structure saved.", "success")
    return redirect(url_for("finance.index"))


@finance_bp.route("/invoice/add", methods=["POST"])
@roles_required("school_admin", "accountant")
def create_invoice():
    sid = current_school_id()
    student_id = request.form.get("student_id", type=int)
    fee_label = request.form.get("fee_label", "Monthly Tuition Fee").strip()
    amount = request.form.get("total_amount", 0.0, type=float)
    due_str = request.form.get("due_date", date.today().isoformat())
    due_dt = datetime.strptime(due_str, "%Y-%m-%d").date()
    inv_no = f"INV-{datetime.utcnow().year}-{Invoice.query.filter_by(school_id=sid).count() + 1001}"
    inv = Invoice(
        school_id=sid,
        invoice_no=inv_no,
        student_id=student_id,
        fee_label=fee_label,
        total_amount=amount,
        due_date=due_dt,
        status="Due",
    )
    db.session.add(inv)
    db.session.commit()
    log_audit("CREATE", "Invoice", inv.id, f"{inv_no} INR {amount}")
    flash(f"Invoice {inv_no} created.", "success")
    return redirect(url_for("finance.index"))


@finance_bp.route("/invoice/<int:inv_id>/collect", methods=["POST"])
@roles_required("school_admin", "accountant")
def collect_offline(inv_id):
    sid = current_school_id()
    inv = Invoice.query.filter_by(id=inv_id, school_id=sid).first_or_404()
    amount = request.form.get("amount", inv.balance_due, type=float)
    mode = request.form.get("mode", "Cash")
    cheque_no = request.form.get("cheque_no", "").strip()
    if amount <= 0:
        flash("Payment amount must be greater than zero.", "danger")
        return redirect(url_for("finance.index"))
    _, receipt, _ = record_payment_and_receipt(
        inv,
        amount=amount,
        mode=mode,
        gateway="Offline",
        collected_by=current_user.id,
        cheque_no=cheque_no,
    )
    log_audit("COLLECT_FEE", "Receipt", receipt.id, f"{receipt.receipt_no} INR {amount} via {mode}")
    flash(f"Payment recorded! Receipt {receipt.receipt_no} generated and logged for WhatsApp.", "success")
    return redirect(url_for("finance.index"))


@finance_bp.route("/webhook/upi-gateway", methods=["POST"])
@csrf.exempt
def upi_gateway_webhook():
    """
    Signed webhook endpoint compatible with mynkdev-21/upi-gateway.
    Verifies timestamped HMAC-SHA256 signature (`t=...,v1=...`), enforces
    event_id/event_sequence idempotency, and automatically settles invoices.
    """
    raw = request.get_data()
    sig = (
        request.headers.get("X-UPIVerify-Signature")
        or request.headers.get("X-Webhook-Signature")
        or request.headers.get("X-UPI-Signature")
        or request.headers.get("X-Signature")
        or ""
    )
    ts_header = request.headers.get("X-UPIVerify-Timestamp") or ""
    if not verify_upi_webhook_signature(raw, sig, timestamp_header=ts_header):
        return jsonify({"error": "Invalid webhook signature"}), 401

    payload = request.get_json(silent=True) or {}
    event_type = str(
        request.headers.get("X-UPIVerify-Event")
        or payload.get("event")
        or payload.get("type")
        or ""
    ).strip().lower()
    event_id = str(payload.get("event_id") or payload.get("id") or "").strip()
    event_seq = payload.get("event_sequence")
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload

    order_ref = str(
        data.get("reference_id")
        or data.get("client_txn_id")
        or data.get("order_ref")
        or data.get("merchant_order_id")
        or ""
    ).strip()
    gw_order_id = str(data.get("order_id") or data.get("id") or "").strip()

    order = None
    if order_ref:
        order = UPIPaymentOrder.query.filter_by(order_ref=order_ref).first()
    if not order and gw_order_id:
        order = UPIPaymentOrder.query.filter_by(gateway_order_id=gw_order_id).first()
    if not order:
        return jsonify({"error": "UPI order not found"}), 404

    if event_type in ("payment.paid", "payment.late", "order.paid", "payment.captured", "paid", "success"):
        utr = str(data.get("utr") or data.get("upi_txn_id") or data.get("txn_id") or "").strip()
        order, receipt, created = settle_upi_order(
            order,
            utr=utr,
            gateway_payment_id=utr or gw_order_id or order.order_ref,
            event_id=event_id,
            event_sequence=event_seq,
        )
        return jsonify({
            "status": "ok",
            "order_ref": order.order_ref,
            "order_status": order.status,
            "receipt_no": order.receipt_no,
            "created": created,
        })

    if event_type in ("order.expired", "expired") and order.status == "Pending":
        order.status = "Expired"
        if event_id:
            order.last_event_id = event_id
        if event_seq is not None:
            order.last_event_sequence = int(event_seq)
        db.session.commit()
    elif event_type in ("order.under_review", "under_review") and order.status == "Pending":
        order.status = "UnderReview"
        utr = str(data.get("utr") or "").strip()
        if utr:
            order.utr_number = utr
        db.session.commit()
    elif event_type in ("payment.rejected", "order.failed", "failed") and order.status in ("Pending", "UnderReview"):
        order.status = "Failed"
        db.session.commit()

    return jsonify({"status": "ok", "order_ref": order.order_ref, "order_status": order.status})


@finance_bp.route("/upi-orders/<int:order_id>/approve", methods=["POST"])
@roles_required("school_admin", "accountant")
def approve_upi_order(order_id):
    sid = current_school_id()
    order = UPIPaymentOrder.query.filter_by(id=order_id, school_id=sid).first_or_404()
    utr = request.form.get("utr_number", "").strip() or order.utr_number
    order, receipt, _ = settle_upi_order(order, utr=utr)
    log_audit("APPROVE_UPI_ORDER", "UPIPaymentOrder", order.id, f"{order.order_ref} UTR={utr} Receipt={order.receipt_no}")
    flash(f"UPI payment {order.order_ref} verified! Receipt {order.receipt_no} issued.", "success")
    return redirect(url_for("finance.index"))


@finance_bp.route("/trigger-reminders", methods=["POST"])
@roles_required("school_admin", "accountant")
def trigger_reminders():
    sid = current_school_id()
    sent = send_fee_due_reminders(sid)
    log_audit("FEE_REMINDERS", "Invoice", sid, f"Triggered {sent} fee due reminders")
    flash(f"Fee reminder automation finished: {sent} in-app, email & WhatsApp reminders processed.", "success")
    return redirect(url_for("finance.index"))


@finance_bp.route("/expense/add", methods=["POST"])
@roles_required("school_admin", "accountant")
def add_expense():
    sid = current_school_id()
    exp = Expense(
        school_id=sid,
        title=request.form.get("title", "").strip(),
        category=request.form.get("category", "General"),
        vendor_name=request.form.get("vendor_name", "").strip(),
        amount=request.form.get("amount", 0.0, type=float),
        expense_date=datetime.strptime(request.form.get("expense_date", date.today().isoformat()), "%Y-%m-%d").date(),
        payment_mode=request.form.get("payment_mode", "Bank Transfer"),
        recorded_by=current_user.id,
    )
    db.session.add(exp)
    db.session.commit()
    log_audit("CREATE", "Expense", exp.id, f"{exp.title} INR {exp.amount}")
    flash("Expense recorded.", "success")
    return redirect(url_for("finance.index"))


@finance_bp.route("/payroll/generate", methods=["POST"])
@roles_required("school_admin", "accountant")
def generate_payroll():
    sid = current_school_id()
    month_label = request.form.get("month_label", date.today().strftime("%B %Y")).strip()
    staff_members = Staff.query.filter_by(school_id=sid, status="Active").all()
    created = 0
    for mem in staff_members:
        exists = Payroll.query.filter_by(school_id=sid, staff_id=mem.id, month_label=month_label).first()
        if exists:
            continue
        basic = mem.basic_salary or 30000.0
        allowances = round(basic * 0.2, 2)
        pf = round(basic * 0.12, 2)
        tds = round(basic * 0.05, 2)
        net = round(basic + allowances - pf - tds, 2)
        db.session.add(
            Payroll(
                school_id=sid,
                staff_id=mem.id,
                month_label=month_label,
                basic_salary=basic,
                allowances=allowances,
                pf_deduction=pf,
                tds_deduction=tds,
                net_salary=net,
                status="Generated",
            )
        )
        created += 1
    db.session.commit()
    log_audit("PAYROLL", "Payroll", month_label, f"Generated {created} payslips")
    flash(f"Generated {created} payroll records for {month_label}.", "success")
    return redirect(url_for("finance.index"))


@finance_bp.route("/payroll/<int:payroll_id>/pdf")
@roles_required("school_admin", "accountant")
def payslip_pdf(payroll_id):
    pr = Payroll.query.filter_by(id=payroll_id, school_id=current_school_id()).first_or_404()
    buf = generate_payslip_pdf(g.school, pr)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=f"Payslip_{pr.staff.employee_code}_{pr.month_label.replace(' ', '_')}.pdf")


@finance_bp.route("/receipt/<int:receipt_id>/pdf")
@roles_required("school_admin", "accountant")
def receipt_pdf(receipt_id):
    rec = Receipt.query.filter_by(id=receipt_id, school_id=current_school_id()).first_or_404()
    buf = generate_fee_receipt_pdf(g.school, rec)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=f"Receipt_{rec.receipt_no}.pdf")


@finance_bp.route("/export/<fmt>")
@roles_required("school_admin", "accountant")
def export_fees(fmt):
    sid = current_school_id()
    invoices = Invoice.query.filter_by(school_id=sid).all()
    headers = ["Invoice No", "Student", "Class", "Fee Label", "Total", "Paid", "Balance Due", "Due Date", "Status"]
    rows = [[i.invoice_no, i.student.full_name, i.student.class_section, i.fee_label, i.total_amount, i.paid_amount, i.balance_due, i.due_date.isoformat(), i.status] for i in invoices]
    if fmt == "xlsx":
        buf = generate_excel_bytes("Fee Ledger", headers, rows)
        return send_file(buf, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", as_attachment=True, download_name="VidyaSetu_Fee_Ledger.xlsx")
    buf = generate_generic_table_pdf(g.school, "Fee Collection & Dues Ledger", headers, rows)
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name="VidyaSetu_Fee_Ledger.pdf")
