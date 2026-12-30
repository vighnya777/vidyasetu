import secrets
from datetime import date, datetime, timedelta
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
    Setting,
    Staff,
    Student,
)
from app.services.system.audit_service import log_audit
from app.services.documents.export_service import generate_excel_bytes
from app.models import UPIPaymentOrder, UPIWebhookLog
from app.services.billing.payments import is_receipt_verified, record_payment_and_receipt
from app.services.billing.upi_gateway import (
    cancel_upi_order,
    check_upi_order_status,
    UPIGatewayOfflineError,
    create_upi_order,
    find_duplicate_utr,
    generate_upi_qr_data_uri,
    get_upi_gateway_health,
    log_upi_webhook_event,
    poll_upi_gateway_now,
    settle_upi_order,
    submit_utr_to_gateway,
    verify_upi_webhook_signature,
)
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

    today_dt = date.today()
    all_payments = (
        Payment.query.filter_by(school_id=sid)
        .order_by(Payment.created_at.desc())
        .limit(200)
        .all()
    )
    valid_payments = [p for p in Payment.query.filter_by(school_id=sid).all() if (p.status or "") == "Success"]
    today_collected = round(
        sum(float(p.amount or 0) for p in valid_payments if p.created_at and p.created_at.date() == today_dt),
        2,
    )
    total_collected = round(sum(float(p.amount or 0) for p in valid_payments), 2)
    total_due = round(sum(float(i.balance_due or 0) for i in invoices if float(i.balance_due or 0) > 0), 2)
    overdue_invoices = [i for i in invoices if float(i.balance_due or 0) > 0 and i.due_date and i.due_date < today_dt]
    total_overdue = round(sum(float(i.balance_due or 0) for i in overdue_invoices), 2)
    overdue_count = len(overdue_invoices)
    total_expenses = round(sum(float(e.amount or 0) for e in Expense.query.filter_by(school_id=sid).all()), 2)

    # 7-day collection trend for dashboard chart
    daily_chart = []
    for offset in range(6, -1, -1):
        d = today_dt - timedelta(days=offset)
        amt = round(
            sum(float(p.amount or 0) for p in valid_payments if p.created_at and p.created_at.date() == d),
            2,
        )
        daily_chart.append({"label": d.strftime("%d %b"), "amount": amt})
    chart_max = max([c["amount"] for c in daily_chart] + [1.0])

    # Campus payment settings
    def _get_set(key, default=""):
        row = Setting.query.filter_by(school_id=sid, key=key).first()
        return row.value if (row and row.value is not None) else default

    from app.core.config.settings import Config as _Cfg
    pay_settings = {
        "upi_vpa": _get_set("upi_merchant_vpa", _Cfg.UPI_MERCHANT_VPA or ""),
        "upi_gateway_enabled": str(_get_set("upi_gateway_enabled", "1")).strip().lower() not in ("0", "false", "off", "no"),
        "receipt_template": _get_set("receipt_template", "modern_emerald"),
        "receipt_footer": _get_set("receipt_footer", "This is a computer-generated verified fee receipt."),
    }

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
        today_collected=today_collected,
        total_collected=total_collected,
        total_due=total_due,
        total_overdue=total_overdue,
        overdue_count=overdue_count,
        total_expenses=total_expenses,
        daily_chart=daily_chart,
        chart_max=chart_max,
        all_payments=all_payments,
        pay_settings=pay_settings,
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


@finance_bp.route("/invoice/<int:inv_id>/edit", methods=["POST"])
@roles_required("school_admin", "accountant")
def edit_invoice(inv_id):
    sid = current_school_id()
    inv = Invoice.query.filter_by(id=inv_id, school_id=sid).first_or_404()
    old_total = float(inv.total_amount or 0)
    old_disc = float(inv.discount_amount or 0)
    old_late = float(inv.late_fee or 0)
    old_due = round(inv.balance_due, 2)

    fee_label = (request.form.get("fee_label") or inv.fee_label or "").strip()
    total_amount = request.form.get("total_amount", type=float)
    discount_amount = request.form.get("discount_amount", default=old_disc, type=float)
    late_fee = request.form.get("late_fee", default=old_late, type=float)
    due_date_str = (request.form.get("due_date") or "").strip()

    if not fee_label:
        flash("Fee label cannot be empty.", "danger")
        return redirect(url_for("finance.index"))
    if total_amount is None or total_amount <= 0:
        flash("Invoice amount must be greater than zero.", "danger")
        return redirect(url_for("finance.index"))
    if discount_amount is None or discount_amount < 0:
        flash("Discount amount cannot be negative.", "danger")
        return redirect(url_for("finance.index"))
    if late_fee is None or late_fee < 0:
        flash("Late fee cannot be negative.", "danger")
        return redirect(url_for("finance.index"))

    net_payable = round(total_amount - discount_amount + late_fee, 2)
    paid = round(float(inv.paid_amount or 0), 2)
    if net_payable < 0:
        flash("Net payable amount cannot be negative (check discount).", "danger")
        return redirect(url_for("finance.index"))
    if net_payable < paid:
        flash(
            f"Net payable (₹{net_payable:,.2f}) cannot be less than the amount already paid (₹{paid:,.2f}).",
            "danger",
        )
        return redirect(url_for("finance.index"))

    if due_date_str:
        try:
            inv.due_date = date.fromisoformat(due_date_str)
        except ValueError:
            flash("Invalid due date format.", "danger")
            return redirect(url_for("finance.index"))

    inv.fee_label = fee_label
    inv.total_amount = round(total_amount, 2)
    inv.discount_amount = round(discount_amount, 2)
    inv.late_fee = round(late_fee, 2)

    if inv.balance_due <= 0:
        inv.status = "Paid"
    elif paid > 0:
        inv.status = "Partial"
    else:
        inv.status = "Pending"

    db.session.commit()
    log_audit(
        "EDIT_INVOICE",
        "Invoice",
        inv.id,
        f"{inv.invoice_no}: total ₹{old_total:.2f} -> ₹{inv.total_amount:.2f}, disc ₹{inv.discount_amount:.2f}, late ₹{inv.late_fee:.2f}, due ₹{old_due:.2f} -> ₹{inv.balance_due:.2f}",
    )
    flash(
        f"Invoice {inv.invoice_no} updated! Net Payable: ₹{net_payable:,.2f} • Balance Due: ₹{inv.balance_due:,.2f}.",
        "success",
    )
    return redirect(url_for("finance.index"))


@finance_bp.route("/invoice/<int:inv_id>/collect", methods=["POST"])
@roles_required("school_admin", "accountant")
def collect_offline(inv_id):
    sid = current_school_id()
    inv = Invoice.query.filter_by(id=inv_id, school_id=sid).first_or_404()
    if inv.balance_due <= 0:
        flash("This invoice is already fully paid.", "info")
        return redirect(url_for("finance.index"))
    amount = request.form.get("amount", inv.balance_due, type=float)
    mode = (request.form.get("mode") or "Cash").strip()
    cheque_no = request.form.get("cheque_no", "").strip()
    if amount is None or amount <= 0:
        flash("Payment amount must be greater than zero.", "danger")
        return redirect(url_for("finance.index"))
    if round(amount, 2) > round(inv.balance_due, 2):
        flash(f"Payment amount (₹{amount:,.2f}) cannot exceed balance due (₹{inv.balance_due:,.2f}).", "danger")
        return redirect(url_for("finance.index"))

    # Never mark UPI payments Paid without real UPI QR / Auto-Verify verification
    if mode.upper() == "UPI":
        try:
            order = create_upi_order(
                g.school,
                inv,
                redirect_url=url_for("finance.upi_orders", _external=True),
                custom_amount=amount,
            )
        except UPIGatewayOfflineError as exc:
            flash(f"UPI Payment Currently Offline: {exc}", "danger")
            return redirect(url_for("finance.index"))
        log_audit(
            "GENERATE_ADMIN_UPI_QR",
            "UPIPaymentOrder",
            order.id,
            f"Admin UPI collect redirected to QR for {inv.invoice_no} ({order.order_ref}) INR {order.amount:.2f}",
        )
        flash("UPI payments require live QR / Auto-Verify confirmation. Ask the student to scan and pay below.", "info")
        return redirect(url_for("finance.admin_upi_qr_view", order_ref=order.order_ref))

    if mode == "Cheque" and not cheque_no:
        flash("Please enter a Cheque Number to record a Cheque payment.", "danger")
        return redirect(url_for("finance.index"))

    # Duplicate payment protection: block accidental double-submit within 15 seconds
    recent_dup = (
        Payment.query.filter(
            Payment.school_id == sid,
            Payment.invoice_id == inv.id,
            Payment.mode == mode,
            Payment.status == "Success",
            Payment.created_at >= datetime.utcnow() - timedelta(seconds=15),
        )
        .order_by(Payment.id.desc())
        .first()
    )
    if recent_dup and abs(float(recent_dup.amount or 0) - round(amount, 2)) < 0.01:
        flash("Duplicate submission blocked — this exact payment was just recorded moments ago.", "warning")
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
    flash(f"Offline {mode} payment recorded! Receipt {receipt.receipt_no} generated.", "success")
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
        log_upi_webhook_event(
            event_type=request.headers.get("X-UPIVerify-Event") or "unknown",
            source_endpoint="/admin/finance/webhook/upi-gateway",
            signature_valid=False,
            http_status=401,
            processed_ok=False,
            payload_text=raw.decode("utf-8", errors="replace"),
            error_message="Invalid webhook signature",
        )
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
    utr = (request.form.get("utr_number", "").strip() or order.utr_number or "").upper()
    if utr and find_duplicate_utr(utr, exclude_order_id=order.id, exclude_invoice_id=order.invoice_id):
        flash(f"UTR {utr} has already been used for another payment and cannot be approved again.", "danger")
        return redirect(url_for("finance.upi_orders"))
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


# ── Live UPI Orders Dashboard & Webhook Audit Log ──

def _build_collection_report(sid: int, period: str = "monthly", selected_date: str = "", selected_month: str = ""):
    today = date.today()
    sel_date = selected_date or today.isoformat()
    sel_month = selected_month or today.strftime("%Y-%m")

    payments_q = Payment.query.filter_by(school_id=sid)
    all_payments = payments_q.order_by(Payment.created_at.desc()).all()

    filtered_payments = []
    for p in all_payments:
        p_dt = p.created_at.date() if p.created_at else today
        if period == "daily":
            if p_dt.isoformat() == sel_date:
                filtered_payments.append(p)
        elif period == "monthly":
            if p_dt.strftime("%Y-%m") == sel_month:
                filtered_payments.append(p)
        else:
            filtered_payments.append(p)

    # Mode-wise summary
    mode_map = {}
    for p in filtered_payments:
        m = (p.mode or "Other").strip()
        mode_map.setdefault(m, {"mode": m, "count": 0, "amount": 0.0})
        mode_map[m]["count"] += 1
        mode_map[m]["amount"] += float(p.amount or 0.0)
    mode_rows = sorted(mode_map.values(), key=lambda x: x["amount"], reverse=True)

    # Class-wise summary (collected + pending dues across active invoices)
    invoices = Invoice.query.filter_by(school_id=sid).all()
    class_map = {}
    for inv in invoices:
        cname = inv.student.school_class.name if (inv.student and inv.student.school_class) else "Unassigned"
        class_map.setdefault(cname, {"class_name": cname, "invoices": 0, "billed": 0.0, "paid_total": 0.0, "pending_due": 0.0, "period_collected": 0.0})
        class_map[cname]["invoices"] += 1
        class_map[cname]["billed"] += float(inv.total_amount or 0.0)
        class_map[cname]["paid_total"] += float(inv.paid_amount or 0.0)
        class_map[cname]["pending_due"] += float(inv.balance_due or 0.0)

    for p in filtered_payments:
        inv = p.invoice
        cname = inv.student.school_class.name if (inv and inv.student and inv.student.school_class) else "Unassigned"
        class_map.setdefault(cname, {"class_name": cname, "invoices": 0, "billed": 0.0, "paid_total": 0.0, "pending_due": 0.0, "period_collected": 0.0})
        class_map[cname]["period_collected"] += float(p.amount or 0.0)

    class_rows = sorted(class_map.values(), key=lambda x: x["class_name"])
    period_total = round(sum(p.amount or 0.0 for p in filtered_payments), 2)
    total_pending = round(sum(r["pending_due"] for r in class_rows), 2)
    pending_invoices = [i for i in invoices if float(i.balance_due or 0.0) > 0]

    # Month-wise collection (last 6 months)
    all_success_payments = [p for p in Payment.query.filter_by(school_id=sid).all() if (p.status or "") == "Success"]
    month_map = {}
    today_m = date.today()
    for i_m in range(5, -1, -1):
        y = today_m.year
        m = today_m.month - i_m
        while m <= 0:
            m += 12
            y -= 1
        key = f"{y:04d}-{m:02d}"
        month_map[key] = {"month_key": key, "label": date(y, m, 1).strftime("%b %Y"), "count": 0, "amount": 0.0}
    for p in all_success_payments:
        if p.created_at:
            mk = p.created_at.strftime("%Y-%m")
            if mk in month_map:
                month_map[mk]["count"] += 1
                month_map[mk]["amount"] = round(month_map[mk]["amount"] + float(p.amount or 0.0), 2)
    month_rows = list(month_map.values())

    # Student-grouped Defaulter List (overdue & pending balances)
    def_map = {}
    for inv in pending_invoices:
        st = inv.student
        if not st:
            continue
        is_od = bool(inv.due_date and inv.due_date < today_m)
        rec_d = def_map.setdefault(st.id, {
            "student_id": st.id,
            "student_name": st.full_name,
            "roll_number": st.roll_number or "-",
            "class_name": st.school_class.name if st.school_class else "Unassigned",
            "invoice_count": 0,
            "overdue_count": 0,
            "earliest_due": inv.due_date,
            "total_due": 0.0,
        })
        rec_d["invoice_count"] += 1
        if is_od:
            rec_d["overdue_count"] += 1
        if inv.due_date and (rec_d["earliest_due"] is None or inv.due_date < rec_d["earliest_due"]):
            rec_d["earliest_due"] = inv.due_date
        rec_d["total_due"] = round(rec_d["total_due"] + float(inv.balance_due or 0.0), 2)
    defaulters = sorted(def_map.values(), key=lambda x: (-x["overdue_count"], -x["total_due"]))

    return {
        "period": period,
        "selected_date": sel_date,
        "selected_month": sel_month,
        "period_total": period_total,
        "period_count": len(filtered_payments),
        "total_pending": total_pending,
        "mode_rows": mode_rows,
        "class_rows": class_rows,
        "month_rows": month_rows,
        "defaulters": defaulters[:100],
        "pending_invoices": pending_invoices[:100],
        "payments": filtered_payments[:100],
    }


@finance_bp.route("/upi-orders")
@roles_required("school_admin", "accountant")
def upi_orders():
    sid = current_school_id()
    status_filter = (request.args.get("status") or "All").strip()
    q = UPIPaymentOrder.query.filter_by(school_id=sid)
    if status_filter and status_filter != "All":
        q = q.filter(UPIPaymentOrder.status == status_filter)
    orders = q.order_by(UPIPaymentOrder.created_at.desc()).limit(200).all()

    all_orders = UPIPaymentOrder.query.filter_by(school_id=sid).all()
    counts = {
        "All": len(all_orders),
        "Pending": sum(1 for o in all_orders if o.status == "Pending"),
        "UnderReview": sum(1 for o in all_orders if o.status == "UnderReview"),
        "Paid": sum(1 for o in all_orders if o.status == "Paid"),
        "Expired": sum(1 for o in all_orders if o.status == "Expired"),
        "Failed": sum(1 for o in all_orders if o.status == "Failed"),
    }
    webhook_logs = (
        UPIWebhookLog.query.filter((UPIWebhookLog.school_id == sid) | (UPIWebhookLog.school_id.is_(None)))
        .order_by(UPIWebhookLog.created_at.desc())
        .limit(100)
        .all()
    )
    gw_health = get_upi_gateway_health()
    unpaid_invoices = [
        inv for inv in Invoice.query.filter_by(school_id=sid).order_by(Invoice.due_date.asc()).limit(150).all()
        if float(inv.balance_due or 0.0) > 0
    ]
    return render_template(
        "admin/upi_orders.html",
        orders=orders,
        counts=counts,
        status_filter=status_filter,
        webhook_logs=webhook_logs,
        gw_health=gw_health,
        unpaid_invoices=unpaid_invoices,
    )


@finance_bp.route("/upi-orders/poll-now", methods=["POST"])
@roles_required("school_admin", "accountant")
def upi_orders_poll_now():
    sid = current_school_id()
    poll_res = poll_upi_gateway_now()
    pending = UPIPaymentOrder.query.filter(
        UPIPaymentOrder.school_id == sid,
        UPIPaymentOrder.status.in_(["Pending", "UnderReview"]),
    ).limit(30).all()
    settled = 0
    for o in pending:
        before = o.status
        check_upi_order_status(o)
        if before != "Paid" and o.status == "Paid":
            settled += 1
    log_audit("POLL_UPI_GATEWAY", "UPIPaymentOrder", sid, f"ok={poll_res.get('ok')} checked={len(pending)} settled={settled}")
    if poll_res.get("ok"):
        flash(f"Poll complete! Checked {len(pending)} pending order(s), auto-settled {settled}.", "success")
    else:
        flash(f"Gateway poll note: {poll_res.get('error', 'not configured')}. Checked {len(pending)} local order(s), settled {settled}.", "warning")
    return redirect(url_for("finance.upi_orders"))


@finance_bp.route("/upi-orders/<int:order_id>/reject", methods=["POST"])
@roles_required("school_admin", "accountant")
def reject_upi_order(order_id):
    sid = current_school_id()
    order = UPIPaymentOrder.query.filter_by(id=order_id, school_id=sid).first_or_404()
    if order.status == "Paid":
        flash("Cannot reject an already Paid order.", "warning")
    else:
        order.status = "Failed"
        db.session.commit()
        log_audit("REJECT_UPI_ORDER", "UPIPaymentOrder", order.id, f"Rejected {order.order_ref}")
        flash(f"Order {order.order_ref} marked as Rejected/Failed.", "info")
    return redirect(url_for("finance.upi_orders"))


@finance_bp.route("/upi-orders/<int:order_id>/cancel", methods=["POST"])
@roles_required("school_admin", "accountant")
def cancel_upi_order_admin(order_id):
    sid = current_school_id()
    order = UPIPaymentOrder.query.filter_by(id=order_id, school_id=sid).first_or_404()
    if order.status == "Paid":
        flash("Cannot cancel an already Paid order.", "warning")
        return redirect(url_for("finance.upi_orders"))
    res = cancel_upi_order(order)
    if order.status == "Pending":
        order.status = "Failed"
        db.session.commit()
    log_audit("CANCEL_UPI_ORDER", "UPIPaymentOrder", order.id, f"Cancelled {order.order_ref} remote={res.get('cancelled')}")
    flash(f"Order {order.order_ref} cancelled.", "success" if res.get("cancelled") else "info")
    return redirect(url_for("finance.upi_orders"))


@finance_bp.route("/webhooks/<int:log_id>/retry", methods=["POST"])
@roles_required("school_admin", "accountant")
def retry_webhook_log(log_id):
    import json as _json
    sid = current_school_id()
    wlog = UPIWebhookLog.query.filter_by(id=log_id).first_or_404()
    if wlog.school_id and wlog.school_id != sid:
        flash("Webhook does not belong to this campus.", "danger")
        return redirect(url_for("finance.upi_orders"))
    if not wlog.signature_valid:
        flash("Cannot retry a webhook with an invalid signature.", "danger")
        return redirect(url_for("finance.upi_orders"))
    try:
        payload = _json.loads(wlog.payload_json or "{}")
    except Exception:
        flash("Stored webhook payload is not valid JSON.", "danger")
        return redirect(url_for("finance.upi_orders"))
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    order = None
    if wlog.order_ref:
        order = UPIPaymentOrder.query.filter_by(school_id=sid, order_ref=wlog.order_ref).first()
    if not order and wlog.gateway_order_id:
        order = UPIPaymentOrder.query.filter_by(school_id=sid, gateway_order_id=wlog.gateway_order_id).first()
    if not order:
        flash("Matching UPI order not found for this webhook.", "warning")
        return redirect(url_for("finance.upi_orders"))
    ev = (wlog.event_type or "").lower()
    if ev in ("payment.paid", "payment.late", "order.paid", "payment.captured", "paid", "success"):
        utr = str(data.get("utr") or data.get("upi_txn_id") or data.get("txn_id") or "").strip()
        settle_upi_order(order, utr=utr, gateway_payment_id=utr or order.gateway_order_id, event_id=wlog.event_id)
        wlog.processed_ok = True
        wlog.error_message = ""
    elif ev in ("payment.rejected", "order.failed", "failed") and order.status in ("Pending", "UnderReview"):
        order.status = "Failed"
        wlog.processed_ok = True
    wlog.retried_count = int(wlog.retried_count or 0) + 1
    db.session.commit()
    flash(f"Retried webhook {wlog.event_type} for {order.order_ref} (status: {order.status}).", "success")
    return redirect(url_for("finance.upi_orders"))


# ── Daily / Monthly Collection Reports ──

@finance_bp.route("/reports")
@roles_required("school_admin", "accountant")
def collection_reports():
    sid = current_school_id()
    period = (request.args.get("period") or "monthly").strip().lower()
    if period not in ("daily", "monthly", "all"):
        period = "monthly"
    rep = _build_collection_report(
        sid,
        period=period,
        selected_date=request.args.get("date", ""),
        selected_month=request.args.get("month", ""),
    )
    return render_template("admin/finance_reports.html", report=rep)


@finance_bp.route("/reports/export/<fmt>")
@roles_required("school_admin", "accountant")
def export_collection_report(fmt):
    sid = current_school_id()
    period = (request.args.get("period") or "monthly").strip().lower()
    if period not in ("daily", "monthly", "all"):
        period = "monthly"
    rep = _build_collection_report(
        sid,
        period=period,
        selected_date=request.args.get("date", ""),
        selected_month=request.args.get("month", ""),
    )
    label = rep["selected_date"] if period == "daily" else (rep["selected_month"] if period == "monthly" else "All_Time")
    headers = ["Class / Program", "Invoices", "Total Billed (INR)", "Period Collected (INR)", "All-Time Paid (INR)", "Pending Due (INR)"]
    rows = [
        [r["class_name"], r["invoices"], round(r["billed"], 2), round(r["period_collected"], 2), round(r["paid_total"], 2), round(r["pending_due"], 2)]
        for r in rep["class_rows"]
    ]
    rows.append([])
    rows.append(["PAYMENT MODE BREAKDOWN", "Count", "Amount (INR)", "", "", ""])
    for m in rep["mode_rows"]:
        rows.append([m["mode"], m["count"], round(m["amount"], 2), "", "", ""])
    if fmt == "xlsx":
        buf = generate_excel_bytes(f"Collection {label}", headers, rows)
        return send_file(
            buf,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            as_attachment=True,
            download_name=f"VidyaSetu_Collection_{period}_{label}.xlsx",
        )
    buf = generate_generic_table_pdf(
        g.school,
        f"Fee Collection Report ({period.title()} — {label})",
        headers,
        [r for r in rows if r],
    )
    return send_file(
        buf,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"VidyaSetu_Collection_{period}_{label}.pdf",
    )


# ── Admin Counter UPI QR Collection ──

@finance_bp.route("/upi-orders/generate-qr", methods=["POST"])
@roles_required("school_admin", "accountant")
def generate_admin_upi_qr():
    sid = current_school_id()
    inv_id = request.form.get("invoice_id", type=int)
    if not inv_id:
        flash("Please select an unpaid student invoice to generate a UPI QR.", "warning")
        return redirect(url_for("finance.upi_orders"))
    inv = Invoice.query.filter_by(id=inv_id, school_id=sid).first_or_404()
    if float(inv.balance_due or 0.0) <= 0:
        flash(f"Invoice {inv.invoice_no} is already fully paid.", "info")
        return redirect(url_for("finance.index"))
    custom_amt = request.form.get("amount", type=float)
    try:
        order = create_upi_order(
            g.school,
            inv,
            redirect_url=url_for("finance.upi_orders", _external=True),
            custom_amount=custom_amt,
        )
    except UPIGatewayOfflineError as exc:
        flash(f"UPI Payment Currently Offline: {exc}", "danger")
        return redirect(url_for("finance.index"))
    log_audit(
        "GENERATE_ADMIN_UPI_QR",
        "UPIPaymentOrder",
        order.id,
        f"Counter QR {order.order_ref} for {inv.invoice_no} INR {order.amount:.2f} ({order.provider_mode})",
    )
    return redirect(url_for("finance.admin_upi_qr_view", order_ref=order.order_ref))


@finance_bp.route("/upi-orders/<order_ref>/qr")
@roles_required("school_admin", "accountant")
def admin_upi_qr_view(order_ref):
    sid = current_school_id()
    order = UPIPaymentOrder.query.filter_by(school_id=sid, order_ref=order_ref).first_or_404()
    qr_data_uri = generate_upi_qr_data_uri(order.upi_uri)
    receipt = None
    if order.receipt_no:
        receipt = Receipt.query.filter_by(school_id=sid, receipt_no=order.receipt_no).first()
    public_pay_url = url_for("public.upi_checkout", order_ref=order.order_ref, _external=True)
    return render_template(
        "admin/upi_qr_collect.html",
        order=order,
        qr_data_uri=qr_data_uri,
        receipt=receipt,
        public_pay_url=public_pay_url,
    )


@finance_bp.route("/upi-orders/<order_ref>/status")
@roles_required("school_admin", "accountant")
def admin_upi_qr_status(order_ref):
    sid = current_school_id()
    order = UPIPaymentOrder.query.filter_by(school_id=sid, order_ref=order_ref).first_or_404()
    st = {}
    if order.status in ("Pending", "UnderReview"):
        st = check_upi_order_status(order) or {}
    receipt_id = None
    verified_receipt_no = ""
    if order.status == "Paid" and order.receipt_no:
        rec = Receipt.query.filter_by(school_id=sid, receipt_no=order.receipt_no).first()
        if rec and is_receipt_verified(rec):
            receipt_id = rec.id
            verified_receipt_no = rec.receipt_no
    return jsonify({
        "order_ref": order.order_ref,
        "status": order.status,
        "amount": order.amount,
        "utr_number": order.utr_number,
        "receipt_no": verified_receipt_no,
        "receipt_id": receipt_id,
        "gateway_online": st.get("gateway_online", True),
    })


@finance_bp.route("/upi-orders/<order_ref>/utr", methods=["POST"])
@roles_required("school_admin", "accountant")
def admin_upi_submit_utr(order_ref):
    sid = current_school_id()
    order = UPIPaymentOrder.query.filter_by(school_id=sid, order_ref=order_ref).first_or_404()
    utr = (request.form.get("utr_number") or "").strip().upper()
    mark_paid = request.form.get("mark_paid") == "1"
    if order.status in ("Paid", "Expired", "Failed"):
        flash(f"Cannot submit UTR for an order with status {order.status}.", "warning")
        return redirect(url_for("finance.admin_upi_qr_view", order_ref=order.order_ref))
    if len(utr) < 10 or len(utr) > 22 or not utr.isalnum():
        flash("Please enter a valid 10–22 character alphanumeric UPI UTR / Reference number.", "warning")
        return redirect(url_for("finance.admin_upi_qr_view", order_ref=order.order_ref))
    if find_duplicate_utr(utr, exclude_order_id=order.id, exclude_invoice_id=order.invoice_id):
        flash(f"UTR {utr} has already been used for another payment.", "danger")
        return redirect(url_for("finance.admin_upi_qr_view", order_ref=order.order_ref))
    order.utr_number = utr
    if order.status == "Pending":
        order.status = "UnderReview"
    db.session.commit()
    if mark_paid:
        settle_upi_order(order, utr=utr, gateway_payment_id=utr)
        log_audit("COUNTER_UPI_SETTLE", "UPIPaymentOrder", order.id, f"{order.order_ref} UTR={utr} Receipt={order.receipt_no}")
        flash(f"Payment confirmed! Receipt {order.receipt_no} issued.", "success")
    else:
        res = submit_utr_to_gateway(order, utr)
        if order.status == "Paid":
            flash(f"UTR auto-verified by gateway! Receipt {order.receipt_no} issued.", "success")
        elif res.get("forwarded"):
            flash("UTR submitted to UPI Auto-Verify gateway. Auto-checking status...", "info")
        else:
            flash("UTR saved. Check the confirmation box to settle immediately if verified in your bank app.", "info")
    return redirect(url_for("finance.admin_upi_qr_view", order_ref=order.order_ref))


@finance_bp.route("/custom-payment", methods=["GET", "POST"])
@roles_required("school_admin", "accountant")
def custom_payment():
    """Dedicated admin counter to collect custom / ad-hoc payments from any student
    (even when all regular fee invoices are already Paid), defaulting to live UPI QR."""
    sid = current_school_id()

    if request.method == "POST":
        student_id = request.form.get("student_id", type=int)
        fee_label = (request.form.get("fee_label") or "").strip()
        amount = request.form.get("amount", type=float)
        mode = (request.form.get("mode") or "UPI").strip()
        cheque_no = (request.form.get("cheque_no") or "").strip()
        remarks = (request.form.get("remarks") or "").strip()

        student = Student.query.filter_by(id=student_id, school_id=sid).first() if student_id else None
        if not student:
            flash("Please select a valid student.", "danger")
            return redirect(url_for("finance.custom_payment"))
        if not fee_label:
            flash("Please enter a payment purpose / fee label.", "danger")
            return redirect(url_for("finance.custom_payment", student_id=student.id))
        if amount is None or amount <= 0 or amount > 5000000:
            flash("Please enter a valid amount between ₹1 and ₹50,00,000.", "danger")
            return redirect(url_for("finance.custom_payment", student_id=student.id))

        mode_norm = mode.upper()
        if mode_norm not in ("UPI", "CASH", "CHEQUE"):
            mode_norm = "UPI"
            mode = "UPI"
        elif mode_norm == "CASH":
            mode = "Cash"
        elif mode_norm == "CHEQUE":
            mode = "Cheque"
        else:
            mode = "UPI"

        if mode == "Cheque" and not cheque_no:
            flash("Please enter a Cheque Number to record a Cheque payment.", "danger")
            return redirect(url_for("finance.custom_payment", student_id=student.id))

        # Generate collision-safe custom invoice number
        year = datetime.utcnow().year
        inv_no = f"CINV-{year}-{secrets.token_hex(3).upper()}"
        while Invoice.query.filter_by(invoice_no=inv_no).first():
            inv_no = f"CINV-{year}-{secrets.token_hex(3).upper()}"

        inv = Invoice(
            school_id=sid,
            invoice_no=inv_no,
            student_id=student.id,
            fee_label=fee_label[:120],
            total_amount=round(amount, 2),
            discount_amount=0.0,
            late_fee=0.0,
            paid_amount=0.0,
            due_date=date.today(),
            status="Due",
        )
        db.session.add(inv)
        db.session.flush()

        # UPI (Default): Never mark Paid without live UPI QR / Auto-Verify settlement
        if mode == "UPI":
            try:
                order = create_upi_order(
                    g.school,
                    inv,
                    redirect_url=url_for("finance.custom_payment", _external=True),
                    custom_amount=round(amount, 2),
                )
            except UPIGatewayOfflineError as exc:
                db.session.rollback()
                flash(f"UPI Payment Currently Offline: {exc}", "danger")
                return redirect(url_for("finance.custom_payment", student_id=student.id))
            log_audit(
                "CREATE_CUSTOM_UPI_PAYMENT",
                "UPIPaymentOrder",
                order.id,
                f"Custom UPI QR {order.order_ref} for {student.full_name} ({inv.invoice_no}) — {fee_label} INR {order.amount:.2f}",
            )
            flash(
                f"Live UPI QR generated for {student.full_name} ({fee_label}). Ask the student to scan & pay below.",
                "info",
            )
            return redirect(url_for("finance.admin_upi_qr_view", order_ref=order.order_ref))

        # Verified offline Cash / Cheque counter collection
        _, receipt, _ = record_payment_and_receipt(
            inv,
            amount=round(amount, 2),
            mode=mode,
            gateway="Offline",
            collected_by=current_user.id,
            cheque_no=cheque_no,
            remarks=remarks or f"Custom payment: {fee_label}",
        )
        log_audit(
            "COLLECT_CUSTOM_FEE",
            "Receipt",
            receipt.id,
            f"Custom {mode} payment {receipt.receipt_no} for {student.full_name} ({inv.invoice_no}) — {fee_label} INR {amount:.2f}",
        )
        flash(
            f"Custom {mode} payment of ₹{amount:,.2f} recorded for {student.full_name}! Receipt {receipt.receipt_no} ready.",
            "success",
        )
        return redirect(url_for("finance.custom_payment", paid_receipt=receipt.receipt_no))

    # GET: Render Custom Payment Terminal
    students = Student.query.filter_by(school_id=sid, status="Active").order_by(Student.first_name.asc(), Student.roll_number.asc()).all()
    all_invoices = Invoice.query.filter_by(school_id=sid).all()

    paid_by_student = {}
    due_by_student = {}
    for inv in all_invoices:
        paid_by_student[inv.student_id] = paid_by_student.get(inv.student_id, 0.0) + float(inv.paid_amount or 0.0)
        if inv.status in ("Due", "Partial", "Pending"):
            due_by_student[inv.student_id] = due_by_student.get(inv.student_id, 0.0) + float(inv.balance_due or 0.0)

    students_data = []
    preselected_student_id = request.args.get("student_id", type=int)
    preselected_student = None
    for st in students:
        entry = {
            "id": st.id,
            "name": st.full_name,
            "roll_number": st.roll_number or "-",
            "admission_no": st.admission_no or "-",
            "class_section": st.class_section or "-",
            "total_paid": round(paid_by_student.get(st.id, 0.0), 2),
            "total_due": round(due_by_student.get(st.id, 0.0), 2),
        }
        students_data.append(entry)
        if preselected_student_id and st.id == preselected_student_id:
            preselected_student = entry

    # Recent custom invoices (CINV-*)
    custom_invoices = (
        Invoice.query.filter(Invoice.school_id == sid, Invoice.invoice_no.like("CINV-%"))
        .order_by(Invoice.created_at.desc())
        .limit(25)
        .all()
    )
    custom_inv_ids = [ci.id for ci in custom_invoices]
    upi_by_inv = {}
    if custom_inv_ids:
        for uo in (
            UPIPaymentOrder.query.filter(
                UPIPaymentOrder.school_id == sid,
                UPIPaymentOrder.invoice_id.in_(custom_inv_ids),
            )
            .order_by(UPIPaymentOrder.created_at.desc())
            .all()
        ):
            if uo.invoice_id not in upi_by_inv:
                upi_by_inv[uo.invoice_id] = uo

    today_dt = date.today()
    today_custom_total = 0.0
    pending_custom_upi = 0
    recent_custom = []
    for ci in custom_invoices:
        uo = upi_by_inv.get(ci.id)
        verified_rec = None
        pay_mode = "UPI"
        for p in (ci.payments or []):
            if p.receipt and is_receipt_verified(p.receipt):
                verified_rec = p.receipt
                pay_mode = p.mode or "Offline"
                break
        if verified_rec and ci.created_at and ci.created_at.date() == today_dt:
            today_custom_total += float(verified_rec.amount or 0.0)
        if uo and uo.status in ("Pending", "UnderReview"):
            pending_custom_upi += 1
            pay_mode = "UPI"
        recent_custom.append({
            "invoice_no": ci.invoice_no,
            "student_name": ci.student.full_name if ci.student else "Student",
            "fee_label": ci.fee_label,
            "amount": float(ci.total_amount or 0.0),
            "status": "Paid" if verified_rec else (uo.status if uo else ci.status),
            "mode": pay_mode,
            "receipt_id": verified_rec.id if verified_rec else None,
            "upi_order_ref": uo.order_ref if (uo and uo.status in ("Pending", "UnderReview")) else None,
            "created_label": ci.created_at.strftime("%d %b, %I:%M %p") if ci.created_at else "",
        })

    total_custom_count = Invoice.query.filter(Invoice.school_id == sid, Invoice.invoice_no.like("CINV-%")).count()

    paid_receipt_no = (request.args.get("paid_receipt") or "").strip()
    paid_receipt = None
    if paid_receipt_no:
        rec = Receipt.query.filter_by(school_id=sid, receipt_no=paid_receipt_no).first()
        if rec and is_receipt_verified(rec):
            paid_receipt = rec

    gw_health = get_upi_gateway_health(g.school)
    gateway_online = bool(gw_health.get("live_ready") or gw_health.get("online") or gw_health.get("ok"))

    return render_template(
        "admin/custom_payment.html",
        students_data=students_data,
        preselected_student_id=preselected_student_id,
        preselected_student=preselected_student,
        recent_custom=recent_custom,
        today_custom_total=round(today_custom_total, 2),
        total_custom_count=total_custom_count,
        pending_custom_upi=pending_custom_upi,
        paid_receipt=paid_receipt,
        gateway_online=gateway_online,
    )


@finance_bp.route("/structure/<int:fs_id>/edit", methods=["POST"])
@roles_required("school_admin", "accountant")
def edit_structure(fs_id):
    sid = current_school_id()
    fs = FeeStructure.query.filter_by(id=fs_id, school_id=sid).first_or_404()
    name = (request.form.get("name") or fs.name or "").strip()
    amount = request.form.get("amount", type=float)
    if not name or amount is None or amount <= 0:
        flash("Please provide a valid fee name and positive amount.", "danger")
        return redirect(url_for("finance.index"))
    fs.class_id = request.form.get("class_id", type=int) or fs.class_id
    fs.name = name
    fs.category = (request.form.get("category") or fs.category or "Tuition").strip()
    fs.amount = round(amount, 2)
    fs.frequency = (request.form.get("frequency") or fs.frequency or "Monthly").strip()
    fs.late_fee_per_day = max(0.0, request.form.get("late_fee_per_day", fs.late_fee_per_day or 0.0, type=float))
    db.session.commit()
    log_audit("UPDATE", "FeeStructure", fs.id, f"Updated {fs.name} INR {fs.amount:.2f}")
    flash(f"Fee structure '{fs.name}' updated.", "success")
    return redirect(url_for("finance.index"))


@finance_bp.route("/structure/<int:fs_id>/delete", methods=["POST"])
@roles_required("school_admin", "accountant")
def delete_structure(fs_id):
    sid = current_school_id()
    fs = FeeStructure.query.filter_by(id=fs_id, school_id=sid).first_or_404()
    label = fs.name
    db.session.delete(fs)
    db.session.commit()
    log_audit("DELETE", "FeeStructure", fs_id, f"Deleted fee structure {label}")
    flash(f"Fee structure '{label}' deleted.", "info")
    return redirect(url_for("finance.index"))


@finance_bp.route("/payment/<int:payment_id>/refund", methods=["POST"])
@roles_required("school_admin", "accountant")
def refund_payment(payment_id):
    sid = current_school_id()
    pay = Payment.query.filter_by(id=payment_id, school_id=sid).first_or_404()
    if (pay.status or "") == "Refunded":
        flash("This payment has already been refunded.", "warning")
        return redirect(url_for("finance.index"))
    if (pay.status or "") != "Success":
        flash("Only successful payments can be refunded.", "warning")
        return redirect(url_for("finance.index"))

    reason = (request.form.get("reason") or "Admin initiated refund").strip()[:180]
    pay.status = "Refunded"
    pay.remarks = f"{pay.remarks} | REFUNDED: {reason}".strip(" |")

    inv = pay.invoice
    if inv:
        inv.paid_amount = max(0.0, round(float(inv.paid_amount or 0.0) - float(pay.amount or 0.0), 2))
        if inv.balance_due <= 0:
            inv.status = "Paid"
        elif inv.paid_amount > 0:
            inv.status = "Partial"
        else:
            inv.status = "Due"

    db.session.commit()
    log_audit(
        "REFUND_PAYMENT",
        "Payment",
        pay.id,
        f"Refunded INR {pay.amount:.2f} ({pay.mode}) for Invoice {inv.invoice_no if inv else pay.invoice_id} — {reason}",
    )
    flash(f"Payment of ₹{pay.amount:,.2f} refunded and invoice balance updated.", "success")
    return redirect(url_for("finance.index"))


@finance_bp.route("/payment-settings", methods=["POST"])
@roles_required("school_admin", "accountant")
def save_payment_settings():
    sid = current_school_id()
    upi_vpa = (request.form.get("upi_merchant_vpa") or "").strip()
    gw_enabled = "1" if request.form.get("upi_gateway_enabled") == "1" else "0"
    receipt_template = (request.form.get("receipt_template") or "modern_emerald").strip()
    receipt_footer = (request.form.get("receipt_footer") or "").strip()[:240]

    updates = {
        "upi_merchant_vpa": upi_vpa,
        "upi_gateway_enabled": gw_enabled,
        "receipt_template": receipt_template,
        "receipt_footer": receipt_footer,
    }
    for k, v in updates.items():
        row = Setting.query.filter_by(school_id=sid, key=k).first()
        if row:
            row.value = v
        else:
            db.session.add(Setting(school_id=sid, key=k, value=v))
    db.session.commit()
    log_audit(
        "UPDATE_PAYMENT_SETTINGS",
        "Setting",
        sid,
        f"upi_vpa={upi_vpa or '(env)'} gateway_enabled={gw_enabled} template={receipt_template}",
    )
    flash("Payment & UPI gateway settings saved!", "success")
    return redirect(url_for("finance.index"))
