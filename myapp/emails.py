"""Transactional emails: password reset, order confirmation, status updates and store alerts.

Every email is sent as plain text with a branded HTML alternative:
    templates/email-<name>.txt   - plain text part
    templates/email-<name>.html  - HTML part (extends email-base.html)

Sending never breaks the page that triggered it: failures are logged and reported as False.
Configure the mail server with the EMAIL_* settings (see settings.py).
"""
import io
import logging
import re
from functools import lru_cache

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


# --------------------------------------------------------------------------- inline images
# Images are embedded in the email itself (as small JPEG / PNG parts referenced with cid:), so they
# show in Gmail, Outlook and Apple Mail even when the email comes from a computer the reader's mail
# app can't reach, and even though the site stores photos as WebP (which Outlook can't display).
# Templates write src="mmh-inline:media/<file>" or src="mmh-inline:static/<path>".
INLINE_PREFIX = "mmh-inline:"
INLINE_RE = re.compile(r'src="' + re.escape(INLINE_PREFIX) + r'(media|static)/([^"]+)"')
EMAIL_THUMB_PX = 136  # shown at 68px; 2x for sharp phone screens


def inline_src(fieldfile=None, static_path=None):
    """The src to use in an email template for an uploaded image (or a static fallback)."""
    if fieldfile:
        return f"{INLINE_PREFIX}media/{fieldfile.name}"
    return f"{INLINE_PREFIX}static/{static_path}" if static_path else ""


@lru_cache(maxsize=256)
def _email_image(kind, name, box):
    """Loads an image and returns (bytes, subtype) sized for email, or None if it can't be read."""
    from PIL import Image, ImageOps

    try:
        if kind in ("static", "media-fallback"):
            from django.contrib.staticfiles import finders
            path = finders.find(name)
            if not path:
                return None
            with open(path, "rb") as fh:
                raw = fh.read()
        else:
            from django.core.files.storage import default_storage
            with default_storage.open(name, "rb") as fh:
                raw = fh.read()
        with Image.open(io.BytesIO(raw)) as img:
            img = ImageOps.exif_transpose(img)
            has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
            if has_alpha and kind != "static":
                # product photos: flatten onto white and send as JPEG (smaller, shows everywhere)
                rgba = img.convert("RGBA")
                flat = Image.new("RGB", rgba.size, (255, 255, 255))
                flat.paste(rgba, mask=rgba.getchannel("A"))
                img, has_alpha = flat, False
            img = ImageOps.fit(img.convert("RGBA" if has_alpha else "RGB"), (box, box), Image.LANCZOS) \
                if kind != "static" else img.convert("RGBA" if has_alpha else "RGB")
            if kind == "static":
                img.thumbnail((box, box), Image.LANCZOS)
            out = io.BytesIO()
            if has_alpha:
                img.save(out, "PNG", optimize=True)
                return out.getvalue(), "png"
            img.save(out, "JPEG", quality=85, optimize=True, progressive=True)
            return out.getvalue(), "jpeg"
    except Exception:
        logger.warning("Could not embed %s image %s in an email", kind, name)
        return None


def _embed_images(html):
    """Swaps mmh-inline: image sources for cid: references. Returns (html, [(cid, bytes, subtype)]).
    An image that can't be loaded is dropped (the email still reads fine without it)."""
    parts, cids = [], {}

    def swap(match):
        kind, name = match.group(1), match.group(2)
        key = (kind, name)
        if key not in cids:
            loaded = _email_image(kind, name, 128 if kind == "static" else EMAIL_THUMB_PX)
            if loaded is None and kind == "media":  # photo missing: show the placeholder hamper instead
                loaded = _email_image("media-fallback", "assets/img/hampers/placeholder-hamper.jpg", EMAIL_THUMB_PX)
            if loaded is None:
                cids[key] = None
            else:
                cid = f"img{len(parts) + 1}.mmh"
                parts.append((cid, *loaded))
                cids[key] = cid
        return f'src="cid:{cids[key]}"' if cids[key] else 'src="" data-missing="1"'

    html = INLINE_RE.sub(swap, html)
    # drop images that failed to load rather than showing a broken-image box
    html = re.sub(r'<img[^>]*data-missing="1"[^>]*>', "", html)
    return html, parts


class InlineImageEmail(EmailMultiAlternatives):
    """HTML email whose images travel inside the message (multipart/related)."""

    def __init__(self, *args, inline_images=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.inline_images = list(inline_images)

    def _add_bodies(self, msg):
        msg = super()._add_bodies(msg)
        html_part = msg.get_body(preferencelist=("html",)) if self.inline_images else None
        for cid, data, subtype in self.inline_images:
            html_part.add_related(data, maintype="image", subtype=subtype, cid=f"<{cid}>",
                                  disposition="inline", filename=f"{cid.split('.')[0]}.{'jpg' if subtype == 'jpeg' else subtype}")
        return msg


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
        "public_url": settings.PUBLIC_SITE_URL or base,
        "logo_src": inline_src(static_path="assets/img/hampers/tag-name-only-blush-dark.png"),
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
        html, images = _embed_images(render_to_string(f"{template}.html", context))
        message = InlineImageEmail(f"{subject} | {settings.STORE_NAME}", text, settings.DEFAULT_FROM_EMAIL,
                                   recipients, reply_to=[r for r in (reply_to or []) if r] or None,
                                   inline_images=images)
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
    public = settings.PUBLIC_SITE_URL or base  # product links work for anyone, on any device
    items = list(order.items.select_related("product", "custom_hamper__container").prefetch_related("product__images"))
    placeholder = "assets/img/hampers/placeholder-hamper.jpg"
    for item in items:
        if item.product:
            primary = item.product.primary_image
            item.image = inline_src(primary.image if primary else None, placeholder)
        elif item.custom_hamper and item.custom_hamper.container_id:
            item.image = inline_src(item.custom_hamper.container.image or None, placeholder)
        else:
            item.image = inline_src(static_path=placeholder)
        item.link = absolute(item.product.url, public) if item.product and item.product.is_active else ""
    headline, message = STATUS_MESSAGES.get(order.status, (f"Order {order.get_status_display()}", ""))
    current = TRACKER_STEPS.index(order.status) if order.status in TRACKER_STEPS else 0  # pending -> placed
    return {
        "order": order,
        "items": items,
        "first_name": (order.customer_name or "").split(" ")[0],
        # the key unlocks the order for guests (and signed-out customers) who open the email link
        "order_url": f"{base}/orders/{order.order_number}?key={order.access_key}" if base else "",
        "shop_url": f"{public}/shop" if public else "",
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


REFUND_EMAILS = {
    "requested": ("We've received your request",
                  "Thank you for letting us know. Our team will review your request and photos and reply within 1 business day."),
    "processing": ("Your refund is on its way",
                   "We've started a refund for your order. It goes back to your original payment method."),
    "refunded": ("Your refund is complete", "We've refunded your order."),
    "rejected": ("About your refund request",
                 "We've reviewed your request, but we're unable to approve a refund this time."),
}


def send_refund_update(refund, request=None):
    """Tells the customer a refund request was received, approved, completed or not approved."""
    if refund.status not in REFUND_EMAILS:
        return False
    order = refund.order
    context = _order_context(order, request)
    headline, message = REFUND_EMAILS[refund.status]
    if refund.kind == "cancellation":
        headline, message = {
            "requested": ("We've received your cancellation request",
                          "Your order is on hold while our team reviews your request. We'll reply within 1 business day."),
            "rejected": ("About your cancellation request",
                         "We've reviewed your request, but we're unable to cancel this order - it will continue as normal."),
        }.get(refund.status, (headline, message))
        if refund.status in ("processing", "refunded"):
            headline, message = (("Your order is cancelled and refunded", "We've cancelled your order and refunded you.")
                                 if refund.status == "refunded" else
                                 ("Your order is cancelled - refund on its way",
                                  "We've cancelled your order and started your refund to your original payment method."))
    if refund.status == "refunded" and refund.method == "manual":
        message = "We've sent your refund by UPI / bank transfer."
    timing = ""
    if refund.status in ("processing", "refunded") and refund.method == "razorpay":
        timing = ("Banks usually take 5-7 business days to show a refund on your statement (UPI is often faster). "
                  "If you don't see it after 7 business days, reply to this email and we'll help.")
    return send_templated_email(f"{headline} - order {order.order_number}", "email-refund-update", {
        **context, "refund": refund, "headline": headline, "message": message, "timing": timing,
        "preheader": f"{headline}." + (f" Amount: Rs. {refund.amount:,.2f}." if refund.status in ("processing", "refunded") else ""),
    }, [order.customer_email], request, reply_to=[settings.STORE_CONTACT.get("email")])


def send_refund_alert(refund, title, request=None):
    """Store alert: a new refund request, or a refund the store must finish by hand."""
    if not settings.ORDER_NOTIFICATION_EMAIL:
        logger.warning("%s: order %s (refund %s)", title, refund.order.order_number, refund.pk)
        return False
    base = site_url(request)
    return send_templated_email(f"[Store alert] {title} - {refund.order.order_number}", "email-refund-store-alert", {
        "order": refund.order, "refund": refund, "title": title, "preheader": title,
        "admin_url": f"{base}/{settings.ADMIN_URL}/myapp/refund/{refund.pk}/change/" if base else "",
    }, [settings.ORDER_NOTIFICATION_EMAIL], request, reply_to=[refund.order.customer_email])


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
