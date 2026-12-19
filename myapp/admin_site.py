"""The store's admin site: Django admin plus a dashboard, analytics, global search and quick actions.

Enabled through myapp.apps.StoreAdminConfig (listed in INSTALLED_APPS instead of
django.contrib.admin), so `admin.site` everywhere is an instance of StoreAdminSite.
"""
import csv
import json
from django.conf import settings
from django.contrib import admin
from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import HttpResponse, HttpResponseNotAllowed, JsonResponse
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import NoReverseMatch, path, reverse
from django.utils import timezone

from . import admin_stats, throttle

# (model_name, icon, badge key from admin_stats.attention_items)
SIDEBAR = [
    ("Sales", [("order", "fa-bag-shopping", "orders"), ("payment", "fa-credit-card", None),
               ("refund", "fa-rotate-left", "refunds"), ("coupon", "fa-ticket", None)]),
    ("Catalogue", [("product", "fa-gift", "stock"), ("hampertype", "fa-boxes-stacked", None),
                   ("occasion", "fa-champagne-glasses", None), ("event", "fa-calendar-days", None),
                   ("recipient", "fa-user-group", None), ("collection", "fa-layer-group", None)]),
    ("Hamper builder", [("hampercontainer", "fa-basket-shopping", None), ("giftitem", "fa-cookie-bite", None),
                        ("decoritem", "fa-wand-magic-sparkles", None), ("customhamper", "fa-box-open", None)]),
    ("Customers", [("user", "fa-users", None), ("wishlist", "fa-heart", None), ("cart", "fa-cart-shopping", None)]),
    ("Engagement", [("productreview", "fa-star", "reviews"), ("contactenquiry", "fa-envelope-open-text", "enquiries"),
                    ("newslettersubscriber", "fa-paper-plane", None)]),
    ("Storefront", [("navmenu", "fa-bars-staggered", None)]),
]
EXTRA_ICONS = {("auth", "user"): "fa-user-shield", ("auth", "group"): "fa-users-gear"}
BADGES = {
    "orders": ("pending_orders", "to_ship"),
    "stock": ("out_of_stock", "low_stock"),
    "reviews": ("unapproved_reviews",),
    "enquiries": ("new_enquiries",),
    "refunds": ("refund_requests", "refund_failed", "refund_due"),
}


def csv_response(filename, header, rows):
    """CSV download that opens cleanly in Excel; cells that look like formulas are neutralised."""
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.write("﻿")
    writer = csv.writer(response)
    writer.writerow(header)
    for row in rows:
        writer.writerow([f"'{c}" if isinstance(c, str) and c[:1] in ("=", "+", "-", "@") else c for c in row])
    return response


class ThrottledAdminLoginForm(AdminAuthenticationForm):
    """Admin sign-in that pauses an account (5 wrong passwords) or IP (20) for 15 minutes."""

    def clean(self):
        username = (self.data.get("username") or "").strip().lower()
        if throttle.login_blocked("admin", self.request, username):
            raise ValidationError("Too many sign-in attempts. Please wait 15 minutes and try again.",
                                  code="throttled")
        try:
            cleaned = super().clean()
        except ValidationError:
            throttle.login_failed("admin", self.request, username)
            raise
        throttle.login_succeeded("admin", self.request, username)
        return cleaned


class StoreAdminSite(admin.AdminSite):
    login_form = ThrottledAdminLoginForm
    site_header = f"{settings.STORE_NAME} Admin"
    site_title = settings.STORE_NAME
    index_title = "Dashboard"
    enable_nav_sidebar = False  # the custom shell in admin/base.html draws its own sidebar

    # ------------------------------------------------------------------ shared context
    def each_context(self, request):
        context = super().each_context(request)
        context["store_name"] = settings.STORE_NAME
        if not context.get("has_permission"):
            return context
        attention = admin_stats.attention_items(request)
        counts = {a["key"]: a["count"] for a in attention}
        context["attention"] = [a for a in attention if a["count"]]
        context["attention_total"] = sum(a["count"] for a in attention)
        context["sidebar"] = self._sidebar(request, context.get("available_apps") or [], counts)
        context["search_url"] = reverse(f"{self.name}:search")
        return context

    def _sidebar(self, request, app_list, counts):
        models = {(app["app_label"], m["object_name"].lower()): m for app in app_list for m in app["models"]}
        used, groups = set(), []
        path_now = request.path

        def entry(app_label, model_name, icon, badge_key=None):
            model = models.get((app_label, model_name))
            if not model or not model.get("admin_url"):
                return None
            used.add((app_label, model_name))
            badge = sum(counts.get(k, 0) for k in BADGES.get(badge_key, ()))
            return {"name": model["name"], "url": model["admin_url"], "add_url": model.get("add_url"),
                    "icon": icon, "badge": badge, "active": path_now.startswith(model["admin_url"])}

        guest_filter = request.GET.get("is_guest__exact") == "1"
        for title, items in SIDEBAR:
            links = [e for e in (entry("myapp", *item) for item in items) if e]
            orders = next((link for link in links if link["icon"] == "fa-bag-shopping"), None)
            if orders:
                # shortcut to orders placed without an account (contact details live on the order)
                guest = {"name": "Guest orders", "url": orders["url"] + "?is_guest__exact=1", "add_url": None,
                         "icon": "fa-user-clock", "badge": 0, "active": orders["active"] and guest_filter}
                orders["active"] = orders["active"] and not guest_filter
                links.insert(links.index(orders) + 1, guest)
            if links:
                groups.append({"title": title, "links": links})
        extra = [entry(app_label, model_name, EXTRA_ICONS.get((app_label, model_name), "fa-circle-dot"))
                 for (app_label, model_name) in models if (app_label, model_name) not in used]
        extra = [e for e in extra if e]
        if extra:
            groups.append({"title": "Settings & access", "links": extra})
        return groups

    # ------------------------------------------------------------------ urls
    def get_urls(self):
        custom = [
            path("analytics/", self.admin_view(self.analytics_view), name="analytics"),
            path("analytics/export/", self.admin_view(self.analytics_export), name="analytics_export"),
            path("api/search/", self.admin_view(self.search_api), name="search"),
            path("api/orders/<int:pk>/status/", self.admin_view(self.order_status_api), name="order_status"),
            path("api/orders/<int:pk>/collect/", self.admin_view(self.order_collect_api), name="order_collect"),
            path("api/products/<int:pk>/stock/", self.admin_view(self.product_stock_api), name="product_stock"),
            path("orders/<int:pk>/invoice/", self.admin_view(self.invoice_view), name="order_invoice"),
            path("orders/<int:pk>/refund/", self.admin_view(self.order_refund_view), name="order_refund"),
        ]
        return custom + super().get_urls()

    @staticmethod
    def _require(request, *perms):
        if not all(request.user.has_perm(f"myapp.{p}") for p in perms):
            raise PermissionDenied

    # ------------------------------------------------------------------ dashboard
    def index(self, request, extra_context=None):
        context = {**self.each_context(request), "title": "Dashboard", "subtitle": None,
                   "app_list": self.get_app_list(request)}
        if request.user.has_perm("myapp.view_order"):
            context.update(admin_stats.dashboard_context(request))
            context["can_change_orders"] = request.user.has_perm("myapp.change_order")
            context["can_change_products"] = request.user.has_perm("myapp.change_product")
        context.update(extra_context or {})
        request.current_app = self.name
        return TemplateResponse(request, self.index_template or "admin/index.html", context)

    # ------------------------------------------------------------------ analytics
    def analytics_view(self, request):
        self._require(request, "view_order")
        data = admin_stats.analytics_context(request.GET)
        context = {**self.each_context(request), "title": "Analytics", **data, "query": request.GET.urlencode()}
        request.current_app = self.name
        return TemplateResponse(request, "admin/analytics.html", context)

    def analytics_export(self, request):
        self._require(request, "view_order")
        data = admin_stats.analytics_context(request.GET)
        rng, d = data["range"], data["data"]
        rows = [["Report", f"{settings.STORE_NAME} sales report"],
                ["Period", f"{rng['start']:%d %b %Y} to {rng['end']:%d %b %Y}"], [], ["Summary"]]
        rows += [[k["label"], f"{k['value']:.2f}" if k["money"] else k["value"]] for k in data["kpis"]]
        rows += [[], [f"By {d['granularity']}", "Revenue", "Orders", "Avg order value", "New sign-ups"]]
        s = d["series"]
        rows += [[s["dates"][i], s["revenue"][i], s["orders"][i], s["aov"][i], s["signups"][i]] for i in range(len(s["dates"]))]
        rows += [[], ["Top hampers", "Units", "Orders", "Revenue"]]
        rows += [[p["product_name"], p["units"], p["orders"], p["revenue"]] for p in d["top_products"]]
        rows += [[], ["Order status", "Orders", "Value"]] + [[x["label"], x["count"], x["revenue"]] for x in d["status"]]
        rows += [[], ["State", "Orders", "Revenue"]] + [[x["label"], x["orders"], x["revenue"]] for x in d["geo"]["states"]]
        rows += [[], ["Top customers", "Email", "Orders", "Spent"]]
        rows += [[c["name"], c["customer_email"], c["orders"], c["spent"]] for c in data["top_customers"]]
        name = f"sales-report-{rng['start']:%Y%m%d}-{rng['end']:%Y%m%d}.csv"
        return csv_response(name, [], rows)

    # ------------------------------------------------------------------ global search (command palette)
    def search_api(self, request):
        from .models import ContactEnquiry, Order, Product, User

        q = (request.GET.get("q") or "").strip()
        results = []
        if len(q) < 2:
            return JsonResponse({"results": results})
        user = request.user

        def url(model, pk):
            try:
                return reverse(f"{self.name}:myapp_{model}_change", args=[pk])
            except NoReverseMatch:
                return None

        if user.has_perm("myapp.view_order"):
            for o in Order.objects.filter(Q(order_number__icontains=q) | Q(customer_name__icontains=q) |
                                          Q(customer_email__icontains=q) | Q(customer_phone__icontains=q))[:6]:
                results.append({"group": "Orders", "icon": "fa-bag-shopping", "title": o.order_number,
                                "meta": f"{o.customer_name} · ₹{o.grand_total:,.0f} · {o.get_status_display()}",
                                "url": url("order", o.pk)})
        if user.has_perm("myapp.view_product"):
            for p in Product.objects.filter(Q(name__icontains=q) | Q(sku__icontains=q)).prefetch_related("images")[:6]:
                results.append({"group": "Hampers", "icon": "fa-gift", "title": p.name, "image": p.image_url,
                                "meta": f"{p.sku} · ₹{p.selling_price:,.0f} · {p.stock_quantity} in stock",
                                "url": url("product", p.pk)})
        if user.has_perm("myapp.view_user"):
            for c in User.objects.filter(Q(full_name__icontains=q) | Q(email__icontains=q) | Q(phone__icontains=q))[:5]:
                results.append({"group": "Customers", "icon": "fa-user", "title": c.full_name,
                                "meta": f"{c.email} · {c.phone}", "url": url("user", c.pk)})
        if user.has_perm("myapp.view_contactenquiry"):
            for e in ContactEnquiry.objects.filter(Q(subject__icontains=q) | Q(name__icontains=q) | Q(email__icontains=q))[:4]:
                results.append({"group": "Enquiries", "icon": "fa-envelope", "title": e.subject,
                                "meta": f"{e.name} · {e.get_status_display()}", "url": url("contactenquiry", e.pk)})
        return JsonResponse({"results": [r for r in results if r["url"]]})

    # ------------------------------------------------------------------ quick actions
    @staticmethod
    def _post_value(request, key):
        if request.content_type == "application/json":
            try:
                return json.loads(request.body or b"{}").get(key)
            except ValueError:
                return None
        return request.POST.get(key)

    def order_status_api(self, request, pk):
        from .models import Order
        from .orders import set_order_status

        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        self._require(request, "change_order")
        status = self._post_value(request, "status")
        if status not in dict(Order.STATUS_CHOICES):
            return JsonResponse({"ok": False, "error": "Unknown status."}, status=400)
        order, changed, error = set_order_status(pk, status, request=request)
        if order is None:
            return JsonResponse({"ok": False, "error": error or "Order not found."}, status=404)
        if error:
            return JsonResponse({"ok": False, "error": error, "status": order.status}, status=400)
        if changed:
            self._log_change(request, order, f"Status changed to {order.get_status_display()} (quick action)")
        return JsonResponse({"ok": True, "changed": changed, "status": order.status,
                             "status_label": order.get_status_display(), "payment_status": order.payment_status,
                             "message": f"{order.order_number} is now {order.get_status_display()}."
                             + (" The customer was emailed." if changed else "")
                             + (f" It was paid - open the order to refund ₹{order.refundable_amount:,.2f}."
                                if changed and order.status == "cancelled" and order.refundable_amount > 0 else "")})

    def order_collect_api(self, request, pk):
        from .orders import mark_cod_collected

        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        self._require(request, "change_order")
        order, changed = mark_cod_collected(pk)
        if order is None:
            return JsonResponse({"ok": False, "error": "Order not found."}, status=404)
        if changed:
            self._log_change(request, order, "Cash on delivery payment recorded")
        return JsonResponse({"ok": changed, "payment_status": order.payment_status,
                             "message": f"Payment recorded for {order.order_number}." if changed
                             else "This order has no cash payment to record."})

    def product_stock_api(self, request, pk):
        from .models import Product

        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        self._require(request, "change_product")
        product = get_object_or_404(Product, pk=pk)
        try:
            stock = int(self._post_value(request, "stock"))
        except (TypeError, ValueError):
            return JsonResponse({"ok": False, "error": "Enter a whole number."}, status=400)
        if not 0 <= stock <= 100000:
            return JsonResponse({"ok": False, "error": "Stock must be between 0 and 100000."}, status=400)
        before = product.stock_quantity
        Product.objects.filter(pk=pk).update(stock_quantity=stock, updated_at=timezone.now())
        self._log_change(request, product, f"Stock changed from {before} to {stock} (quick action)")
        return JsonResponse({"ok": True, "stock": stock, "message": f"{product.name}: stock set to {stock}."})

    @staticmethod
    def _log_change(request, obj, message):
        from django.contrib.admin.models import CHANGE, LogEntry

        LogEntry.objects.log_actions(user_id=request.user.pk, queryset=[obj], action_flag=CHANGE,
                                     change_message=message, single_object=True)

    # ------------------------------------------------------------------ refunds
    def order_refund_view(self, request, pk):
        """Issue a refund on an order, or approve / reject / retry a refund request (?refund=<id>)."""
        from decimal import Decimal, InvalidOperation

        from django.contrib import messages
        from django.shortcuts import redirect

        from .models import Order, Refund
        from .refunds import RefundError, default_method, issue_refund, reject_request

        self._require(request, "change_order")
        order = get_object_or_404(Order, pk=pk)
        pending = None
        if request.GET.get("refund") or request.POST.get("refund"):
            pending = get_object_or_404(Refund, pk=request.GET.get("refund") or request.POST.get("refund"), order=order)
            if pending.status not in ("requested", "failed"):
                pending = None
        order_url = reverse(f"{self.name}:myapp_order_change", args=[order.pk])
        method = pending.method if pending and pending.status == "requested" and pending.method == "manual" else default_method(order)
        form = {"amount": f"{order.refundable_amount:.2f}", "method": method, "reason": pending.reason if pending else "other",
                "reference": "", "note": ""}
        error = ""
        if pending and pending.amount and pending.status == "failed":
            form["amount"] = f"{min(pending.amount, order.refundable_amount):.2f}"
        if request.method == "POST":
            form = {k: (request.POST.get(k) or "").strip() for k in ("amount", "method", "reason", "reference", "note")}
            try:
                if request.POST.get("decision") == "reject":
                    if pending is None or pending.status != "requested":
                        raise RefundError("There is no request to reject.")
                    if len(form["note"]) < 5:
                        raise RefundError("Tell the customer why (this is emailed to them).")
                    reject_request(pending, form["note"], request)
                    if pending.kind == "cancellation":
                        self._log_change(request, order, "Cancellation request declined - order continues")
                        messages.success(request, "Cancellation declined - the order continues and the customer has been emailed.")
                    else:
                        self._log_change(request, order, f"Refund request #{pending.pk} not approved")
                        messages.success(request, "Request marked as not approved and the customer has been emailed.")
                    return redirect(order_url)
                try:
                    amount = Decimal(form["amount"].replace(",", ""))
                except InvalidOperation:
                    raise RefundError("Enter a valid amount.")
                if form["method"] not in dict(Refund.METHODS):
                    raise RefundError("Choose how to refund.")
                reason = form["reason"] if form["reason"] in dict(Refund.REASONS) else "other"
                if not (0 < amount <= order.refundable_amount):  # check before cancelling anything
                    raise RefundError(f"Enter an amount between ₹1 and ₹{order.refundable_amount:,.2f}.")
                if form["method"] == "manual" and not form["reference"]:
                    raise RefundError("Enter the UPI / bank transfer reference for a manual refund.")
                if pending and pending.kind == "cancellation" and pending.status == "requested" and order.status != "cancelled":
                    from .orders import cancel_order
                    # notify=False: the refund email tells the customer it is cancelled and refunded
                    cancel_order(order.pk, reason="Cancellation approved by store", request=request, notify=False)
                    self._log_change(request, order, "Cancellation request approved - order cancelled")
                    order.refresh_from_db()
                refund = issue_refund(order.pk, amount, reason=reason, kind="store", method=form["method"],
                                      refund=pending, reference=form["reference"][:100], store_note=form["note"][:300],
                                      request=request)
                self._log_change(request, order, f"Refund of Rs {refund.amount} ({refund.get_method_display()}) - {refund.get_status_display()}")
                messages.success(request, f"Refund of ₹{refund.amount:,.2f} {'completed' if refund.status == 'refunded' else 'started'} "
                                          "and the customer has been emailed.")
                return redirect(order_url)
            except RefundError as exc:
                error = str(exc)
                if pending:
                    pending.refresh_from_db()
        context = {**self.each_context(request), "title": f"Refund · {order.order_number}", "order": order,
                   "pending": pending, "form": form, "error": error, "order_url": order_url,
                   "reasons": Refund.REASONS, "methods": Refund.METHODS,
                   "gateway_ok": default_method(order) == "razorpay",
                   "history": order.refunds.exclude(pk=pending.pk if pending else None)}
        request.current_app = self.name
        return TemplateResponse(request, "admin/myapp/order/refund.html", context)

    # ------------------------------------------------------------------ invoice
    def invoice_view(self, request, pk):
        from .models import Order

        self._require(request, "view_order")
        order = get_object_or_404(Order.objects.prefetch_related("items", "payments"), pk=pk)
        context = {**self.each_context(request), "order": order, "items": list(order.items.all()),
                   "slip": request.GET.get("slip") == "1", "store_contact": settings.STORE_CONTACT,
                   "store_tagline": settings.STORE_TAGLINE, "title": f"Invoice {order.order_number}",
                   "printed_at": timezone.localtime()}
        return TemplateResponse(request, "admin/invoice.html", context)
