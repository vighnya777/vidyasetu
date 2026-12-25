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


def verify_razorpay_webhook_signature(raw_body: bytes, signature: str) -> bool:
    if not Config.RAZORPAY_WEBHOOK_SECRET:
        return True  # Mock mode allows simulated webhook verification
    expected = hmac.new(
        Config.RAZORPAY_WEBHOOK_SECRET.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature or "")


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
        existing = Payment.query.filter_by(gateway_payment_id=gateway_payment_id).first()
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
