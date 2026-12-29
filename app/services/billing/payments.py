import hashlib
import hmac
import secrets
from datetime import datetime
from app.core.config.settings import Config
from app.core.runtime.extensions import db
from app.models import Invoice, Payment, Receipt, School
from app.services.messaging.channels import send_whatsapp, send_email


def generate_receipt_no(school_id: int) -> str:
    year = datetime.utcnow().year
    count = Receipt.query.filter_by(school_id=school_id).count() + 1001
    return f"VS-{year}-{count}"


def record_payment_and_receipt(
    invoice: Invoice,
    amount: float,
    mode: str = "UPI",
    gateway: str = "Mock",
    gateway_order_id: str = "",
    gateway_payment_id: str = "",
    collected_by=None,
    cheque_no: str = "",
    remarks: str = "",
):
    """
    Idempotent payment + receipt creation. Updates invoice status,
    generates receipt number, and triggers WhatsApp + Email confirmation.
    """
    if gateway_payment_id:
        existing = Payment.query.filter_by(
            gateway_payment_id=gateway_payment_id,
            invoice_id=invoice.id,
        ).first()
        if existing and existing.receipt:
            return existing, existing.receipt, False

    amount = round(float(amount), 2)
    payment = Payment(
        school_id=invoice.school_id,
        invoice_id=invoice.id,
        student_id=invoice.student_id,
        amount=amount,
        mode=mode,
        status="Success",
        gateway=gateway,
        gateway_order_id=gateway_order_id or f"ORD-{secrets.token_hex(4).upper()}",
        gateway_payment_id=gateway_payment_id or f"PAY-{secrets.token_hex(5).upper()}",
        cheque_no=cheque_no,
        collected_by=collected_by,
        remarks=remarks,
    )
    db.session.add(payment)
    db.session.flush()

    invoice.paid_amount = round(invoice.paid_amount + amount, 2)
    if invoice.balance_due <= 0:
        invoice.status = "Paid"
    elif invoice.paid_amount > 0:
        invoice.status = "Partial"

    receipt = Receipt(
        school_id=invoice.school_id,
        receipt_no=generate_receipt_no(invoice.school_id),
        payment_id=payment.id,
        student_id=invoice.student_id,
        amount=amount,
        mode=mode,
    )
    db.session.add(receipt)
    db.session.commit()

    # Notify parent via WhatsApp + Email
    student = invoice.student
    parent = student.primary_parent if student else None
    school = db.session.get(School, invoice.school_id)
    school_name = school.name if school else "School"
    if parent:
        msg = (
            f"Dear Parent, payment of INR {amount:,.0f} for {student.full_name} "
            f"({student.class_section}) has been received via {mode}. "
            f"Receipt No: {receipt.receipt_no}. Thank you! - {school_name} (Powered by VidyaSetu)"
        )
        send_whatsapp(
            invoice.school_id,
            parent.whatsapp_number,
            msg,
            template_code="fee_receipt",
            recipient_name=parent.father_name or parent.mother_name or "Parent",
            dedupe_key=f"receipt-{receipt.receipt_no}",
        )
        receipt.sent_whatsapp = True
        if parent.email:
            send_email(
                invoice.school_id,
                parent.email,
                f"Fee Receipt {receipt.receipt_no} - {school_name}",
                msg,
                template_code="fee_receipt",
                recipient_name=parent.father_name or "Parent",
                dedupe_key=f"receipt-email-{receipt.receipt_no}",
            )
            receipt.sent_email = True
        db.session.commit()

    return payment, receipt, True


def is_receipt_verified(receipt: Receipt) -> bool:
    """Strictly verify that a receipt is backed by a verified, successful payment before showing success or PDF."""
    if not receipt:
        return False
    pay = getattr(receipt, "payment", None)
    if not pay:
        pay = db.session.get(Payment, receipt.payment_id) if receipt.payment_id else None
    if not pay or (pay.status or "").strip() != "Success":
        return False
    if (pay.gateway or "").strip().lower() == "mock":
        return False
    mode_low = (pay.mode or receipt.mode or "").strip().lower()
    if "upi" in mode_low:
        from app.models import UPIPaymentOrder
        ord_row = UPIPaymentOrder.query.filter_by(receipt_no=receipt.receipt_no).first()
        if ord_row:
            return ord_row.status == "Paid"
        # Legacy UPI receipts without an order row must still have a non-empty verified reference
        return bool((pay.gateway_payment_id or "").strip())
    return True
