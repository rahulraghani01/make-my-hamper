"""Formatting helpers for the admin dashboard and analytics templates."""
from decimal import Decimal, InvalidOperation

from django import template
from django.utils.html import format_html
from django.utils.safestring import mark_safe

register = template.Library()

ORDER_TONES = {"pending": "warning", "confirmed": "info", "processing": "violet", "shipped": "blue",
               "delivered": "good", "cancelled": "muted"}
PAYMENT_TONES = {"pending": "warning", "paid": "good", "failed": "critical", "refunded": "muted"}
STATUS_ICONS = {"pending": "fa-hourglass-half", "confirmed": "fa-circle-check", "processing": "fa-box-taped",
                "shipped": "fa-truck-fast", "delivered": "fa-house-circle-check", "cancelled": "fa-ban"}


def _group_indian(whole):
    """'1234567' -> '12,34,567'"""
    if len(whole) <= 3:
        return whole
    head, tail = whole[:-3], whole[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts + [tail])


@register.filter
def inr(value, decimals=0):
    """Rupees with Indian digit grouping: 1234567.5 -> ₹12,34,568"""
    try:
        amount = Decimal(str(value or 0))
    except (InvalidOperation, ValueError):
        return value
    decimals = int(decimals)
    text = f"{abs(amount):.{decimals}f}"
    whole, _, frac = text.partition(".")
    out = "₹" + _group_indian(whole) + (f".{frac}" if frac else "")
    return "-" + out if amount < 0 else out


@register.filter
def num(value):
    try:
        return _group_indian(str(int(value or 0)))
    except (TypeError, ValueError):
        return value


@register.filter
def percent_of(value, total):
    try:
        total = float(total)
        return round(float(value) / total * 100, 1) if total else 0
    except (TypeError, ValueError):
        return 0


@register.filter
def order_tone(status):
    return ORDER_TONES.get(status, "muted")


@register.filter
def payment_tone(status):
    return PAYMENT_TONES.get(status, "muted")


@register.filter
def status_icon(status):
    return STATUS_ICONS.get(status, "fa-circle")


@register.filter
def get_item(mapping, key):
    try:
        return mapping.get(key)
    except AttributeError:
        return None


@register.simple_tag
def delta(value, invert=False, suffix="vs previous"):
    """Change badge. invert=True when a rise is bad (e.g. cancellations)."""
    if value is None:
        return mark_safe('<span class="mmh-delta mmh-delta--flat" title="No data for the previous period">New</span>')
    if value == 0:
        return mark_safe('<span class="mmh-delta mmh-delta--flat"><i class="fa-solid fa-minus"></i>0%</span>')
    good = (value > 0) != bool(invert)
    arrow = "fa-arrow-up" if value > 0 else "fa-arrow-down"
    return format_html('<span class="mmh-delta mmh-delta--{}" title="{} {}"><i class="fa-solid {}"></i>{}%</span>',
                       "up" if good else "down", f"{value:+.1f}%", suffix, arrow, f"{abs(value):.1f}".rstrip("0").rstrip("."))
