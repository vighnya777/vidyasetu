"""
VidyaSetu UPI Payment Gateway Integration.

Primary: Self-hosted UPI Auto-Verify REST API (https://vidyasetu-upi-auto-verify.onrender.com/docs)
  - Auth: `X-API-Key` header (+ optional `Idempotency-Key`)
  - Health: `GET /api/health`
  - Create order: `POST /api/orders` (`reference_id`, `payer_name`, `payer_contact`, `amount`, `return_url`)
  - Check status: `GET /api/orders/<order_id>`
  - Submit UTR:   `POST /api/orders/<order_id>/utr`
  - Cancel order: `POST /api/orders/<order_id>/cancel`
  - Webhooks:     `X-UPIVerify-Event`, `X-UPIVerify-Timestamp`, `X-UPIVerify-Signature: sha256=<hex>`

Fallbacks:
  - Legacy `POST /api/v1/orders` & `GET /api/v1/orders/<id>` (if upstream returns 404 on `/api/orders`)
  - Direct UPI VPA QR (`upi://pay?...`) + manual UTR review when no external gateway URL/key is configured
"""

import base64
import hashlib
import hmac
import io
import os
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

import qrcode

from app.core.config.settings import Config
from app.core.runtime.extensions import db
from flask import current_app
from app.models import Invoice, Payment, UPIPaymentOrder, UPIWebhookLog


class UPIGatewayOfflineError(RuntimeError):
    """Raised when the live UPI Auto-Verify gateway is unconfigured, offline, or unreachable."""


def find_duplicate_utr(utr: str, exclude_order_id=None, exclude_invoice_id=None):
    """Return an existing UPIPaymentOrder or Payment if this UTR was already used on another order/invoice."""
    clean = (utr or "").strip().upper()
    if not clean:
        return None
    q_ord = UPIPaymentOrder.query.filter(db.func.upper(UPIPaymentOrder.utr_number) == clean)
    if exclude_order_id is not None:
        q_ord = q_ord.filter(UPIPaymentOrder.id != exclude_order_id)
    dup_ord = q_ord.first()
    if dup_ord:
        return dup_ord
    q_pay = Payment.query.filter(db.func.upper(Payment.gateway_payment_id) == clean)
    if exclude_invoice_id is not None:
        q_pay = q_pay.filter(Payment.invoice_id != exclude_invoice_id)
    return q_pay.first()
from app.services.billing.payments import record_payment_and_receipt


def build_npci_upi_uri(vpa: str, payee_name: str, amount: float, order_ref: str, note: str = "College Fee") -> str:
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


def _gateway_headers(idempotency_key: str = "") -> dict:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-API-Key": Config.UPI_GATEWAY_API_KEY,
        "User-Agent": "VidyaSetu-ERP/1.0",
    }
    if idempotency_key:
        headers["Idempotency-Key"] = str(idempotency_key)[:120]
    if Config.UPI_GATEWAY_API_SECRET:
        headers["X-API-Secret"] = Config.UPI_GATEWAY_API_SECRET
        headers["Authorization"] = f"Bearer {Config.UPI_GATEWAY_API_KEY}"
    return headers



def is_campus_upi_enabled(school_id) -> bool:
    """Check whether the campus Payment Gateway Toggle is ON (defaults to ON)."""
    if not school_id:
        return True
    try:
        from app.models import Setting
        row = Setting.query.filter_by(school_id=school_id, key="upi_gateway_enabled").first()
        if row and str(row.value or "").strip().lower() in ("0", "false", "off", "no"):
            return False
    except Exception:
        pass
    return True


def get_campus_upi_vpa(school_id) -> str:
    """Return campus-configured UPI ID from Admin Payment Settings, falling back to Config."""
    if school_id:
        try:
            from app.models import Setting
            row = Setting.query.filter_by(school_id=school_id, key="upi_merchant_vpa").first()
            if row and (row.value or "").strip():
                return row.value.strip()
        except Exception:
            pass
    return (Config.UPI_MERCHANT_VPA or "").strip()


def get_upi_gateway_health(school=None, timeout: int = 5) -> dict:
    """Check public GET /api/health on the configured UPI Auto-Verify gateway."""
    if isinstance(school, int):
        timeout = school
        school = None
    sid = getattr(school, "id", None)
    if sid and not is_campus_upi_enabled(sid):
        return {"configured": True, "online": False, "mode": "Disabled", "error": "Turned OFF in Campus Payment Settings"}
    if not Config.upi_gateway_live():
        return {"configured": False, "online": False, "mode": "Direct UPI"}
    endpoint = f"{Config.UPI_GATEWAY_BASE_URL}/api/health"
    try:
        req = urllib.request.Request(endpoint, headers={"Accept": "application/json", "User-Agent": "VidyaSetu-ERP/1.0"}, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8") or "{}")
        return {
            "configured": True,
            "online": resp.status == 200,
            "mode": "UPI Auto-Verify",
            "details": data,
        }
    except Exception as exc:
        return {"configured": True, "online": False, "mode": "Offline", "error": str(exc)[:180]}


def create_upi_order(school, invoice: Invoice, redirect_url: str = "", custom_amount: float = None, require_live: bool = True) -> UPIPaymentOrder:
    """Create a fresh UPI payment order via UPI Auto-Verify (POST /api/orders) with legacy & Direct UPI fallbacks."""
    sid = getattr(school, "id", None) or getattr(invoice, "school_id", None)
    if sid and not is_campus_upi_enabled(sid):
        raise UPIGatewayOfflineError("Online UPI Payment Gateway is currently turned OFF in Admin Payment Settings.")
    balance = round(float(invoice.balance_due), 2)
    if custom_amount is not None and float(custom_amount) > 0:
        amount = round(min(float(custom_amount), balance), 2) if balance > 0 else round(float(custom_amount), 2)
    else:
        amount = balance
    order_ref = f"VS-UPI-{datetime.utcnow().strftime('%Y%m%d')}-{secrets.token_hex(4).upper()}"
    expiry_mins = max(5, int(Config.UPI_ORDER_EXPIRY_MINUTES or 15))
    expires_at = datetime.utcnow() + timedelta(minutes=expiry_mins)

    student = invoice.student
    parent = getattr(student, "primary_parent", None) if student else None
    cust_name = (student.full_name if student else "Student")[:100]
    cust_email = (
        (getattr(student, "email", "") if student else "")
        or (getattr(parent, "email", "") if parent else "")
        or "student@vidyasetu.in"
    )
    cust_mobile = (
        (getattr(student, "phone", "") if student else "")
        or (getattr(parent, "whatsapp_number", "") if parent else "")
        or (getattr(parent, "primary_mobile", "") if parent else "")
        or ""
    )
    payer_contact = cust_email or cust_mobile

    gateway_order_id = ""
    payment_url = ""
    upi_uri = ""
    provider_mode = "DirectUPI"

    allow_direct = os.environ.get("ALLOW_DIRECT_UPI_FALLBACK", "").strip() == "1"
    if require_live and not Config.upi_gateway_live() and not allow_direct:
        raise UPIGatewayOfflineError(
            "Online UPI payment verification is currently offline / not available. Please try again later or pay at the campus counter."
        )

    gateway_error_msg = ""
    if Config.upi_gateway_live():
        # 1. Primary: UPI Auto-Verify REST API (POST /api/orders)
        auto_verify_payload = {
            "reference_id": order_ref,
            "payer_name": cust_name,
            "payer_contact": payer_contact,
            "amount": f"{amount:.2f}",
            "return_url": redirect_url,
        }
        try:
            req = urllib.request.Request(
                f"{Config.UPI_GATEWAY_BASE_URL}/api/orders",
                data=json.dumps(auto_verify_payload).encode("utf-8"),
                headers=_gateway_headers(idempotency_key=order_ref),
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                body = json.loads(resp.read().decode("utf-8") or "{}")
            data = body.get("data") if isinstance(body.get("data"), dict) else body
            gateway_order_id = str(
                data.get("order_id") or data.get("id") or order_ref
            )
            payment_url = str(
                data.get("pay_url") or data.get("payment_url") or data.get("checkout_url") or ""
            )
            upi_uri = str(
                data.get("upi_uri") or data.get("upi_intent") or data.get("qr_string") or ""
            )
            unique_amt = data.get("unique_amount")
            if unique_amt is not None:
                try:
                    amount = round(float(unique_amt), 2)
                except (TypeError, ValueError):
                    pass
            provider_mode = "UPIAutoVerify"
        except urllib.error.HTTPError as http_exc:
            if http_exc.code == 404:
                # 2. Fallback: legacy POST /api/v1/orders
                legacy_payload = {
                    "amount": amount,
                    "client_txn_id": order_ref,
                    "order_id": order_ref,
                    "p_info": f"{invoice.fee_label} ({invoice.invoice_no})",
                    "customer_name": cust_name,
                    "customer_email": cust_email,
                    "customer_mobile": cust_mobile or "9999999999",
                    "redirect_url": redirect_url,
                    "metadata": {
                        "invoice_id": invoice.id,
                        "invoice_no": invoice.invoice_no,
                        "school_id": invoice.school_id,
                        "student_id": invoice.student_id,
                    },
                }
                try:
                    req2 = urllib.request.Request(
                        f"{Config.UPI_GATEWAY_BASE_URL}/api/v1/orders",
                        data=json.dumps(legacy_payload).encode("utf-8"),
                        headers=_gateway_headers(idempotency_key=order_ref),
                        method="POST",
                    )
                    with urllib.request.urlopen(req2, timeout=12) as resp2:
                        body2 = json.loads(resp2.read().decode("utf-8") or "{}")
                    data2 = body2.get("data") if isinstance(body2.get("data"), dict) else body2
                    gateway_order_id = str(
                        data2.get("order_id") or data2.get("id") or data2.get("reference") or order_ref
                    )
                    payment_url = str(data2.get("payment_url") or data2.get("checkout_url") or "")
                    upi_uri = str(data2.get("upi_intent") or data2.get("upi_uri") or data2.get("qr_string") or "")
                    provider_mode = "UPIGateway"
                except Exception as exc2:
                    gateway_error_msg = str(exc2)[:160]
                    provider_mode = "DirectUPI"
            else:
                gateway_error_msg = f"HTTP {http_exc.code}"
                try:
                    current_app.logger.warning("UPI Auto-Verify HTTP %s on /api/orders for %s", http_exc.code, order_ref)
                except Exception:
                    pass
                provider_mode = "DirectUPI"
        except Exception as exc:
            gateway_error_msg = str(exc)[:160]
            try:
                current_app.logger.warning("UPI Auto-Verify /api/orders failed for %s: %s", order_ref, gateway_error_msg)
            except Exception:
                pass
            provider_mode = "DirectUPI"

        if require_live and provider_mode == "DirectUPI" and not allow_direct:
            raise UPIGatewayOfflineError(
                "UPI payment verification server is currently offline or unreachable. Please try again in a moment."
            )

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


def submit_utr_to_gateway(order: UPIPaymentOrder, utr: str) -> dict:
    """Forward a student's manual 12-digit UTR / FamPay Ref to UPI Auto-Verify."""
    if not (order.provider_mode == "UPIAutoVerify" and Config.upi_gateway_live()):
        return {"forwarded": False, "status": order.status}
    lookup_id = order.gateway_order_id or order.order_ref
    endpoint = f"{Config.UPI_GATEWAY_BASE_URL}/api/orders/{urllib.parse.quote(lookup_id)}/utr"
    try:
        req = urllib.request.Request(
            endpoint,
            data=json.dumps({"utr": utr.strip().upper()}).encode("utf-8"),
            headers=_gateway_headers(),
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = json.loads(resp.read().decode("utf-8") or "{}")
        data = body.get("data") if isinstance(body.get("data"), dict) else body
        gw_status = str(data.get("status") or "").strip().lower()
        if gw_status in ("paid", "verified", "success", "completed"):
            settle_upi_order(order, utr=utr.strip().upper(), gateway_payment_id=utr.strip().upper())
        return {"forwarded": True, "status": order.status, "response": data}
    except Exception as exc:
        return {"forwarded": False, "status": order.status, "error": str(exc)[:180]}


def cancel_upi_order(order: UPIPaymentOrder) -> dict:
    """Cancel a pending order on UPI Auto-Verify."""
    if not (order.provider_mode == "UPIAutoVerify" and Config.upi_gateway_live()):
        return {"cancelled": False}
    lookup_id = order.gateway_order_id or order.order_ref
    endpoint = f"{Config.UPI_GATEWAY_BASE_URL}/api/orders/{urllib.parse.quote(lookup_id)}/cancel"
    try:
        req = urllib.request.Request(endpoint, data=b"{}", headers=_gateway_headers(), method="POST")
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8") or "{}")
        if order.status == "Pending":
            order.status = "Failed"
            db.session.commit()
        return {"cancelled": True, "response": data}
    except Exception as exc:
        return {"cancelled": False, "error": str(exc)[:180]}


def verify_upi_webhook_signature(
    raw_body: bytes,
    sig_header: str,
    timestamp_header: str = "",
    tolerance_seconds: int = 300,
) -> bool:
    """
    Verify HMAC-SHA256 webhook signature supporting:
    1. UPI Auto-Verify: `X-UPIVerify-Timestamp` + `X-UPIVerify-Signature: sha256=<hex>`
       computed over `f"{timestamp}.".encode("utf-8") + raw_body`
    2. Legacy format: `t=<unix_ts>,v1=<hex>` or bare hex digest
    """
    secret = Config.UPI_GATEWAY_WEBHOOK_SECRET
    if not secret:
        # Fail-closed when live UPI gateway is configured so forged webhooks cannot settle fees
        if Config.upi_gateway_live():
            return False
        return True
    if not sig_header:
        return False

    sig_clean = sig_header.strip()

    # 1. UPI Auto-Verify (`X-UPIVerify-Signature: sha256=<hex>` + `X-UPIVerify-Timestamp`)
    if timestamp_header:
        try:
            ts_int = int(str(timestamp_header).strip())
        except ValueError:
            return False
        if abs(int(time.time()) - ts_int) > tolerance_seconds:
            return False
        signed_payload = f"{timestamp_header.strip()}.".encode("utf-8") + raw_body
        expected_hex = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
        expected_prefixed = f"sha256={expected_hex}"
        if hmac.compare_digest(expected_prefixed, sig_clean) or hmac.compare_digest(expected_hex, sig_clean):
            return True

    # 2. Legacy `t=...,v1=...` format
    parts = {}
    for seg in sig_clean.split(","):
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

    # 3. Bare `sha256=<hex>` or raw hex digest fallback
    expected_plain = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected_plain, sig_clean) or hmac.compare_digest(f"sha256={expected_plain}", sig_clean)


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

    clean_utr = (utr or "").strip().upper()
    if clean_utr and find_duplicate_utr(clean_utr, exclude_order_id=order.id, exclude_invoice_id=invoice.id):
        return order, None, False

    pay_ref = (clean_utr or gateway_payment_id or order.gateway_order_id or order.order_ref).strip()
    settle_amount = min(order.amount, invoice.balance_due) if invoice.balance_due > 0 else order.amount
    # Account for UPI Auto-Verify unique-paise offset (e.g. ₹999.97 for a ₹1000 invoice)
    if (
        order.provider_mode == "UPIAutoVerify"
        and invoice.balance_due > settle_amount
        and round(invoice.balance_due - settle_amount, 2) <= 1.0
    ):
        settle_amount = round(float(invoice.balance_due), 2)
    _, receipt, created = record_payment_and_receipt(
        invoice,
        amount=settle_amount,
        mode="UPI",
        gateway=order.provider_mode or "UPIAutoVerify",
        gateway_order_id=order.gateway_order_id or order.order_ref,
        gateway_payment_id=pay_ref,
        remarks=f"Auto-verified UPI payment (UTR: {utr})" if utr else "Auto-verified UPI payment",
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
    Queries UPI Auto-Verify GET /api/orders/<id> (or legacy /api/v1/orders/<id>)
    and automatically settles the invoice as soon as payment is confirmed.
    """
    now = datetime.utcnow()
    gateway_online = True

    if order.status in ("Pending", "UnderReview") and order.provider_mode in ("UPIAutoVerify", "UPIGateway") and Config.upi_gateway_live():
        lookup_id = order.gateway_order_id or order.order_ref
        if order.provider_mode == "UPIAutoVerify":
            endpoint = f"{Config.UPI_GATEWAY_BASE_URL}/api/orders/{urllib.parse.quote(lookup_id)}"
        else:
            endpoint = f"{Config.UPI_GATEWAY_BASE_URL}/api/v1/orders/{urllib.parse.quote(lookup_id)}"
        try:
            req = urllib.request.Request(endpoint, headers=_gateway_headers(), method="GET")
            with urllib.request.urlopen(req, timeout=8) as resp:
                body = json.loads(resp.read().decode("utf-8") or "{}")
            data = body.get("data") if isinstance(body.get("data"), dict) else body
            gw_status = str(data.get("status", "")).strip().lower()
            if gw_status in ("paid", "verified", "success", "completed"):
                utr = str(data.get("utr") or data.get("upi_txn_id") or data.get("txn_id") or "")
                settle_upi_order(order, utr=utr, gateway_payment_id=utr or lookup_id)
            elif gw_status == "expired" and order.status == "Pending":
                order.status = "Expired"
                db.session.commit()
            elif gw_status in ("under_review", "review", "submitted") and order.status == "Pending":
                order.status = "UnderReview"
                db.session.commit()
            elif gw_status in ("failed", "rejected", "cancelled") and order.status == "Pending":
                order.status = "Failed"
                db.session.commit()
        except Exception:
            gateway_online = False

    if order.status == "Pending" and order.expires_at and now > order.expires_at:
        order.status = "Expired"
        db.session.commit()

    rem_secs = max(0, int((order.expires_at - now).total_seconds())) if order.expires_at else 0
    return {
        "order_ref": order.order_ref,
        "status": order.status,
        "receipt_no": order.receipt_no or "",
        "utr_number": order.utr_number or "",
        "payment_url": order.payment_url or "",
        "expires_in_seconds": rem_secs,
        "provider_mode": order.provider_mode,
        "gateway_online": gateway_online,
    }


def poll_upi_gateway_now(timeout: int = 12) -> dict:
    """Trigger immediate email reader poll on UPI Auto-Verify (POST /api/poll)."""
    if not Config.upi_gateway_live():
        return {"ok": False, "error": "UPI Auto-Verify gateway is not configured."}
    endpoint = f"{Config.UPI_GATEWAY_BASE_URL}/api/poll"
    try:
        req = urllib.request.Request(endpoint, data=b"{}", headers=_gateway_headers(), method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8") or "{}")
        return {"ok": resp.status in (200, 201, 202), "status": resp.status, "response": data}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200]}


def log_upi_webhook_event(
    *,
    school_id=None,
    order_ref: str = "",
    gateway_order_id: str = "",
    event_type: str = "",
    event_id: str = "",
    source_endpoint: str = "/webhooks/upi-gateway",
    signature_valid: bool = False,
    http_status: int = 200,
    processed_ok: bool = False,
    payload_text: str = "",
    error_message: str = "",
):
    """Persist webhook audit entry without ever breaking the webhook HTTP response."""
    try:
        entry = UPIWebhookLog(
            school_id=school_id,
            order_ref=str(order_ref or "")[:60],
            gateway_order_id=str(gateway_order_id or "")[:120],
            event_type=str(event_type or "")[:60],
            event_id=str(event_id or "")[:120],
            source_endpoint=str(source_endpoint or "/webhooks/upi-gateway")[:80],
            signature_valid=bool(signature_valid),
            http_status=int(http_status or 200),
            processed_ok=bool(processed_ok),
            payload_json=str(payload_text or "")[:8000],
            error_message=str(error_message or "")[:255],
        )
        db.session.add(entry)
        db.session.commit()
        return entry
    except Exception:
        db.session.rollback()
        return None
