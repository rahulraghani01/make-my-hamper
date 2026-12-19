"""Numbers behind the admin dashboard and the analytics page.

Conventions used everywhere in this module:

* Sales / revenue  = grand_total of orders that are not cancelled.
* Collected        = sales whose payment_status is "paid".
* Dates are bucketed in the store's local time zone (settings.TIME_ZONE).
"""
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.contrib.admin.models import LogEntry
from django.db.models import Count, DecimalField, ExpressionWrapper, F, Max, Min, Q, Sum
from django.db.models.functions import ExtractHour, ExtractWeekDay, TruncDate
from django.urls import reverse
from django.utils import timezone

from .models import (Cart, Refund, CartItem, ContactEnquiry, NewsletterSubscriber, Order, OrderItem, Payment, Product,
                     ProductReview, User, Wishlist)

ZERO = Decimal("0")
LIVE = ~Q(status="cancelled")
OPEN_STATUSES = ("pending", "confirmed", "processing", "shipped")
LOW_STOCK_LEVEL = 5
LINE_TOTAL = ExpressionWrapper(F("unit_price") * F("quantity"), output_field=DecimalField(max_digits=14, decimal_places=2))


# --------------------------------------------------------------------------- helpers
def day_bounds(start_date, end_date):
    """Aware datetimes covering start_date 00:00 up to (not including) the day after end_date."""
    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(start_date, time.min), tz)
    end = timezone.make_aware(datetime.combine(end_date + timedelta(days=1), time.min), tz)
    return start, end


def delta(current, previous):
    """Percentage change, or None when there is no previous value to compare with."""
    current, previous = float(current or 0), float(previous or 0)
    if not previous:
        return None
    return round((current - previous) / previous * 100, 1)


def as_float(value):
    return float(value or 0)


def _cl(model, query=""):
    """Admin change-list URL for a myapp model, with an optional query string."""
    url = reverse(f"admin:myapp_{model}_changelist")
    return f"{url}?{query}" if query else url


def _first_name(user):
    name = (user.get_full_name() or user.get_username() or "").strip()
    return name.split(" ")[0] if name else "there"


# --------------------------------------------------------------------------- period summary
def summarize(start_date, end_date):
    start, end = day_bounds(start_date, end_date)
    orders = Order.objects.filter(created_at__gte=start, created_at__lt=end)
    live = orders.filter(LIVE)
    agg = live.aggregate(revenue=Sum("grand_total"), count=Count("id"), discount=Sum("discount_total"),
                         shipping=Sum("shipping_charge"))
    all_count = orders.count()
    cancelled = orders.filter(status="cancelled").count()
    revenue = agg["revenue"] or ZERO
    count = agg["count"] or 0
    collected = live.filter(payment_status="paid").aggregate(v=Sum("grand_total"))["v"] or ZERO
    units = OrderItem.objects.filter(order__in=live).aggregate(v=Sum("quantity"))["v"] or 0
    customers = live.values("customer_email").distinct().count()
    return {
        "revenue": revenue,
        "orders": count,
        "aov": (revenue / count) if count else ZERO,
        "collected": collected,
        "outstanding": revenue - collected,
        "discount": agg["discount"] or ZERO,
        "shipping": agg["shipping"] or ZERO,
        "units": units,
        "customers": customers,
        "new_customers": User.objects.filter(created_at__gte=start, created_at__lt=end).count(),
        "cancelled": cancelled,
        "cancel_rate": round(cancelled / all_count * 100, 1) if all_count else 0.0,
    }


# --------------------------------------------------------------------------- time series
def bucket_key(day, granularity):
    if granularity == "week":
        return day - timedelta(days=day.weekday())
    if granularity == "month":
        return day.replace(day=1)
    return day


def bucket_label(day, granularity):
    if granularity == "month":
        return day.strftime("%b %Y")
    if granularity == "week":
        return "Wk " + day.strftime("%d %b").lstrip("0")
    return day.strftime("%d %b").lstrip("0")


def bucket_starts(start_date, end_date, granularity):
    keys, day = [], start_date
    while day <= end_date:
        key = bucket_key(day, granularity)
        if not keys or keys[-1] != key:
            keys.append(key)
        day += timedelta(days=1)
    return keys


def daily_orders(start_date, end_date):
    """{date: (revenue, orders)} for live orders, bucketed by local day."""
    start, end = day_bounds(start_date, end_date)
    rows = (Order.objects.filter(LIVE, created_at__gte=start, created_at__lt=end)
            .annotate(day=TruncDate("created_at")).values("day")
            .annotate(revenue=Sum("grand_total"), orders=Count("id")))
    return {r["day"]: (r["revenue"] or ZERO, r["orders"]) for r in rows}


def daily_signups(start_date, end_date):
    start, end = day_bounds(start_date, end_date)
    rows = (User.objects.filter(created_at__gte=start, created_at__lt=end)
            .annotate(day=TruncDate("created_at")).values("day").annotate(n=Count("id")))
    return {r["day"]: r["n"] for r in rows}


def time_series(start_date, end_date, granularity):
    keys = bucket_starts(start_date, end_date, granularity)
    index = {k: i for i, k in enumerate(keys)}
    revenue, orders, signups = [0.0] * len(keys), [0] * len(keys), [0] * len(keys)
    for day, (rev, n) in daily_orders(start_date, end_date).items():
        i = index.get(bucket_key(day, granularity))
        if i is not None:
            revenue[i] += float(rev)
            orders[i] += n
    for day, n in daily_signups(start_date, end_date).items():
        i = index.get(bucket_key(day, granularity))
        if i is not None:
            signups[i] += n
    aov = [round(r / o, 2) if o else 0 for r, o in zip(revenue, orders)]
    return {
        "labels": [bucket_label(k, granularity) for k in keys],
        "dates": [k.isoformat() for k in keys],
        "revenue": [round(v, 2) for v in revenue],
        "orders": orders,
        "aov": aov,
        "signups": signups,
    }


def daily_spark(end_date, days=30):
    start_date = end_date - timedelta(days=days - 1)
    data = daily_orders(start_date, end_date)
    signups = daily_signups(start_date, end_date)
    out = {"revenue": [], "orders": [], "aov": [], "customers": [], "labels": []}
    for i in range(days):
        day = start_date + timedelta(days=i)
        rev, n = data.get(day, (ZERO, 0))
        out["labels"].append(day.strftime("%d %b").lstrip("0"))
        out["revenue"].append(round(float(rev), 2))
        out["orders"].append(n)
        out["aov"].append(round(float(rev) / n, 2) if n else 0)
        out["customers"].append(signups.get(day, 0))
    return out


# --------------------------------------------------------------------------- breakdowns
def status_breakdown(start, end):
    labels = dict(Order.STATUS_CHOICES)
    rows = {r["status"]: r for r in Order.objects.filter(created_at__gte=start, created_at__lt=end)
            .values("status").annotate(n=Count("id"), revenue=Sum("grand_total"))}
    return [{"key": key, "label": labels[key], "count": rows.get(key, {}).get("n", 0),
             "revenue": as_float(rows.get(key, {}).get("revenue"))} for key, _ in Order.STATUS_CHOICES]


def payment_breakdown(start, end):
    orders = Order.objects.filter(LIVE, created_at__gte=start, created_at__lt=end)
    methods = dict(Order.PAYMENT_METHODS)
    statuses = dict(Order.PAYMENT_STATUS)
    by_method = {r["payment_method"]: r for r in orders.values("payment_method")
                 .annotate(n=Count("id"), revenue=Sum("grand_total"))}
    by_status = {r["payment_status"]: r for r in orders.values("payment_status")
                 .annotate(n=Count("id"), revenue=Sum("grand_total"))}
    attempts = Payment.objects.filter(created_at__gte=start, created_at__lt=end, method="online")
    attempt_counts = {r["status"]: r["n"] for r in attempts.values("status").annotate(n=Count("id"))}
    total_attempts = sum(attempt_counts.values())
    return {
        "methods": [{"key": k, "label": methods[k], "count": by_method.get(k, {}).get("n", 0),
                     "revenue": as_float(by_method.get(k, {}).get("revenue"))} for k in methods],
        "statuses": [{"key": k, "label": statuses[k], "count": by_status.get(k, {}).get("n", 0),
                      "revenue": as_float(by_status.get(k, {}).get("revenue"))} for k in statuses],
        "online_attempts": total_attempts,
        "online_success_rate": round(attempt_counts.get("success", 0) / total_attempts * 100, 1) if total_attempts else None,
    }


def top_products(start, end, limit=10):
    rows = (OrderItem.objects.filter(order__created_at__gte=start, order__created_at__lt=end)
            .exclude(order__status="cancelled")
            .values("product_id", "product_name")
            .annotate(units=Sum("quantity"), revenue=Sum(LINE_TOTAL), orders=Count("order", distinct=True))
            .order_by("-revenue", "-units")[:limit])
    rows = list(rows)
    images = {p.id: p for p in Product.objects.filter(id__in=[r["product_id"] for r in rows if r["product_id"]])
              .prefetch_related("images")}
    for r in rows:
        product = images.get(r["product_id"])
        r["revenue"] = as_float(r["revenue"])
        r["image"] = product.image_url if product else ""
        r["stock"] = product.stock_quantity if product else None
    return rows


def category_breakdown(start, end, relation, limit=10):
    """Revenue per taxonomy term. A hamper in several terms counts towards each of them."""
    field = f"product__{relation}__name"
    rows = (OrderItem.objects.filter(order__created_at__gte=start, order__created_at__lt=end)
            .exclude(order__status="cancelled").values(field)
            .annotate(units=Sum("quantity"), revenue=Sum(LINE_TOTAL)).order_by("-revenue"))
    out = [{"label": r[field] or "Not tagged", "units": r["units"], "revenue": as_float(r["revenue"])} for r in rows]
    return _fold_other(out, limit)


def _fold_other(rows, limit, keys=("units", "revenue")):
    if len(rows) <= limit:
        return rows
    head, tail = rows[:limit - 1], rows[limit - 1:]
    other = {"label": f"Other ({len(tail)})"}
    for k in keys:
        other[k] = sum(r.get(k, 0) or 0 for r in tail)
    return head + [other]


def geography(start, end, limit=10):
    live = Order.objects.filter(LIVE, created_at__gte=start, created_at__lt=end)
    states = [{"label": r["shipping_state"] or "Unknown", "orders": r["n"], "revenue": as_float(r["revenue"])}
              for r in live.values("shipping_state").annotate(n=Count("id"), revenue=Sum("grand_total"))
              .order_by("-revenue")]
    cities = [{"label": f'{r["shipping_city"]}, {r["shipping_state"]}', "orders": r["n"], "revenue": as_float(r["revenue"])}
              for r in live.values("shipping_city", "shipping_state").annotate(n=Count("id"), revenue=Sum("grand_total"))
              .order_by("-revenue")[:limit]]
    return {"states": _fold_other(states, limit, keys=("orders", "revenue")), "cities": cities}


def order_heatmap(start, end):
    """7 x 24 grid of order counts: rows Monday..Sunday, columns hour of day (local time)."""
    grid = [[0] * 24 for _ in range(7)]
    rows = (Order.objects.filter(LIVE, created_at__gte=start, created_at__lt=end)
            .annotate(wd=ExtractWeekDay("created_at"), hr=ExtractHour("created_at"))
            .values("wd", "hr").annotate(n=Count("id")))
    for r in rows:
        # ExtractWeekDay: 1 = Sunday ... 7 = Saturday -> 0 = Monday ... 6 = Sunday
        grid[(r["wd"] + 5) % 7][r["hr"]] += r["n"]
    return grid


ORDER_VALUE_BANDS = [(0, 500), (500, 1000), (1000, 2000), (2000, 3500), (3500, 5000), (5000, None)]


def order_value_bands(start, end):
    totals = Order.objects.filter(LIVE, created_at__gte=start, created_at__lt=end).values_list("grand_total", flat=True)
    counts = [0] * len(ORDER_VALUE_BANDS)
    for value in totals:
        for i, (low, high) in enumerate(ORDER_VALUE_BANDS):
            if value >= low and (high is None or value < high):
                counts[i] += 1
                break
    labels = [f"₹{low:,}+" if high is None else f"₹{low:,}–{high - 1:,}" for low, high in ORDER_VALUE_BANDS]
    return [{"label": l, "orders": c} for l, c in zip(labels, counts)]


def customer_insights(start, end, limit=10):
    live_all = Order.objects.filter(LIVE)
    first_order = dict(live_all.values("customer_email").annotate(first=Min("created_at"))
                       .values_list("customer_email", "first"))
    in_range = live_all.filter(created_at__gte=start, created_at__lt=end)
    new = returning = 0
    new_rev = returning_rev = 0.0
    for email, created, total in in_range.values_list("customer_email", "created_at", "grand_total"):
        if first_order.get(email) and created > first_order[email]:
            returning += 1
            returning_rev += float(total)
        else:
            new += 1
            new_rev += float(total)
    lifetime_counts = dict(live_all.values("customer_email").annotate(n=Count("id")).values_list("customer_email", "n"))
    buyers = set(in_range.values_list("customer_email", flat=True))
    repeat_buyers = sum(1 for e in buyers if lifetime_counts.get(e, 0) > 1)
    top = list(in_range.values("customer_email").annotate(name=Max("customer_name"), orders=Count("id"),
                                                          spent=Sum("grand_total"), last=Max("created_at"))
               .order_by("-spent")[:limit])
    users = {u.email.lower(): u.pk for u in User.objects.filter(email__in=[t["customer_email"] for t in top])}
    for t in top:
        t["spent"] = as_float(t["spent"])
        t["lifetime_orders"] = lifetime_counts.get(t["customer_email"], t["orders"])
        t["user_id"] = users.get(t["customer_email"].lower())
    return {
        "new_orders": new, "returning_orders": returning,
        "new_revenue": round(new_rev, 2), "returning_revenue": round(returning_rev, 2),
        "buyers": len(buyers), "repeat_buyers": repeat_buyers,
        "repeat_rate": round(repeat_buyers / len(buyers) * 100, 1) if buyers else 0.0,
        "top": top,
    }


def inventory_health():
    products = Product.objects.filter(is_active=True)
    out_of_stock = products.filter(stock_quantity=0).count()
    low = products.filter(stock_quantity__gt=0, stock_quantity__lte=LOW_STOCK_LEVEL).count()
    total = products.count()
    value = products.aggregate(v=Sum(ExpressionWrapper(F("selling_price") * F("stock_quantity"),
                                                       output_field=DecimalField(max_digits=16, decimal_places=2))))["v"]
    units = products.aggregate(v=Sum("stock_quantity"))["v"] or 0
    return {
        "active": total, "inactive": Product.objects.filter(is_active=False).count(),
        "out_of_stock": out_of_stock, "low_stock": low, "healthy": total - out_of_stock - low,
        "stock_value": as_float(value), "stock_units": units,
    }


def demand_signals(limit=8):
    wished = list(Wishlist.objects.values("product_id", "product__name", "product__stock_quantity")
                  .annotate(n=Count("id")).order_by("-n")[:limit])
    stale = timezone.now() - timedelta(hours=24)
    abandoned = CartItem.objects.filter(cart__updated_at__lt=stale)
    abandoned_value = abandoned.aggregate(v=Sum(ExpressionWrapper(F("product__selling_price") * F("quantity"),
                                                                  output_field=DecimalField(max_digits=14, decimal_places=2))))["v"]
    in_carts = list(CartItem.objects.values("product_id", "product__name").annotate(units=Sum("quantity"), carts=Count("cart", distinct=True))
                    .order_by("-units")[:limit])
    return {
        "wishlisted": [{"label": w["product__name"], "count": w["n"], "stock": w["product__stock_quantity"],
                        "product_id": w["product_id"]} for w in wished],
        "in_carts": in_carts,
        "abandoned_carts": Cart.objects.filter(updated_at__lt=stale, items__isnull=False).distinct().count(),
        "abandoned_value": as_float(abandoned_value),
        "active_carts": Cart.objects.filter(items__isnull=False).distinct().count(),
    }


def review_summary(start=None, end=None):
    reviews = ProductReview.objects.all()
    if start:
        reviews = reviews.filter(created_at__gte=start, created_at__lt=end)
    counts = {r["rating"]: r["n"] for r in reviews.values("rating").annotate(n=Count("id"))}
    total = sum(counts.values())
    avg = round(sum(k * v for k, v in counts.items()) / total, 2) if total else None
    return {"total": total, "average": avg,
            "distribution": [{"label": f"{star}★", "rating": star, "count": counts.get(star, 0)} for star in range(5, 0, -1)]}


# --------------------------------------------------------------------------- attention / notifications
def attention_items(request=None):
    """Things waiting on the store team. Each item links to a pre-filtered admin list.

    Cached on the request, because the sidebar badges and the dashboard both use it.
    """
    cached = getattr(request, "_mmh_attention", None)
    if cached is not None:
        return cached
    stale = timezone.now() - timedelta(minutes=30)
    items = [
        ("pending_orders", "fa-hourglass-half", "Orders awaiting confirmation",
         Order.objects.filter(status="pending").exclude(payment_method="online", payment_status__in=("pending", "failed")).count(),
         _cl("order", "status__exact=pending"), "warning"),
        ("to_ship", "fa-truck-fast", "Orders ready to ship",
         Order.objects.filter(status__in=("confirmed", "processing")).count(),
         _cl("order", "status__in=confirmed,processing"), "info"),
        ("unpaid_online", "fa-credit-card", "Online orders not yet paid",
         Order.objects.filter(payment_method="online", payment_status__in=("pending", "failed"), status="pending",
                              created_at__lt=stale).count(),
         _cl("order", "payment_method__exact=online&status__exact=pending"), "serious"),
        ("refund_due", "fa-hand-holding-dollar", "Cancelled orders that were paid (refund due)",
         Order.objects.filter(status="cancelled", payment_status__in=("paid", "partially_refunded"))
         .exclude(refunds__status__in=("requested", "failed")).count(),
         _cl("order", "status__exact=cancelled&payment_status__exact=paid"), "critical"),
        ("refund_requests", "fa-rotate-left", "Cancellation & refund requests to review",
         Refund.objects.filter(status="requested").count(),
         _cl("refund", "status__exact=requested"), "serious"),
        ("refund_failed", "fa-circle-exclamation", "Refunds that need finishing by hand",
         Refund.objects.filter(status="failed").count(),
         _cl("refund", "status__exact=failed"), "critical"),
        ("out_of_stock", "fa-box-open", "Active hampers out of stock",
         Product.objects.filter(is_active=True, stock_quantity=0).count(),
         _cl("product", "is_active__exact=1&stock=out"), "critical"),
        ("low_stock", "fa-triangle-exclamation", f"Hampers with {LOW_STOCK_LEVEL} or fewer left",
         Product.objects.filter(is_active=True, stock_quantity__gt=0, stock_quantity__lte=LOW_STOCK_LEVEL).count(),
         _cl("product", "is_active__exact=1&stock=low"), "warning"),
        ("new_enquiries", "fa-envelope-open-text", "New customer enquiries",
         ContactEnquiry.objects.filter(status="new").count(),
         _cl("contactenquiry", "status__exact=new"), "info"),
        ("unapproved_reviews", "fa-star", "Reviews waiting for approval",
         ProductReview.objects.filter(is_approved=False).count(),
         _cl("productreview", "is_approved__exact=0"), "info"),
    ]
    result = [{"key": k, "icon": i, "label": l, "count": c, "url": u, "level": lv} for k, i, l, c, u, lv in items]
    if request is not None:
        request._mmh_attention = result
    return result


# --------------------------------------------------------------------------- dashboard
def dashboard_context(request):
    today = timezone.localdate()
    now = timezone.localtime()
    period_start = today - timedelta(days=29)
    prev_end = period_start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=29)
    current = summarize(period_start, today)
    previous = summarize(prev_start, prev_end)
    spark = daily_spark(today, 30)
    today_stats = summarize(today, today)
    yesterday_stats = summarize(today - timedelta(days=1), today - timedelta(days=1))

    kpis = [
        {"label": "Revenue", "sub": "Last 30 days", "value": current["revenue"], "money": True,
         "delta": delta(current["revenue"], previous["revenue"]), "spark": spark["revenue"], "icon": "fa-indian-rupee-sign"},
        {"label": "Orders", "sub": "Last 30 days", "value": current["orders"],
         "delta": delta(current["orders"], previous["orders"]), "spark": spark["orders"], "icon": "fa-bag-shopping"},
        {"label": "Average order value", "sub": "Last 30 days", "value": current["aov"], "money": True,
         "delta": delta(current["aov"], previous["aov"]), "spark": spark["aov"], "icon": "fa-receipt"},
        {"label": "New customers", "sub": "Last 30 days", "value": current["new_customers"],
         "delta": delta(current["new_customers"], previous["new_customers"]), "spark": spark["customers"], "icon": "fa-user-plus"},
    ]

    pipeline_counts = {r["status"]: r["n"] for r in Order.objects.values("status").annotate(n=Count("id"))}
    labels = dict(Order.STATUS_CHOICES)
    pipeline = [{"key": s, "label": labels[s], "count": pipeline_counts.get(s, 0),
                 "url": _cl("order", f"status__exact={s}")} for s in OPEN_STATUSES]
    start, end = day_bounds(period_start, today)

    recent_orders = list(Order.objects.select_related("user").prefetch_related("items")[:8])
    low_stock = list(Product.objects.filter(is_active=True, stock_quantity__lte=LOW_STOCK_LEVEL)
                     .prefetch_related("images").order_by("stock_quantity", "name")[:6])

    open_cod = Order.objects.filter(LIVE, payment_method="cod").exclude(payment_status__in=("paid", "refunded"))
    payments = {
        "collected": current["collected"],
        "cod_outstanding": open_cod.aggregate(v=Sum("grand_total"))["v"] or ZERO,
        "cod_outstanding_count": open_cod.count(),
        "failed_attempts": Payment.objects.filter(status="failed", created_at__gte=start).count(),
        "refunded": Order.objects.filter(payment_status="refunded", updated_at__gte=start).aggregate(v=Sum("grand_total"))["v"] or ZERO,
        "breakdown": payment_breakdown(start, end),
    }

    hour = now.hour
    greeting = "Good morning" if hour < 12 else "Good afternoon" if hour < 17 else "Good evening"
    attention = attention_items(request)
    return {
        "greeting": f"{greeting}, {_first_name(request.user)}",
        "today": today,
        "kpis": kpis,
        "today_stats": today_stats,
        "today_delta": {"revenue": delta(today_stats["revenue"], yesterday_stats["revenue"]),
                        "orders": delta(today_stats["orders"], yesterday_stats["orders"])},
        "yesterday_stats": yesterday_stats,
        "attention": [a for a in attention if a["count"]],
        "attention_clear": not any(a["count"] for a in attention),
        "pipeline": pipeline,
        "pipeline_total": sum(p["count"] for p in pipeline),
        "delivered_30d": Order.objects.filter(status="delivered", updated_at__gte=start).count(),
        "cancelled_30d": current["cancelled"],
        "recent_orders": recent_orders,
        "top_products": top_products(start, end, limit=5),
        "low_stock": low_stock,
        "payments": payments,
        "inventory": inventory_health(),
        "reviews": review_summary(),
        "recent_reviews": list(ProductReview.objects.select_related("user", "product")[:4]),
        "recent_enquiries": list(ContactEnquiry.objects.all()[:4]),
        "recent_actions": list(LogEntry.objects.select_related("user", "content_type")[:7]),
        "counts": {
            "customers": User.objects.count(),
            "subscribers": NewsletterSubscriber.objects.filter(is_active=True).count(),
            "products": Product.objects.count(),
        },
        "chart_data": {"labels": spark["labels"], "revenue": spark["revenue"], "orders": spark["orders"]},
        "order_statuses": Order.STATUS_CHOICES,
    }


# --------------------------------------------------------------------------- analytics
RANGES = [
    ("7d", "Last 7 days"), ("30d", "Last 30 days"), ("90d", "Last 90 days"), ("mtd", "This month"),
    ("lm", "Last month"), ("ytd", "This year"), ("12m", "Last 12 months"), ("all", "All time"),
]


def _parse_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def resolve_range(params):
    today = timezone.localdate()
    key = params.get("range", "30d")
    start_date = end_date = None
    custom_from, custom_to = _parse_date(params.get("from")), _parse_date(params.get("to"))
    if custom_from and custom_to:
        key = "custom"
        start_date, end_date = sorted([custom_from, custom_to])
        end_date = min(end_date, today)
        start_date = max(min(start_date, end_date), end_date - timedelta(days=366 * 5))
    elif key == "7d":
        start_date, end_date = today - timedelta(days=6), today
    elif key == "90d":
        start_date, end_date = today - timedelta(days=89), today
    elif key == "mtd":
        start_date, end_date = today.replace(day=1), today
    elif key == "lm":
        end_date = today.replace(day=1) - timedelta(days=1)
        start_date = end_date.replace(day=1)
    elif key == "ytd":
        start_date, end_date = today.replace(month=1, day=1), today
    elif key == "12m":
        start_date, end_date = (today.replace(day=1) - timedelta(days=335)).replace(day=1), today
    elif key == "all":
        first = Order.objects.aggregate(v=Min("created_at"))["v"]
        start_date = timezone.localtime(first).date() if first else today - timedelta(days=29)
        start_date = min(start_date, today - timedelta(days=6))
        end_date = today
    else:
        key = "30d"
        start_date, end_date = today - timedelta(days=29), today

    days = (end_date - start_date).days + 1
    granularity = "day" if days <= 62 else "week" if days <= 200 else "month"
    prev_end = start_date - timedelta(days=1)
    prev_start = prev_end - timedelta(days=days - 1)
    label = dict(RANGES).get(key) or f"{start_date:%d %b %Y} – {end_date:%d %b %Y}"
    return {"key": key, "label": label, "start": start_date, "end": end_date, "days": days,
            "granularity": granularity, "prev_start": prev_start, "prev_end": prev_end}


def analytics_context(params):
    rng = resolve_range(params)
    start, end = day_bounds(rng["start"], rng["end"])
    current = summarize(rng["start"], rng["end"])
    previous = summarize(rng["prev_start"], rng["prev_end"])
    series = time_series(rng["start"], rng["end"], rng["granularity"])
    prev_series = time_series(rng["prev_start"], rng["prev_end"], rng["granularity"])
    # align the previous period to the current buckets (same number of days, so same or +-1 buckets)
    n = len(series["labels"])
    prev_revenue = (prev_series["revenue"] + [0] * n)[:n]

    kpi_defs = [
        ("revenue", "Revenue", True, "Orders not cancelled"),
        ("collected", "Collected", True, "Payments received"),
        ("orders", "Orders", False, "Excludes cancelled"),
        ("aov", "Avg. order value", True, "Revenue ÷ orders"),
        ("units", "Hampers sold", False, "Units across orders"),
        ("customers", "Buying customers", False, "Unique buyers"),
        ("new_customers", "New sign-ups", False, "Accounts created"),
        ("discount", "Discounts given", True, "Off original prices"),
        ("cancel_rate", "Cancellation rate", False, "Of all orders placed"),
    ]
    kpis = []
    for key, label, is_money, hint in kpi_defs:
        kpis.append({"key": key, "label": label, "money": is_money, "hint": hint, "value": current[key],
                     "previous": previous[key], "delta": delta(current[key], previous[key]),
                     "invert": key in ("cancel_rate", "discount"), "percent": key == "cancel_rate"})

    customers = customer_insights(start, end)
    payments = payment_breakdown(start, end)
    data = {
        "granularity": rng["granularity"],
        "series": {**series, "prev_revenue": prev_revenue},
        "status": status_breakdown(start, end),
        "payments": payments,
        "top_products": top_products(start, end, limit=10),
        "categories": {
            "hamper_types": category_breakdown(start, end, "hamper_types"),
            "occasions": category_breakdown(start, end, "occasions"),
            "recipients": category_breakdown(start, end, "recipients"),
            "events": category_breakdown(start, end, "events"),
        },
        "geo": geography(start, end),
        "heatmap": order_heatmap(start, end),
        "value_bands": order_value_bands(start, end),
        "customers": {k: v for k, v in customers.items() if k != "top"},
        "reviews": review_summary(start, end),
    }
    return {
        "range": rng,
        "ranges": RANGES,
        "kpis": kpis,
        "current": current,
        "data": data,
        "top_customers": customers["top"],
        "inventory": inventory_health(),
        "demand": demand_signals(),
        "has_orders": Order.objects.filter(created_at__gte=start, created_at__lt=end).exists(),
    }
