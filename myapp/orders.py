"""Order state changes shared by the storefront, the payment webhook, the admin and management commands.

Every function runs inside a transaction and locks the order row, so the browser callback and
the Razorpay webhook can arrive at the same time without double-confirming or double-restocking.
"""
import logging
from datetime import timedelta

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from .emails import send_order_confirmation, send_order_status_update
from .models import Order, Payment, Product

logger = logging.getLogger(__name__)


def restock(order):
    from .builder import restock as restock_custom_hamper
    for item in order.items.select_related("custom_hamper"):
        if item.product_id:
            Product.objects.filter(id=item.product_id).update(stock_quantity=F("stock_quantity") + item.quantity)
        elif item.custom_hamper_id:
            restock_custom_hamper(item.custom_hamper)


def cancel_order(order_id, reason="Order cancelled", notify=True, request=None, only_if_unpaid_pending=False,
                 refund=False):
    """Cancels an order, returns its stock and closes open payment attempts.

    Returns the order, or None when it does not exist, is already cancelled, or (with
    only_if_unpaid_pending) was paid or moved on in the meantime.
    """
    with transaction.atomic():
        order = Order.objects.select_for_update().filter(pk=order_id).first()
        if order is None or order.status == "cancelled":
            return None
        if only_if_unpaid_pending and (order.payment_status == "paid" or order.status != "pending"):
            return None
        restock(order)
        from .coupons import release
        release(order)  # the coupon use is given back
        order.status = "cancelled"
        order.save(update_fields=["status", "updated_at"])
        order.payments.filter(status="created").update(status="failed", failure_reason=reason[:255])
        if notify:
            transaction.on_commit(lambda: send_order_status_update(order, request))
        if refund and order.payment_status in ("paid", "partially_refunded"):
            # only when asked: refunds are normally a store decision (see the admin refund page)
            from .refunds import refund_cancelled_order
            transaction.on_commit(lambda: refund_cancelled_order(order, request))
    return order


def mark_order_paid(gateway_order_id, gateway_payment_id, amount_paise=None, request=None):
    """Records a successful online payment. Idempotent.

    Returns (order, newly_paid). order is None when no payment matches gateway_order_id.
    """
    with transaction.atomic():
        payment = Payment.objects.select_for_update().filter(gateway_order_id=gateway_order_id).first()
        if payment is None:
            return None, False
        order = Order.objects.select_for_update().get(pk=payment.order_id)
        expected_paise = int(order.grand_total * 100)
        if amount_paise is not None and int(amount_paise) != expected_paise:
            logger.error("Amount mismatch for %s: paid %s paise, expected %s", order.order_number,
                         amount_paise, expected_paise)
            return order, False
        if payment.status != "success":
            payment.status = "success"
            payment.gateway_payment_id = gateway_payment_id or payment.gateway_payment_id
            payment.failure_reason = ""
            payment.save()
        if order.payment_status in Order.PAID_STATES:
            return order, False
        order.payment_status = "paid"
        if order.status == "cancelled":
            # paid after the order was cancelled (e.g. it timed out): refund it automatically;
            # if that fails, the store is alerted to refund it by hand
            order.save(update_fields=["payment_status", "updated_at"])
            from .refunds import refund_cancelled_order
            transaction.on_commit(lambda: refund_cancelled_order(order, request))
            return order, False
        if order.status == "pending":
            order.status = "confirmed"
        fields = ["payment_status", "status", "updated_at"]
        if order.payment_method == "cod":
            # Paid online after switching to Cash on Delivery: the courier must not collect cash.
            logger.warning("Order %s was switched to COD but has now been paid online", order.order_number)
            order.payment_method = "online"
            fields.append("payment_method")
            order.payments.filter(method="cod", status="created").update(
                status="failed", failure_reason="Paid online instead")
        order.save(update_fields=fields)
        transaction.on_commit(lambda: send_order_confirmation(order, request))
    return order, True


def mark_payment_failed(gateway_order_id, gateway_payment_id="", reason=""):
    """Records a failed attempt. A later success on the same gateway order still confirms it."""
    with transaction.atomic():
        payment = Payment.objects.select_for_update().filter(gateway_order_id=gateway_order_id).first()
        if payment is None:
            return None
        order = Order.objects.select_for_update().get(pk=payment.order_id)
        if payment.status == "success" or order.payment_status == "paid":
            return order
        payment.status = "failed"
        payment.gateway_payment_id = gateway_payment_id or payment.gateway_payment_id
        payment.failure_reason = (reason or "Payment failed")[:255]
        payment.save()
        if order.status != "cancelled":
            order.payment_status = "failed"
            order.save(update_fields=["payment_status", "updated_at"])
    return order


def _paid_at_gateway(order_id):
    """Asks Razorpay whether any attempt on this order was captured (covers a missed webhook).
    Returns True when the order was paid and has now been confirmed."""
    import base64
    import json
    import urllib.request

    from django.conf import settings
    if not (settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET):
        return False
    auth = base64.b64encode(f"{settings.RAZORPAY_KEY_ID}:{settings.RAZORPAY_KEY_SECRET}".encode()).decode()
    ids = Payment.objects.filter(order_id=order_id, gateway="razorpay").exclude(gateway_order_id="") \
        .values_list("gateway_order_id", flat=True)
    for gateway_order_id in ids:
        try:
            req = urllib.request.Request(f"https://api.razorpay.com/v1/orders/{gateway_order_id}/payments",
                                         headers={"Authorization": f"Basic {auth}"})
            with urllib.request.urlopen(req, timeout=10) as response:
                items = json.load(response).get("items", [])
        except Exception:  # network trouble: don't cancel on a guess
            logger.warning("Could not check Razorpay for order id %s; skipping release", order_id)
            return True
        for item in items:
            if item.get("status") == "captured":
                order, _ = mark_order_paid(gateway_order_id, item.get("id"), item.get("amount"))
                if order is not None and order.payment_status == "paid":
                    return True
    return False


def release_unpaid_orders(minutes):
    """Cancels online orders still unpaid after `minutes` and puts their stock back."""
    cutoff = timezone.now() - timedelta(minutes=minutes)
    stale = Order.objects.filter(payment_method="online", payment_status__in=("pending", "failed"),
                                 status="pending", created_at__lt=cutoff).values_list("pk", flat=True)
    released = []
    for order_id in list(stale):
        if _paid_at_gateway(order_id):
            continue  # money arrived without a callback/webhook - now recorded as paid
        order = cancel_order(order_id, reason="Payment not completed in time", only_if_unpaid_pending=True)
        if order is not None:
            released.append(order.order_number)
    return released


def set_order_status(order_id, new_status, request=None, allow_reopen=False):
    """Moves an order to `new_status` and emails the customer (admin quick actions and bulk actions).

    Cancelling goes through cancel_order so stock is returned. Re-opening a cancelled order is refused
    unless allow_reopen, because its stock was already returned. Returns (order, changed, error).
    """
    if new_status not in dict(Order.STATUS_CHOICES):
        return None, False, "Unknown status."
    if new_status == "cancelled":
        order = cancel_order(order_id, reason="Cancelled by store", request=request)
        if order is None:
            return Order.objects.filter(pk=order_id).first(), False, None
        return order, True, None
    with transaction.atomic():
        order = Order.objects.select_for_update().filter(pk=order_id).first()
        if order is None:
            return None, False, "Order not found."
        if order.status == new_status:
            return order, False, None
        if order.status == "cancelled" and not allow_reopen:
            return order, False, (f"{order.order_number} is cancelled - re-open it from the order page "
                                  "(its stock was already returned).")
        order.status = new_status
        order.save(update_fields=["status", "updated_at"])
        transaction.on_commit(lambda: send_order_status_update(order, request))
    return order, True, None


def mark_cod_collected(order_id):
    """Records the cash collected for a Cash-on-Delivery order. Returns (order, changed)."""
    with transaction.atomic():
        order = Order.objects.select_for_update().filter(pk=order_id).first()
        if order is None or order.payment_method != "cod" or order.status == "cancelled" \
                or order.payment_status in ("paid", "refunded"):
            return order, False
        order.payment_status = "paid"
        order.save(update_fields=["payment_status", "updated_at"])
        Payment.objects.create(order=order, method="cod", gateway="cash", amount=order.grand_total, status="success")
    return order, True
