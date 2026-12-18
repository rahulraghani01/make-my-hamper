"""Coupons: checking a code, working out the discount and recording its use.

A coupon is kept in the session once applied (cart or checkout) and checked again, with the
coupon row locked, when the order is placed - so limits hold even with two orders at once.
"""
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Q
from django.utils import timezone

from .models import Coupon, CouponRedemption, Order

SESSION_KEY = "coupon_code"
ZERO = Decimal("0")


def normalize(code):
    return "".join(str(code or "").split()).upper()[:30]


class Result:
    """Outcome of checking a coupon against a cart."""

    def __init__(self, coupon=None, discount=ZERO, free_shipping=False, error="", shortfall=ZERO):
        self.coupon, self.discount, self.free_shipping = coupon, discount, free_shipping
        self.error, self.shortfall = error, shortfall

    @property
    def ok(self):
        return self.coupon is not None and not self.error


def _uses(coupon, user=None, email=""):
    qs = CouponRedemption.objects.filter(coupon=coupon)
    if user is None and not email:
        return qs.count()
    who = Q()
    if user is not None:
        who |= Q(user=user)
    if email:
        who |= Q(email__iexact=email)
    return qs.filter(who).count()


def _has_ordered(user, email):
    qs = Order.objects.exclude(status="cancelled")
    who = Q()
    if user is not None:
        who |= Q(user=user)
    if email:
        who |= Q(customer_email__iexact=email)
    return bool(who) and qs.filter(who).exists()


def check(coupon, items_total, shipping, user=None, email=""):
    """Is `coupon` usable for a cart worth `items_total` (after product discounts, before delivery)?

    `email` is only known for guests once they fill in checkout; per-customer and first-order rules
    are checked against it then. Returns a Result.
    """
    if coupon is None or not coupon.is_active:
        return Result(error="This coupon code isn't valid.")
    now = timezone.now()
    if coupon.valid_from and coupon.valid_from > now:
        return Result(error="This coupon isn't active yet.")
    if coupon.valid_until and coupon.valid_until <= now:
        return Result(error="This coupon has expired.")
    assigned = coupon.customers.exists()
    if assigned and (user is None or not coupon.customers.filter(pk=user.pk).exists()):
        return Result(error="This coupon isn't available for your account." if user
                      else "Please sign in to use this coupon - it's linked to a customer account.")
    if coupon.usage_limit is not None and _uses(coupon) >= coupon.usage_limit:
        return Result(error="This coupon has been fully used.")
    if (user is not None or email) and _uses(coupon, user, email) >= coupon.per_customer_limit:
        return Result(error="You've already used this coupon.")
    if coupon.first_order_only and _has_ordered(user, email):
        return Result(error="This coupon is only for your first order.")
    if items_total < coupon.min_order_amount:
        short = coupon.min_order_amount - items_total
        return Result(coupon=coupon, shortfall=short,
                      error=f"Add ₹{short:,.0f} more to use this coupon (minimum order ₹{coupon.min_order_amount:,.0f}).")

    if coupon.discount_type == "free_shipping":
        if not shipping:
            return Result(coupon=coupon, error="Delivery is already free on this order.")
        return Result(coupon=coupon, free_shipping=True, discount=Decimal(shipping))
    if coupon.discount_type == "percent":
        discount = (items_total * coupon.value / Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        if coupon.max_discount is not None:
            discount = min(discount, coupon.max_discount)
    else:
        discount = coupon.value
    discount = min(discount, items_total)  # never below zero
    return Result(coupon=coupon, discount=discount)


def find(code, lock=False):
    code = normalize(code)
    if not code:
        return None
    qs = Coupon.objects.select_for_update() if lock else Coupon.objects
    return qs.filter(code=code).first()


def apply_to_summary(summary, coupon_code, user=None, email=""):
    """Adds the coupon to a cart summary (from utils.cart_summary) and updates its totals."""
    summary["coupon"] = None
    summary["coupon_code"] = normalize(coupon_code)
    summary["coupon_discount"] = ZERO
    summary["coupon_error"] = ""
    if not summary["coupon_code"] or not summary.get("items"):
        return summary
    result = check(find(summary["coupon_code"]), summary["total"], summary["shipping"], user, email)
    if not result.ok:
        summary["coupon_error"] = result.error
        return summary
    summary["coupon"] = result.coupon
    summary["coupon_discount"] = result.discount
    summary["grand_total"] = summary["total"] + summary["shipping"] - result.discount
    return summary


def available_for(user, items_total=ZERO, shipping=ZERO):
    """Coupons to suggest in the cart: public ones plus personal ones for this customer.
    Each gets .usable / .hint so the list can show which apply right now."""
    now = timezone.now()
    qs = Coupon.objects.filter(is_active=True, valid_from__lte=now).filter(
        Q(valid_until__isnull=True) | Q(valid_until__gt=now))
    personal = qs.filter(customers=user) if user is not None else Coupon.objects.none()
    public = qs.filter(is_public=True, customers__isnull=True)
    coupons = list(personal.distinct()) + [c for c in public.distinct() if c not in personal]
    out = []
    for coupon in coupons[:12]:
        result = check(coupon, items_total, shipping, user)
        if result.ok or result.shortfall or result.error.startswith("Delivery is already free"):
            coupon.usable = result.ok
            coupon.hint = "" if result.ok else result.error
            coupon.saving = result.discount
            coupon.personal = user is not None and coupon in personal
            out.append(coupon)
    out.sort(key=lambda c: (not c.usable, -c.saving))
    return out


def record(order, coupon, discount, user, email):
    CouponRedemption.objects.create(coupon=coupon, order=order, user=user, email=email, discount=discount)


def release(order):
    """Gives the coupon use back when an order is cancelled."""
    CouponRedemption.objects.filter(order=order).delete()
