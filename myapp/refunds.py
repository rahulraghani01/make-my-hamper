"""Refunds: automatic refunds for cancelled prepaid orders, refunds issued from the admin, and
customer problem reports.

Money is never refunded twice: the order row is locked while the refundable amount is worked out,
and a refund counts against it (status "processing") *before* Razorpay is called.
"""
import base64
import json
import logging
import urllib.error
import urllib.request
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import Order, Payment, Refund

logger = logging.getLogger(__name__)


class RefundError(Exception):
    """A refund could not be issued; the message is safe to show to store staff."""


def _paise(amount):
    return int((Decimal(amount) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _gateway_payment(order):
    return order.payments.filter(method="online", status="success").exclude(gateway_payment_id="").first()


def default_method(order):
    """Online payments go back through Razorpay; cash payments are refunded by UPI / bank transfer."""
    return "razorpay" if order.payment_method == "online" and _gateway_payment(order) else "manual"


def _razorpay_refund(payment_id, amount, refund):
    if not (settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET):
        raise RefundError("Online payments are not configured, so Razorpay refunds are unavailable. "
                          "Refund manually by UPI / bank transfer instead.")
    auth = base64.b64encode(f"{settings.RAZORPAY_KEY_ID}:{settings.RAZORPAY_KEY_SECRET}".encode()).decode()
    # receipts must be unique across the whole Razorpay account (every database starts refund ids at 1),
    # so include the order number, which is unique to this store
    payload = {"amount": _paise(amount), "speed": "normal", "receipt": f"{refund.order.order_number}-R{refund.pk}"[:40],
               "notes": {"order": refund.order.order_number, "refund": str(refund.pk)}}
    req = urllib.request.Request(f"https://api.razorpay.com/v1/payments/{payment_id}/refund",
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": f"Basic {auth}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode()).get("error", {}).get("description", "")
        except Exception:
            detail = ""
        if exc.code == 401:
            raise RefundError("Razorpay rejected the API keys.") from exc
        raise RefundError(detail or f"Razorpay returned an error (HTTP {exc.code}).") from exc
    except (OSError, ValueError) as exc:  # URLError, timeouts, connection resets, bad JSON
        raise RefundError("Could not reach Razorpay. Please try again in a moment.") from exc


def _sync_payment_status(order):
    """paid -> partially_refunded -> refunded, from the refunds that went through."""
    if order.payment_status not in Order.PAID_STATES:
        return
    refunded = order.refunded_amount
    new = "refunded" if refunded >= order.paid_amount else "partially_refunded" if refunded > 0 else "paid"
    if new != order.payment_status:
        order.payment_status = new
        order.save(update_fields=["payment_status", "updated_at"])


def issue_refund(order_id, amount, *, reason="other", kind="store", method=None, refund=None,
                 reference="", store_note="", request=None, notify=True):
    """Refunds `amount` on an order. Returns the Refund (status processing / refunded).

    `refund` - an existing customer request being approved (otherwise a new record is made).
    `method` - "razorpay" or "manual"; defaults to how the customer paid.
    Raises RefundError with a staff-friendly message when the refund is not possible.
    """
    try:
        amount = Decimal(str(amount)).quantize(Decimal("0.01"))
    except Exception:
        raise RefundError("Enter a valid amount.")
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_id)
        if order.payment_status not in Order.PAID_STATES:
            raise RefundError("This order has not been paid, so there is nothing to refund.")
        if amount <= 0:
            raise RefundError("The refund amount must be more than zero.")
        if amount > order.refundable_amount:
            raise RefundError(f"You can refund at most Rs {order.refundable_amount:,.2f} on this order.")
        method = method or default_method(order)
        payment = _gateway_payment(order) if method == "razorpay" else None
        if method == "razorpay" and payment is None:
            raise RefundError("No captured Razorpay payment was found for this order. Refund manually instead.")
        if method == "manual" and not reference:
            raise RefundError("Enter the UPI / bank transfer reference for a manual refund.")
        if refund is None:
            refund = Refund(order=order, kind=kind, reason=reason)
        elif refund.status not in ("requested", "failed"):
            raise RefundError("This refund has already been dealt with.")
        refund.payment, refund.amount, refund.method = payment, amount, method
        refund.store_note = store_note or refund.store_note
        refund.failure_reason = ""
        if method == "manual":
            refund.status, refund.reference, refund.processed_at = "refunded", reference, timezone.now()
            refund.save()
            _sync_payment_status(order)
        else:
            refund.status = "processing"  # reserves the amount before Razorpay is called
            refund.save()

    if method == "razorpay":
        try:
            result = _razorpay_refund(payment.gateway_payment_id, amount, refund)
        except RefundError as exc:
            refund.status, refund.failure_reason = "failed", str(exc)[:255]
            refund.save(update_fields=["status", "failure_reason"])
            logger.error("Refund %s for %s failed: %s", refund.pk, order.order_number, exc)
            raise
        with transaction.atomic():
            order = Order.objects.select_for_update().get(pk=order_id)
            refund.gateway_refund_id = str(result.get("id") or "")
            if result.get("status") == "processed":
                refund.status, refund.processed_at = "refunded", timezone.now()
            refund.save(update_fields=["gateway_refund_id", "status", "processed_at"])
            _sync_payment_status(order)

    refund.order = Order.objects.get(pk=order_id)
    if notify:
        from .emails import send_refund_update
        transaction.on_commit(lambda: send_refund_update(refund, request))
    return refund


def refund_cancelled_order(order, request=None):
    """Full refund when a prepaid order is cancelled before packing. Never raises: on failure the
    refund is left as "failed" for the store to retry, and the store is alerted."""
    order.refresh_from_db()
    if order.payment_status not in ("paid", "partially_refunded") or order.refundable_amount <= 0:
        return None
    reason = "cancelled"
    try:
        return issue_refund(order.pk, order.refundable_amount, reason=reason, kind="cancellation", request=request)
    except RefundError as exc:
        refund = order.refunds.filter(kind="cancellation", status="failed").first()
        if refund is None:
            # cash orders (or no gateway payment): the store refunds by hand
            refund = Refund.objects.create(order=order, kind="cancellation", reason=reason, status="failed",
                                           amount=order.refundable_amount, method=default_method(order),
                                           failure_reason=str(exc)[:255])
        from .emails import send_refund_alert
        send_refund_alert(refund, "A cancelled order needs a refund", request)
        return refund


def reject_request(refund, note, request=None):
    if refund.status != "requested":
        raise RefundError("This request has already been dealt with.")
    refund.status, refund.store_note, refund.processed_at = "rejected", note[:300], timezone.now()
    refund.save(update_fields=["status", "store_note", "processed_at"])
    from .emails import send_refund_update
    send_refund_update(refund, request)
    return refund


def _razorpay_get(path):
    auth = base64.b64encode(f"{settings.RAZORPAY_KEY_ID}:{settings.RAZORPAY_KEY_SECRET}".encode()).decode()
    req = urllib.request.Request(f"https://api.razorpay.com/v1/{path}", headers={"Authorization": f"Basic {auth}"})
    with urllib.request.urlopen(req, timeout=15) as response:
        return json.loads(response.read().decode())


def sync_processing_refunds(limit=20):
    """Asks Razorpay about refunds still marked "processing" - a safety net for when the webhook
    is not set up or a webhook delivery was missed. Returns how many were updated."""
    if not (settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET):
        return 0
    updated = 0
    for refund in Refund.objects.filter(status="processing").exclude(gateway_refund_id="")[:limit]:
        try:
            data = _razorpay_get(f"refunds/{refund.gateway_refund_id}")
        except Exception as exc:  # network / auth problems: try again next time
            logger.warning("Could not check refund %s: %s", refund.gateway_refund_id, exc)
            continue
        status = data.get("status")
        if status == "processed":
            apply_gateway_event("refund.processed", {"id": refund.gateway_refund_id})
            updated += 1
        elif status == "failed":
            apply_gateway_event("refund.failed", {"id": refund.gateway_refund_id})
            updated += 1
    return updated


def apply_gateway_event(event, entity):
    """Razorpay webhook: refund.processed / refund.failed. Returns the refund or None."""
    refund = Refund.objects.filter(gateway_refund_id=str(entity.get("id") or "")).first() if entity.get("id") else None
    if refund is None:
        return None
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=refund.order_id)
        refund = Refund.objects.select_for_update().get(pk=refund.pk)
        if event == "refund.processed" and refund.status != "refunded":
            refund.status, refund.processed_at = "refunded", timezone.now()
            refund.save(update_fields=["status", "processed_at"])
            _sync_payment_status(order)
        elif event == "refund.failed" and refund.status == "processing":
            refund.status, refund.failure_reason = "failed", "Razorpay could not complete the refund"
            refund.save(update_fields=["status", "failure_reason"])
            _sync_payment_status(order)
            from .emails import send_refund_alert
            transaction.on_commit(lambda: send_refund_alert(refund, "A Razorpay refund failed"))
    return refund
