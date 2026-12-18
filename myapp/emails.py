"""Transactional emails: password reset, order confirmation, status updates and store alerts.

Every email is sent as plain text with a branded HTML alternative:
    templates/email-<name>.txt   - plain text part
    templates/email-<name>.html  - HTML part (extends email-base.html)

Sending never breaks the page that triggered it: failures are logged and reported as False.
Configure the mail server with the EMAIL_* settings (see settings.py).
"""
import logging

from django.conf import settings
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils import timezone

logger = logging.getLogger(__name__)

# What the customer is told at each order status (used by the text and HTML emails).
STATUS_MESSAGES = {
    "pending": ("We've received your order", "Your order is waiting for payment confirmation."),
    "confirmed": ("Your order is confirmed", "Thank you! We've confirmed your order and will start preparing it shortly."),
    "processing": ("We're preparing your hamper", "Our team is hand-packing and gift-wrapping your order with care."),
    "shipped": ("Your hamper is on its way", "Your order has been shipped and will reach you soon."),
    "delivered": ("Your hamper has been delivered", "We hope it made someone smile! Thank you for gifting with us."),
    "cancelled": ("Your order has been cancelled", "Your order has been cancelled. If you didn't expect this, please get in touch."),
}
# progress shown in customer emails; "placed" is always done once the order exists
TRACKER_STEPS = ["placed", "confirmed", "processing", "shipped", "delivered"]


class CustomerTokenGenerator(PasswordResetTokenGenerator):
    """Reset tokens for the store's own User model.

    The hash includes the password hash, so a token stops working as soon as the
    password changes (single use), and it expires after PASSWORD_RESET_TIMEOUT.
    """

    def _make_hash_value(self, user, timestamp):
        return f"{user.pk}{user.password}{user.email}{user.is_active}{timestamp}"


password_reset_token = CustomerTokenGenerator()


def site_url(request=None):
    if settings.SITE_URL:
        return settings.SITE_URL
    if request is not None:
        return request.build_absolute_uri("/").rstrip("/")
    return ""


def absolute(url, base):
    """Email clients need absolute image/link URLs."""
    if not url or url.startswith(("http://", "https://")):
        return url or ""
    return f"{base}{url}" if base else ""


def send_templated_email(subject, template, context, recipients, request=None, reply_to=None):
    """Renders templates/<template>.txt and .html and sends them as one multipart email.

    Each call sends ONE email to `recipients` only - customer emails and store alerts are always
    separate messages, so a customer never sees the store's copy (or other recipients' addresses).
    """
    recipients = [r for r in recipients if r]
    if not recipients:
        return False
    base = site_url(request)
    context = {
        "store_name": settings.STORE_NAME,
        "store_tagline": settings.STORE_TAGLINE,
        "store_contact": settings.STORE_CONTACT,
        "store_social": {k: v for k, v in settings.STORE_SOCIAL.items() if v},
        "site_url": base,
        "year": timezone.localdate().year,
        "subject": subject,
        **context,
    }
    try:
        text = render_to_string(f"{template}.txt", context)
        html = render_to_string(f"{template}.html", context)
        message = EmailMultiAlternatives(f"{subject} | {settings.STORE_NAME}", text, settings.DEFAULT_FROM_EMAIL,
                                         recipients, reply_to=[r for r in (reply_to or []) if r] or None)
        message.attach_alternative(html, "text/html")
        message.send()
    except Exception:  # SMTP/network/template errors must not break checkout or sign-in
        logger.exception("Could not send email '%s' to %s", subject, recipients)
        return False
    return True


def send_password_reset_email(user, reset_url, request=None):
    return send_templated_email("Reset your password", "email-password-reset", {
        "user": user, "reset_url": reset_url,
        "valid_minutes": settings.PASSWORD_RESET_TIMEOUT // 60,
        "preheader": "Use this link to set a new password for your account.",
    }, [user.email], request)


def _order_context(order, request=None):
    base = site_url(request)
    items = list(order.items.select_related("product", "custom_hamper__container").prefetch_related("product__images"))
    for item in items:
        item.image = absolute(item.product.image_url, base) if item.product else (
            absolute(item.custom_hamper.container.image_url, base) if item.custom_hamper else "")
        item.link = absolute(item.product.url, base) if item.product else ""
    headline, message = STATUS_MESSAGES.get(order.status, (f"Order {order.get_status_display()}", ""))
    current = TRACKER_STEPS.index(order.status) if order.status in TRACKER_STEPS else 0  # pending -> placed
    return {
        "order": order,
        "items": items,
        "first_name": (order.customer_name or "").split(" ")[0],
        # the key unlocks the order for guests (and signed-out customers) who open the email link
        "order_url": f"{base}/orders/{order.order_number}?key={order.access_key}" if base else "",
        "shop_url": f"{base}/shop" if base else "",
        "headline": headline,
        "status_message": message,
        "tracker": [{"label": "Placed" if s == "placed" else dict(order.STATUS_CHOICES)[s],
                     "done": i <= current, "current": i == current} for i, s in enumerate(TRACKER_STEPS)],
        "current_stage": "Order placed" if current == 0 else dict(order.STATUS_CHOICES)[TRACKER_STEPS[current]],
        # tracking page for when the private link is not at hand (order number + email/phone)
        "track_page_url": f"{base}/track-order?order={order.order_number}" if base else "",
    }


def send_order_confirmation(order, request=None):
    """Confirmation to the customer plus a new-order alert to the store."""
    context = _order_context(order, request)
    # 1) customer: order confirmation only (no admin links); replies go to the store
    sent = send_templated_email(f"Your order {order.order_number} has been placed!", "email-order-confirmation", {
        **context, "preheader": f"Congratulations! Current status: {context['current_stage']}. Total Rs. {order.grand_total:,.2f}.",
    }, [order.customer_email], request, reply_to=[settings.STORE_CONTACT.get("email")])
    # 2) store owner: separate alert with the admin link; replying goes straight to the customer
    if settings.ORDER_NOTIFICATION_EMAIL:
        base = site_url(request)
        send_templated_email(f"[Store alert] New order {order.order_number} - {order.customer_name}",
                             "email-new-order-alert", {
            **context, "admin_url": f"{base}/{settings.ADMIN_URL}/myapp/order/{order.pk}/change/" if base else "",
            "preheader": f"{order.customer_name} - Rs. {order.grand_total:,.2f} - {order.get_payment_method_display()}",
        }, [settings.ORDER_NOTIFICATION_EMAIL], request, reply_to=[order.customer_email])
    return sent


def send_order_status_update(order, request=None):
    context = _order_context(order, request)
    return send_templated_email(f"Order {order.order_number}: {order.get_status_display()}", "email-order-status", {
        **context, "preheader": context["status_message"],
    }, [order.customer_email], request, reply_to=[settings.STORE_CONTACT.get("email")])


def send_paid_after_cancel_alert(order):
    """A payment arrived for an order that was already cancelled - the store must refund it."""
    if not settings.ORDER_NOTIFICATION_EMAIL:
        logger.warning("Payment received for cancelled order %s - refund required", order.order_number)
        return False
    return send_templated_email(f"Refund needed: payment received for cancelled order {order.order_number}",
                                "email-refund-alert", {"order": order, "preheader": "Action needed: refund a payment."},
                                [settings.ORDER_NOTIFICATION_EMAIL])


def send_contact_alert(enquiry, request=None):
    if not settings.ORDER_NOTIFICATION_EMAIL:
        return False
    return send_templated_email(f"New enquiry: {enquiry.subject}", "email-contact-alert", {
        "enquiry": enquiry, "preheader": f"From {enquiry.name} ({enquiry.email})",
        "admin_url": f"{site_url(request)}/{settings.ADMIN_URL}/myapp/contactenquiry/{enquiry.pk}/change/" if site_url(request) else "",
    }, [settings.ORDER_NOTIFICATION_EMAIL], request)


OTP_COPY = {
    "signup": {"title": "Verify your email", "intro": "Welcome to {store}! Enter this code to finish creating your account.",
               "subject": "{code} is your verification code"},
    "login": {"title": "Your sign-in code", "intro": "Use this code to sign in to your {store} account.",
              "subject": "{code} is your sign-in code"},
}


def send_otp_email(email, name, code, purpose, valid_minutes, request=None):
    copy = OTP_COPY[purpose]
    return send_templated_email(copy["subject"].format(code=code), "email-otp", {
        "name": (name or "").split(" ")[0], "code": code, "digits": list(code), "purpose": purpose,
        "title": copy["title"], "intro": copy["intro"].format(store=settings.STORE_NAME),
        "valid_minutes": valid_minutes,
        "preheader": f"{code} is your code. It expires in {valid_minutes} minutes - never share it with anyone.",
    }, [email], request)


def send_newsletter_confirm(email, confirm_url, request=None):
    return send_templated_email("Confirm your subscription", "email-newsletter-confirm", {
        "confirm_url": confirm_url,
        "preheader": "One tap to start receiving new collections and gifting ideas.",
    }, [email], request)
