"""
VidyaSetu UPI Payment Gateway Integration (compatible with mynkdev-21/upi-gateway).

Supports:
1. Live UPI Gateway API (POST /api/v1/orders, GET /api/v1/orders/<id>) with
   dynamic QR, UPI intent links, hosted checkout, and automatic payment detection.
2. Timestamped HMAC-SHA256 signed webhooks (`t=<unix_ts>,v1=<hex_sig>`) with
   5-minute replay tolerance and event_id / event_sequence idempotency.
3. Direct UPI VPA fallback (dynamic NPCI `upi://pay` QR + mobile intent + 12-digit UTR
   submission and admin review) when an external gateway URL is not configured.
"""

import base64
import hashlib
import hmac
import io
import json
import secrets
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

import qrcode

from app.core.config.settings import Config
from app.core.runtime.extensions import db
from app.models import Invoice, UPIPaymentOrder
from app.services.billing.payments import record_payment_and_receipt


def build_npci_upi_uri(vpa: str, payee_name: str, amount: float, order_ref: str, note: str = "School Fee") -> str:
    params = {
        "pa": vpa.strip(),
        "pn": (payee_name or "VidyaSetu")[:40],
        "am": f"{float(amount):.2f}",
        "cu": "INR",
        "tr": order_ref,
        "tn": (note or "Fee Payment")[:50],
    }
    return "upi://pay?" + urllib.parse.urlencode(params)


def generate_upi_qr_data_uri(upi_uri: str) -> str:
    qr = qrcode.QRCode(version=None, box_size=8, border=2)
    qr.add_data(upi_uri)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0D3B26", back_color="#FFFFFF")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def _gateway_headers() -> dict:
    return {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-API-Key": Config.UPI_GATEWAY_API_KEY,
        "X-API-Secret": Config.UPI_GATEWAY_API_SECRET,
        "Authorization": f"Bearer {Config.UPI_GATEWAY_API_KEY}",
        "User-Agent": "VidyaSetu-ERP/1.0",
    }


def create_upi_order(school, invoice: Invoice, redirect_url: str = "") -> UPIPaymentOrder:
    """Create a fresh UPI payment order via mynkdev-21/upi-gateway or Direct UPI fallback."""
    amount = round(float(invoice.balance_due), 2)
    order_ref = f"VS-UPI-{datetime.utcnow().strftime('%Y%m%d')}-{secrets.token_hex(4).upper()}"
    expiry_mins = max(5, int(Config.UPI_ORDER_EXPIRY_MINUTES or 15))
    expires_at = datetime.utcnow() + timedelta(minutes=expiry_mins)

    student = invoice.student
    parent = student.primary_parent if student else None
    cust_name = student.full_name if student else "Student"
    cust_email = (
        (getattr(parent, "email", "") if parent else "")
        or getattr(student, "email", "")
        or "parent@vidyasetu.in"
    )
    cust_mobile = (
        (getattr(parent, "whatsapp_number", "") if parent else "")
        or (getattr(parent, "primary_mobile", "") if parent else "")
        or "9999999999"
    )

    gateway_order_id = ""
    payment_url = ""
    upi_uri = ""
    provider_mode = "DirectUPI"

    if Config.upi_gateway_live():
        endpoint = f"{Config.UPI_GATEWAY_BASE_URL}/api/v1/orders"
        payload = {
            "amount": amount,
            "client_txn_id": order_ref,
            "order_id": order_ref,
            "p_info": f"{invoice.fee_label} ({invoice.invoice_no})",
            "customer_name": cust_name,
            "customer_email": cust_email,
            "customer_mobile": cust_mobile,
            "redirect_url": redirect_url,
            "metadata": {
                "invoice_id": invoice.id,
                "invoice_no": invoice.invoice_no,
                "school_id": invoice.school_id,
                "student_id": invoice.student_id,
            },
        }
        try:
            req = urllib.request.Request(
                endpoint,
                data=json.dumps(payload).encode("utf-8"),
                headers=_gateway_headers(),
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                body = json.loads(resp.read().decode("utf-8") or "{}")
            data = body.get("data") if isinstance(body.get("data"), dict) else body
            gateway_order_id = str(
                data.get("order_id")
                or data.get("id")
                or data.get("reference")
                or order_ref
            )
            payment_url = str(data.get("payment_url") or data.get("checkout_url") or "")
            upi_uri = str(
                data.get("upi_intent")
                or data.get("upi_uri")
                or data.get("qr_string")
                or ""
            )
            provider_mode = "UPIGateway"
        except Exception:
            # Fall back cleanly to Direct UPI QR so fee collection is never blocked
            provider_mode = "DirectUPI"

    if not upi_uri:
        vpa = Config.UPI_MERCHANT_VPA or "vidyasetu@upi"
        payee = Config.UPI_MERCHANT_NAME or (school.name if school else "VidyaSetu")
        upi_uri = build_npci_upi_uri(
            vpa=vpa,
            payee_name=payee,
            amount=amount,
            order_ref=order_ref,
            note=f"{invoice.invoice_no} {invoice.fee_label}",
        )

    order = UPIPaymentOrder(
        school_id=invoice.school_id,
        invoice_id=invoice.id,
        student_id=invoice.student_id,
        order_ref=order_ref,
        gateway_order_id=gateway_order_id or order_ref,
        amount=amount,
        upi_uri=upi_uri,
        payment_url=payment_url,
        status="Pending",
        provider_mode=provider_mode,
        expires_at=expires_at,
    )
    db.session.add(order)
    db.session.commit()
    return order


def verify_upi_webhook_signature(
    raw_body: bytes,
    sig_header: str,
    tolerance_seconds: int = 300,
) -> bool:
    """
    Verify timestamped HMAC-SHA256 webhook signature (`t=...,v1=...`)
    matching mynkdev-21/upi-gateway's 5-minute validation window.
    """
    secret = Config.UPI_GATEWAY_WEBHOOK_SECRET
    if not secret:
        return True  # Allow local/dev testing if signing secret not configured yet
    if not sig_header:
        return False

    parts = {}
    for seg in sig_header.split(","):
        if "=" in seg:
            k, v = seg.split("=", 1)
            parts[k.strip()] = v.strip()

    ts_str = parts.get("t", "")
    v1 = parts.get("v1", "")
    if ts_str and v1:
        try:
            ts_int = int(ts_str)
        except ValueError:
            return False
        if abs(int(time.time()) - ts_int) > tolerance_seconds:
            return False
        signed_payload = f"{ts_str}.".encode("utf-8") + raw_body
        expected_ts = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected_ts, v1):
            return True
        expected_raw = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected_raw, v1)

    # Fallback raw HMAC check if header contains bare hex digest
    expected_plain = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected_plain, sig_header.strip())


def settle_upi_order(
    order: UPIPaymentOrder,
    utr: str = "",
    gateway_payment_id: str = "",
    event_id: str = "",
    event_sequence=None,
):
    """Idempotently mark a UPI order Paid, settle the invoice, and generate Receipt + Email/WhatsApp."""
    if event_id and order.last_event_id == event_id:
        return order, None, False
    if event_sequence is not None and order.last_event_sequence is not None:
        if int(event_sequence) < int(order.last_event_sequence):
            return order, None, False

    if order.status == "Paid" and order.receipt_no:
        return order, None, False

    invoice = db.session.get(Invoice, order.invoice_id)
    if not invoice:
        return order, None, False

    pay_ref = (utr or gateway_payment_id or order.gateway_order_id or order.order_ref).strip()
    _, receipt, created = record_payment_and_receipt(
        invoice,
        amount=min(order.amount, invoice.balance_due) if invoice.balance_due > 0 else order.amount,
        mode="UPI",
        gateway=order.provider_mode or "UPIGateway",
        gateway_order_id=order.gateway_order_id or order.order_ref,
        gateway_payment_id=pay_ref,
        remarks=f"Auto-verified UPI payment (UTR: {utr})" if utr else "Auto-verified UPI Gateway payment",
    )

    order.status = "Paid"
    if utr:
        order.utr_number = utr.strip()
    if event_id:
        order.last_event_id = event_id
    if event_sequence is not None:
        order.last_event_sequence = int(event_sequence)
    order.receipt_no = receipt.receipt_no
    order.paid_at = datetime.utcnow()
    db.session.commit()
    return order, receipt, created


def check_upi_order_status(order: UPIPaymentOrder) -> dict:
    """
    Live automatic payment detector polled by the checkout UI.
    Queries mynkdev-21/upi-gateway GET /api/v1/orders/<id> when live,
    and automatically settles the invoice as soon as payment is confirmed.
    """
    now = datetime.utcnow()

    if order.status in ("Pending", "UnderReview") and order.provider_mode == "UPIGateway" and Config.upi_gateway_live():
        lookup_id = order.gateway_order_id or order.order_ref
        endpoint = f"{Config.UPI_GATEWAY_BASE_URL}/api/v1/orders/{urllib.parse.quote(lookup_id)}"
        try:
            req = urllib.request.Request(endpoint, headers=_gateway_headers(), method="GET")
            with urllib.request.urlopen(req, timeout=6) as resp:
                body = json.loads(resp.read().decode("utf-8") or "{}")
            data = body.get("data") if isinstance(body.get("data"), dict) else body
            gw_status = str(data.get("status", "")).strip().lower()
            if gw_status in ("paid", "success", "completed"):
                utr = str(data.get("utr") or data.get("upi_txn_id") or data.get("txn_id") or "")
                settle_upi_order(order, utr=utr, gateway_payment_id=utr or lookup_id)
            elif gw_status == "expired" and order.status == "Pending":
                order.status = "Expired"
                db.session.commit()
            elif gw_status == "under_review" and order.status == "Pending":
                order.status = "UnderReview"
                db.session.commit()
            elif gw_status == "failed" and order.status == "Pending":
                order.status = "Failed"
                db.session.commit()
        except Exception:
            pass

    if order.status == "Pending" and order.expires_at and now > order.expires_at:
        order.status = "Expired"
        db.session.commit()

    rem_secs = max(0, int((order.expires_at - now).total_seconds())) if order.expires_at else 0
    return {
        "order_ref": order.order_ref,
        "status": order.status,
        "receipt_no": order.receipt_no or "",
        "utr_number": order.utr_number or "",
        "expires_in_seconds": rem_secs,
        "provider_mode": order.provider_mode,
    }
