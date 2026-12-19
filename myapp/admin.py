from datetime import timedelta

from django import forms
from django.contrib import admin, messages
from django.contrib.admin.widgets import FilteredSelectMultiple
from django.db import transaction
from django.db.models import Count, DecimalField, ExpressionWrapper, F, Max, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.utils.timesince import timesince

from .admin_site import csv_response
from .admin_stats import LOW_STOCK_LEVEL
from .emails import send_order_status_update
from .models import (Address, BuilderItem, Cart, CartItem, Collection, ContactEnquiry, Coupon, CouponRedemption,
                     CustomHamper, CustomHamperLine,
                     DecorItem, Event, GiftItem, HamperContainer, HamperType, NavMenu, NavMenuLink, NewsletterSubscriber,
                     Occasion, Order, OrderItem, Payment, Product, Refund, ProductImage, ProductReview, Recipient, User,
                     Wishlist)
from .orders import cancel_order, mark_cod_collected, set_order_status
from .templatetags.admin_ui import inr

ORDER_TONES = {"pending": "warning", "confirmed": "info", "processing": "violet", "shipped": "blue",
               "delivered": "good", "cancelled": "muted"}
PAYMENT_TONES = {"pending": "warning", "paid": "good", "failed": "critical", "refunded": "muted",
                 "partially_refunded": "blue",
                 "created": "warning", "success": "good"}
ENQUIRY_TONES = {"new": "info", "in_progress": "warning", "resolved": "good"}


# ----------------------------------------------------------------- helpers
def badge(text, tone="muted", icon=None):
    if icon:
        return format_html('<span class="mmh-badge mmh-badge--{}"><i class="fa-solid {}"></i>{}</span>', tone, icon, text)
    return format_html('<span class="mmh-badge mmh-badge--{}">{}</span>', tone, text)


def rupees(value):
    return inr(value, 2) if value is not None else "-"


def two_line(title, sub):
    return format_html('<div class="mmh-cell"><strong>{}</strong><small>{}</small></div>', title, sub)


def export_csv_action(filename, columns, description="Export selected to CSV"):
    """Admin action factory. columns: [(header, attribute name or callable(obj))]."""
    def export(modeladmin, request, queryset):
        def value(obj, getter):
            v = getter(obj) if callable(getter) else getattr(obj, getter)
            return v() if callable(v) else v
        rows = ([value(obj, getter) for _, getter in columns] for obj in queryset)
        stamp = timezone.localtime().strftime("%Y%m%d-%H%M")
        return csv_response(f"{filename}-{stamp}.csv", [h for h, _ in columns], rows)
    export.short_description = description
    export.__name__ = f"export_{filename.replace('-', '_')}_csv"
    return export


def bulk_update_action(name, description, **values):
    def action(modeladmin, request, queryset):
        updated = queryset.update(**values)
        modeladmin.message_user(request, f"{updated} record(s) updated.", messages.SUCCESS)
    action.short_description = description
    action.__name__ = name
    return action


class SummaryChangeListMixin:
    """Adds `summary` (list of {label, value, tone}) to the change list for the filtered rows."""

    def get_summary(self, queryset):
        return []

    def changelist_view(self, request, extra_context=None):
        response = super().changelist_view(request, extra_context)
        cl = getattr(response, "context_data", {}).get("cl") if hasattr(response, "context_data") else None
        if cl is not None:
            response.context_data["summary"] = self.get_summary(cl.queryset)
        return response


# ----------------------------------------------------------------- catalogue
class TaxonomyAdmin(admin.ModelAdmin):
    list_display = ["name", "thumbnail", "slug", "hamper_count", "display_order", "show_in_menu", "show_on_home", "is_active"]
    list_editable = ["display_order", "show_in_menu", "show_on_home", "is_active"]
    list_filter = ["is_active", "show_in_menu", "show_on_home"]
    search_fields = ["name", "description"]
    prepopulated_fields = {"slug": ("name",)}
    actions = [bulk_update_action("activate", "Activate selected", is_active=True),
               bulk_update_action("deactivate", "Deactivate selected", is_active=False),
               bulk_update_action("show_menu", "Show selected in the menu", show_in_menu=True),
               bulk_update_action("hide_menu", "Hide selected from the menu", show_in_menu=False)]

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(_hampers=Count("products", distinct=True))

    @admin.display(description="Hampers", ordering="_hampers")
    def hamper_count(self, obj):
        return badge(obj._hampers, "info" if obj._hampers else "muted")


admin.site.register(HamperType, TaxonomyAdmin)
admin.site.register(Occasion, TaxonomyAdmin)
admin.site.register(Event, TaxonomyAdmin)


@admin.register(Recipient)
class RecipientAdmin(TaxonomyAdmin):
    list_display = ["name", "home_label", "thumbnail", "hamper_count", "display_order", "show_in_menu", "show_on_home",
                    "is_active"]


@admin.register(Collection)
class CollectionAdmin(TaxonomyAdmin):
    list_display = ["name", "rule", "max_price", "hamper_count", "display_order", "show_in_menu", "show_on_home",
                    "is_active"]


class ProductImageInline(admin.TabularInline):
    model = ProductImage
    extra = 1
    fields = ["preview", "image", "alt_text", "is_primary", "display_order"]
    readonly_fields = ["preview"]

    @admin.display(description="Preview")
    def preview(self, obj):
        if obj.pk and obj.image:
            return format_html('<img src="{}" class="mmh-thumb mmh-thumb--lg" alt="">', obj.image.url)
        return "-"


class StockFilter(admin.SimpleListFilter):
    title = "stock level"
    parameter_name = "stock"

    def lookups(self, request, model_admin):
        return [("out", "Out of stock"), ("low", f"Low ({LOW_STOCK_LEVEL} or fewer)"), ("ok", "In stock")]

    def queryset(self, request, queryset):
        if self.value() == "out":
            return queryset.filter(stock_quantity=0)
        if self.value() == "low":
            return queryset.filter(stock_quantity__gt=0, stock_quantity__lte=LOW_STOCK_LEVEL)
        if self.value() == "ok":
            return queryset.filter(stock_quantity__gt=LOW_STOCK_LEVEL)
        return queryset


def duplicate_products(modeladmin, request, queryset):
    created = 0
    for product in queryset.prefetch_related("images", "hamper_types", "occasions", "events", "recipients", "collections"):
        relations = {name: list(getattr(product, name).all())
                     for name in ("hamper_types", "occasions", "events", "recipients", "collections")}
        images = list(product.images.all())
        product.pk = product.id = None
        product._state.adding = True
        base_sku, n = f"{product.sku}-COPY"[:36], 2
        sku = base_sku
        while Product.objects.filter(sku__iexact=sku).exists():
            sku, n = f"{base_sku}{n}", n + 1
        product.name = f"{product.name} (copy)"
        product.slug, product.sku = "", sku
        product.is_active = False
        product.save()
        for name, items in relations.items():
            getattr(product, name).set(items)
        for img in images:
            ProductImage.objects.create(product=product, image=img.image.name, alt_text=img.alt_text,
                                        is_primary=img.is_primary, display_order=img.display_order)
        created += 1
    modeladmin.message_user(request, f"{created} hamper(s) duplicated as hidden drafts - review and activate them.",
                            messages.SUCCESS)


duplicate_products.short_description = "Duplicate selected (as hidden drafts)"


@admin.register(Product)
class ProductAdmin(SummaryChangeListMixin, admin.ModelAdmin):
    list_display = ["product_photo", "hamper", "price", "selling_price", "stock_quantity", "stock_status", "sold",
                    "is_featured", "is_trending", "is_new_arrival", "is_active"]
    list_display_links = ["product_photo", "hamper"]
    list_editable = ["selling_price", "stock_quantity", "is_featured", "is_trending", "is_new_arrival", "is_active"]
    list_filter = [StockFilter, "is_active", "is_featured", "is_trending", "is_new_arrival", "is_personalizable",
                   "hamper_types", "occasions", "recipients", "events", "collections"]
    search_fields = ["name", "sku", "short_description", "description"]
    prepopulated_fields = {"slug": ("name",)}
    filter_horizontal = ["hamper_types", "occasions", "events", "recipients", "collections"]
    inlines = [ProductImageInline]
    list_per_page = 30
    save_on_top = True
    fieldsets = [
        ("Hamper", {"fields": ["name", "slug", "sku", "short_description", "description"]}),
        ("Pricing & stock", {"fields": ["original_price", "selling_price", "stock_quantity"]}),
        ("Details", {"fields": ["hamper_contents", "highlights", "specifications", "customization_options",
                                "is_personalizable", "delivery_info"]}),
        ("Categorisation", {"fields": ["hamper_types", "occasions", "events", "recipients", "collections"]}),
        ("Visibility", {"fields": ["is_active", "is_featured", "is_trending", "is_new_arrival"]}),
    ]
    actions = [
        bulk_update_action("activate", "Show selected on the store", is_active=True),
        bulk_update_action("deactivate", "Hide selected from the store", is_active=False),
        bulk_update_action("feature", "Mark selected as featured", is_featured=True),
        bulk_update_action("unfeature", "Remove from featured", is_featured=False),
        bulk_update_action("trend", "Mark selected as trending", is_trending=True),
        bulk_update_action("untrend", "Remove from trending", is_trending=False),
        bulk_update_action("new_arrival", "Mark selected as new arrivals", is_new_arrival=True),
        bulk_update_action("not_new_arrival", "Remove from new arrivals", is_new_arrival=False),
        duplicate_products,
        export_csv_action("hampers", [
            ("Name", "name"), ("SKU", "sku"), ("Original price", "original_price"), ("Selling price", "selling_price"),
            ("Discount %", "discount_percent"), ("Stock", "stock_quantity"), ("Units sold", lambda p: p._sold),
            ("Active", "is_active"), ("Featured", "is_featured"), ("Trending", "is_trending"),
            ("New arrival", "is_new_arrival"), ("Created", lambda p: timezone.localtime(p.created_at).strftime("%Y-%m-%d")),
        ]),
    ]

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("images").annotate(
            _sold=Coalesce(Sum("order_items__quantity", filter=~Q(order_items__order__status="cancelled")), 0))

    @admin.display(description="Hamper", ordering="name")
    def hamper(self, obj):
        return two_line(obj.name, obj.sku)

    @admin.display(description="Price", ordering="original_price")
    def price(self, obj):
        if obj.discount_percent:
            return format_html('<div class="mmh-cell"><s>{}</s><small class="mmh-good">{}% off</small></div>',
                               rupees(obj.original_price), obj.discount_percent)
        return rupees(obj.original_price)

    @admin.display(description="Stock level", ordering="stock_quantity")
    def stock_status(self, obj):
        if obj.stock_quantity == 0:
            return badge("Out of stock", "critical", "fa-circle-xmark")
        if obj.stock_quantity <= LOW_STOCK_LEVEL:
            return badge(f"Low · {obj.stock_quantity}", "warning", "fa-triangle-exclamation")
        return badge("In stock", "good", "fa-circle-check")

    @admin.display(description="Sold", ordering="_sold")
    def sold(self, obj):
        return obj._sold

    def get_summary(self, queryset):
        qs = Product.objects.filter(pk__in=queryset.values("pk"))
        value = qs.aggregate(v=Sum(ExpressionWrapper(F("selling_price") * F("stock_quantity"),
                                                     output_field=DecimalField(max_digits=16, decimal_places=2))))["v"]
        return [
            {"label": "Hampers", "value": qs.count(), "icon": "fa-gift"},
            {"label": "Units in stock", "value": qs.aggregate(v=Sum("stock_quantity"))["v"] or 0, "icon": "fa-boxes-stacked"},
            {"label": "Stock value", "value": rupees(value or 0), "icon": "fa-indian-rupee-sign"},
            {"label": "Out of stock", "value": qs.filter(stock_quantity=0).count(), "icon": "fa-box-open", "tone": "critical"},
            {"label": "Low stock", "value": qs.filter(stock_quantity__gt=0, stock_quantity__lte=LOW_STOCK_LEVEL).count(),
             "icon": "fa-triangle-exclamation", "tone": "warning"},
        ]


# ----------------------------------------------------------------- navigation
class NavMenuLinkInline(admin.TabularInline):
    model = NavMenuLink
    extra = 1


@admin.register(NavMenu)
class NavMenuAdmin(admin.ModelAdmin):
    list_display = ["title", "url", "source", "display_order", "is_active"]
    list_editable = ["display_order", "is_active"]
    inlines = [NavMenuLinkInline]


# ----------------------------------------------------------------- customers
class AddressInline(admin.StackedInline):
    model = Address
    extra = 0


class CustomerOrderInline(admin.TabularInline):
    model = Order
    fk_name = "user"
    extra = 0
    can_delete = False
    show_change_link = True
    verbose_name_plural = "Order history"
    fields = ["order_number", "created_at", "grand_total", "payment_method", "payment_status", "status"]
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(User)
class UserAdmin(SummaryChangeListMixin, admin.ModelAdmin):
    list_display = ["customer", "phone", "city", "orders_count", "lifetime_value", "last_order", "user_type",
                    "is_active", "created_at"]
    list_filter = ["user_type", "is_active", "created_at", "city"]
    search_fields = ["full_name", "email", "phone"]
    exclude = ["password"]  # hashed; customers change it from their profile
    readonly_fields = ["created_at", "updated_at"]
    inlines = [AddressInline, CustomerOrderInline]
    date_hierarchy = "created_at"
    list_per_page = 30
    actions = [
        bulk_update_action("activate", "Activate selected accounts", is_active=True),
        bulk_update_action("deactivate", "Deactivate selected accounts", is_active=False),
        export_csv_action("customers", [
            ("Name", "full_name"), ("Email", "email"), ("Phone", "phone"), ("City", "city"),
            ("Orders", lambda u: u._orders), ("Lifetime value", lambda u: u._spent),
            ("Joined", lambda u: timezone.localtime(u.created_at).strftime("%Y-%m-%d")), ("Active", "is_active"),
        ]),
    ]

    def get_queryset(self, request):
        live = ~Q(orders__status="cancelled")
        return super().get_queryset(request).annotate(
            _orders=Count("orders", filter=live, distinct=True),
            _spent=Coalesce(Sum("orders__grand_total", filter=live), Value(0),
                            output_field=DecimalField(max_digits=14, decimal_places=2)),
            _last=Max("orders__created_at"))

    @admin.display(description="Customer", ordering="full_name")
    def customer(self, obj):
        initials = "".join(p[0] for p in obj.full_name.split()[:2]).upper() or "?"
        avatar = (format_html('<img src="{}" class="mmh-avatar" alt="">', obj.image.url) if obj.image
                  else format_html('<span class="mmh-avatar">{}</span>', initials))
        return format_html('<div class="mmh-person">{}<div class="mmh-cell"><strong>{}</strong><small>{}</small></div></div>',
                           avatar, obj.full_name, obj.email)

    @admin.display(description="Orders", ordering="_orders")
    def orders_count(self, obj):
        return obj._orders

    @admin.display(description="Lifetime value", ordering="_spent")
    def lifetime_value(self, obj):
        return rupees(obj._spent)

    @admin.display(description="Last order", ordering="_last")
    def last_order(self, obj):
        return f"{timesince(obj._last).split(',')[0]} ago" if obj._last else "-"

    def get_summary(self, queryset):
        qs = User.objects.filter(pk__in=queryset.values("pk"))
        month = timezone.now() - timedelta(days=30)
        buyers = qs.filter(orders__isnull=False).exclude(orders__status="cancelled").distinct().count()
        return [
            {"label": "Customers", "value": qs.count(), "icon": "fa-users"},
            {"label": "Joined in 30 days", "value": qs.filter(created_at__gte=month).count(), "icon": "fa-user-plus"},
            {"label": "Have ordered", "value": buyers, "icon": "fa-bag-shopping"},
            {"label": "Inactive", "value": qs.filter(is_active=False).count(), "icon": "fa-user-slash", "tone": "muted"},
        ]


@admin.register(Wishlist)
class WishlistAdmin(admin.ModelAdmin):
    list_display = ["user", "product", "added_at"]
    list_filter = ["added_at"]
    search_fields = ["user__full_name", "product__name"]
    list_select_related = ["user", "product"]


class CartItemInline(admin.TabularInline):
    model = CartItem
    extra = 0


@admin.register(Cart)
class CartAdmin(admin.ModelAdmin):
    list_display = ["user", "items_count", "cart_value", "updated_at", "cart_state"]
    inlines = [CartItemInline]
    search_fields = ["user__full_name", "user__email"]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("user").annotate(
            _items=Coalesce(Sum("items__quantity"), 0),
            _value=Coalesce(Sum(ExpressionWrapper(F("items__product__selling_price") * F("items__quantity"),
                                                  output_field=DecimalField(max_digits=14, decimal_places=2))),
                            Value(0), output_field=DecimalField(max_digits=14, decimal_places=2)))

    @admin.display(description="Items", ordering="_items")
    def items_count(self, obj):
        return obj._items

    @admin.display(description="Value", ordering="_value")
    def cart_value(self, obj):
        return rupees(obj._value)

    @admin.display(description="State")
    def cart_state(self, obj):
        if not obj._items:
            return badge("Empty", "muted")
        if obj.updated_at < timezone.now() - timedelta(hours=24):
            return badge("Abandoned", "warning", "fa-clock")
        return badge("Active", "good")


# ----------------------------------------------------------------- orders
class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    can_delete = False
    readonly_fields = ["product", "product_name", "sku", "unit_original_price", "unit_price", "quantity", "gift_message"]

    def has_add_permission(self, request, obj=None):
        return False


class PaymentInline(admin.TabularInline):
    model = Payment
    extra = 0
    can_delete = False
    readonly_fields = ["method", "gateway", "gateway_order_id", "gateway_payment_id", "amount", "status",
                       "failure_reason", "created_at"]

    def has_add_permission(self, request, obj=None):
        return False


class RefundInline(admin.TabularInline):
    model = Refund
    extra = 0
    can_delete = False
    fields = ["created_at", "kind", "reason", "amount", "method", "status", "reference", "open_link"]
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False

    @admin.display(description="")
    def open_link(self, obj):
        if obj.status in ("requested", "failed"):
            return format_html('<a class="mmh-btn mmh-btn--sm" href="{}?refund={}">Review</a>',
                               reverse("admin:order_refund", args=[obj.order_id]), obj.pk)
        return format_html('<a href="{}">Details</a>', reverse("admin:myapp_refund_change", args=[obj.pk]))


REFUND_TONES = {"requested": "warning", "processing": "info", "refunded": "good", "rejected": "muted", "failed": "critical"}


@admin.register(Refund)
class RefundAdmin(admin.ModelAdmin):
    list_display = ["refund_ref", "customer", "reason_col", "amount_col", "method", "status_badge", "created_at", "action"]
    list_display_links = ["refund_ref"]
    list_filter = ["status", "kind", "reason", "method", "created_at"]
    search_fields = ["order__order_number", "order__customer_name", "order__customer_email", "gateway_refund_id", "reference"]
    list_select_related = ["order"]
    date_hierarchy = "created_at"
    readonly_fields = ["order_link", "kind", "reason", "details", "photo_gallery", "amount_requested", "amount", "method",
                       "payout_details", "status", "gateway_refund_id", "reference", "store_note", "failure_reason",
                       "created_at", "processed_at"]
    fieldsets = [
        ("Refund", {"fields": ["order_link", ("status", "kind"), ("amount", "method"), "reason",
                               ("created_at", "processed_at")]}),
        ("From the customer", {"fields": ["details", "photo_gallery", "payout_details", "amount_requested"]}),
        ("Processing", {"fields": ["gateway_refund_id", "reference", "store_note", "failure_reason"]}),
    ]
    actions = [export_csv_action("refunds", [
        ("Order", lambda r: r.order.order_number), ("Customer", lambda r: r.order.customer_name),
        ("Reason", "get_reason_display"), ("Type", "get_kind_display"), ("Amount", "amount"),
        ("Method", "get_method_display"), ("Status", "get_status_display"), ("Razorpay refund", "gateway_refund_id"),
        ("Reference", "reference"), ("Created", lambda r: timezone.localtime(r.created_at).strftime("%Y-%m-%d %H:%M")),
    ])]

    def has_add_permission(self, request):
        return False  # refunds are issued from the order page

    def has_delete_permission(self, request, obj=None):
        return False  # keep the money trail

    def change_view(self, request, object_id, form_url="", extra_context=None):
        refund = Refund.objects.filter(pk=object_id).first()
        if refund and refund.status in ("requested", "failed") and request.user.has_perm("myapp.change_order"):
            return redirect(f"{reverse('admin:order_refund', args=[refund.order_id])}?refund={refund.pk}")
        return super().change_view(request, object_id, form_url, extra_context)

    @admin.display(description="Refund", ordering="created_at")
    def refund_ref(self, obj):
        return two_line(obj.order.order_number, obj.get_kind_display())

    @admin.display(description="Customer", ordering="order__customer_name")
    def customer(self, obj):
        return two_line(obj.order.customer_name, obj.order.customer_email)

    @admin.display(description="Reason", ordering="reason")
    def reason_col(self, obj):
        return obj.get_reason_display()

    @admin.display(description="Amount", ordering="amount")
    def amount_col(self, obj):
        return format_html('<strong class="mmh-num">{}</strong>', rupees(obj.amount)) if obj.amount else "-"

    @admin.display(description="Status", ordering="status")
    def status_badge(self, obj):
        return badge(obj.get_status_display(), REFUND_TONES.get(obj.status, "muted"))

    @admin.display(description="")
    def action(self, obj):
        if obj.status in ("requested", "failed"):
            return format_html('<a class="mmh-btn mmh-btn--sm" href="{}?refund={}">{}</a>',
                               reverse("admin:order_refund", args=[obj.order_id]), obj.pk,
                               "Review" if obj.status == "requested" else "Finish")
        return ""

    @admin.display(description="Order")
    def order_link(self, obj):
        return format_html('<a href="{}">{}</a>', reverse("admin:myapp_order_change", args=[obj.order_id]), obj.order.order_number)

    @admin.display(description="Photos")
    def photo_gallery(self, obj):
        if not obj.photos:
            return "-"
        return format_html_join("", '<a href="{}" target="_blank" rel="noopener"><img src="{}" alt="" style="width:96px;height:96px;object-fit:cover;border-radius:10px;margin:0 8px 8px 0"></a>',
                                ((p.url, p.url) for p in obj.photos))


def _status_action(status, label):
    def action(modeladmin, request, queryset):
        changed, errors = 0, []
        for pk in queryset.values_list("pk", flat=True):
            order, did_change, error = set_order_status(pk, status, request=request)
            if error:
                errors.append(error)
            elif did_change:
                changed += 1
                modeladmin.log_change(request, order, f"Status changed to {order.get_status_display()} (bulk action)")
        if changed:
            modeladmin.message_user(request, f"{changed} order(s) marked {label.lower()} - customers were emailed.",
                                    messages.SUCCESS)
        for error in errors[:5]:
            modeladmin.message_user(request, error, messages.WARNING)
        if not changed and not errors:
            modeladmin.message_user(request, f"The selected orders were already {label.lower()}.", messages.INFO)
    action.short_description = f"Mark selected as {label.lower()}"
    action.__name__ = f"mark_{status}"
    return action


def mark_cod_paid(modeladmin, request, queryset):
    done = 0
    for pk in queryset.values_list("pk", flat=True):
        order, changed = mark_cod_collected(pk)
        if changed:
            done += 1
            modeladmin.log_change(request, order, "Cash on delivery payment recorded")
    skipped = queryset.count() - done
    modeladmin.message_user(request, f"Cash payment recorded for {done} order(s)."
                            + (f" {skipped} skipped (not COD, cancelled or already paid)." if skipped else ""),
                            messages.SUCCESS if done else messages.WARNING)


mark_cod_paid.short_description = "Record cash received (COD)"


@admin.register(Order)
class OrderAdmin(SummaryChangeListMixin, admin.ModelAdmin):
    change_form_template = "admin/myapp/order/change_form.html"
    list_display = ["order_ref", "customer", "placed", "total", "payment", "status_control", "row_tools"]
    list_display_links = ["order_ref"]
    list_filter = ["status", "payment_method", "payment_status", "is_guest", "created_at", "shipping_state"]
    search_fields = ["order_number", "customer_name", "customer_email", "customer_phone", "shipping_city",
                     "shipping_pincode"]
    readonly_fields = ["order_number", "user", "is_guest", "subtotal", "discount_total", "coupon_code", "coupon_discount",
                       "shipping_charge", "grand_total",
                       "created_at", "updated_at"]
    date_hierarchy = "created_at"
    list_per_page = 25
    inlines = [OrderItemInline, PaymentInline, RefundInline]
    fieldsets = [
        ("Order", {"fields": ["order_number", ("user", "is_guest"), "status", ("payment_method", "payment_status"),
                              ("created_at", "updated_at")]}),
        ("Customer", {"fields": ["customer_name", ("customer_email", "customer_phone"), "order_notes"]}),
        ("Ship to", {"fields": [("shipping_name", "shipping_phone"), "shipping_line1", "shipping_line2",
                                "shipping_landmark", ("shipping_city", "shipping_state", "shipping_pincode")]}),
        ("Amounts", {"fields": [("subtotal", "discount_total"), ("coupon_code", "coupon_discount"),
                                ("shipping_charge", "grand_total")]}),
    ]
    actions = [
        _status_action("confirmed", "Confirmed"), _status_action("processing", "Processing"),
        _status_action("shipped", "Shipped"), _status_action("delivered", "Delivered"),
        _status_action("cancelled", "Cancelled"), mark_cod_paid,
        export_csv_action("orders", [
            ("Order", "order_number"), ("Placed", lambda o: timezone.localtime(o.created_at).strftime("%Y-%m-%d %H:%M")),
            ("Customer", "customer_name"), ("Email", "customer_email"), ("Phone", "customer_phone"),
            ("Customer type", "customer_type"), ("Notes", "order_notes"), ("City", "shipping_city"), ("State", "shipping_state"), ("Pincode", "shipping_pincode"),
            ("Items", lambda o: o._units), ("Subtotal", "subtotal"), ("Discount", "discount_total"),
            ("Coupon", "coupon_code"), ("Coupon discount", "coupon_discount"),
            ("Shipping", "shipping_charge"), ("Total", "grand_total"),
            ("Payment method", "get_payment_method_display"), ("Payment status", "get_payment_status_display"),
            ("Status", "get_status_display"),
        ]),
    ]

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(_units=Coalesce(Sum("items__quantity"), 0))

    @admin.display(description="Order", ordering="order_number")
    def order_ref(self, obj):
        items = f"{obj._units} item{'s' if obj._units != 1 else ''}"
        return two_line(obj.order_number, f"{items} · {obj.shipping_city}" if obj.shipping_city else items)

    @admin.display(description="Customer", ordering="customer_name")
    def customer(self, obj):
        if obj.is_guest:
            return format_html('<div class="mmh-cell"><strong>{} {}</strong><small>{} · {}</small></div>',
                               obj.customer_name, badge("Guest", "violet"), obj.customer_email, obj.customer_phone)
        return two_line(obj.customer_name, obj.customer_email)

    @admin.display(description="Placed", ordering="created_at")
    def placed(self, obj):
        local = timezone.localtime(obj.created_at)
        return format_html('<div class="mmh-cell mmh-nowrap"><span>{}</span><small>{} ago</small></div>',
                           local.strftime("%d %b, %I:%M %p").lstrip("0"), timesince(obj.created_at).split(",")[0])

    @admin.display(description="Items", ordering="_units")
    def items_count(self, obj):
        return obj._units

    @admin.display(description="Total", ordering="grand_total")
    def total(self, obj):
        return format_html('<strong class="mmh-num">{}</strong>', rupees(obj.grand_total))

    @admin.display(description="Payment", ordering="payment_status")
    def payment(self, obj):
        icon = "fa-money-bill-wave" if obj.payment_method == "cod" else "fa-credit-card"
        return format_html('<div class="mmh-cell mmh-cell--row"><i class="fa-regular {} mmh-muted" title="{}"></i>{}</div>',
                           icon, obj.get_payment_method_display(),
                           badge(obj.get_payment_status_display(), PAYMENT_TONES.get(obj.payment_status, "muted")))

    @admin.display(description="Status", ordering="status")
    def status_control(self, obj):
        options = format_html_join("", '<option value="{}"{}>{}</option>',
                                   ((k, " selected" if k == obj.status else "", v) for k, v in Order.STATUS_CHOICES))
        return format_html('<select class="mmh-status-select mmh-tone--{}" data-url="{}" data-current="{}" '
                           'aria-label="Status of {}">{}</select>',
                           ORDER_TONES.get(obj.status, "muted"), reverse("admin:order_status", args=[obj.pk]),
                           obj.status, obj.order_number, options)

    @admin.display(description="")
    def row_tools(self, obj):
        return format_html('<a class="mmh-icon-btn" href="{}" target="_blank" title="Print invoice" aria-label="Print invoice">'
                           '<i class="fa-regular fa-print"></i></a>', reverse("admin:order_invoice", args=[obj.pk]))

    def get_summary(self, queryset):
        qs = Order.objects.filter(pk__in=queryset.values("pk"))
        live = qs.exclude(status="cancelled")
        agg = live.aggregate(revenue=Sum("grand_total"), n=Count("id"))
        paid = qs.filter(payment_status__in=Order.PAID_STATES).aggregate(v=Sum("grand_total"))["v"] or 0
        paid -= Refund.objects.filter(order__in=qs, status__in=Refund.COMMITTED).aggregate(v=Sum("amount"))["v"] or 0
        revenue = agg["revenue"] or 0
        return [
            {"label": "Orders", "value": qs.count(), "icon": "fa-bag-shopping"},
            {"label": "Revenue", "value": rupees(revenue), "icon": "fa-indian-rupee-sign"},
            {"label": "Collected", "value": rupees(paid), "icon": "fa-wallet", "tone": "good"},
            {"label": "To collect", "value": rupees(revenue - paid), "icon": "fa-hourglass-half", "tone": "warning"},
            {"label": "Avg. order", "value": rupees(revenue / agg["n"]) if agg["n"] else "-", "icon": "fa-receipt"},
        ]

    def change_view(self, request, object_id, form_url="", extra_context=None):
        extra_context = extra_context or {}
        order = Order.objects.filter(pk=object_id).prefetch_related("items__product__images", "payments").first()
        if order:
            extra_context.update({
                "order_obj": order,
                "order_items": list(order.items.all()),
                "status_tone": ORDER_TONES.get(order.status, "muted"),
                "payment_tone": PAYMENT_TONES.get(order.payment_status, "muted"),
                "steps": self._timeline(order),
                "customer_orders": Order.objects.filter(customer_email__iexact=order.customer_email)
                .exclude(status="cancelled").count(),
                "can_collect": order.payment_method == "cod" and order.status != "cancelled"
                and order.payment_status not in Order.PAID_STATES,
                "can_refund": order.refundable_amount > 0,
                "cancel_reason_label": dict(Refund.REASONS).get(order.cancel_reason, order.cancel_reason),
                "open_refunds": list(order.refunds.filter(status__in=("requested", "failed"))),
            })
        return super().change_view(request, object_id, form_url, extra_context)

    @staticmethod
    def _timeline(order):
        flow = ["pending", "confirmed", "processing", "shipped", "delivered"]
        labels = dict(Order.STATUS_CHOICES)
        if order.status == "cancelled":
            return [{"label": "Placed", "state": "done"}, {"label": "Cancelled", "state": "cancelled"}]
        current = flow.index(order.status)
        return [{"label": "Placed" if s == "pending" else labels[s],
                 "state": "done" if i < current else "current" if i == current else "todo"} for i, s in enumerate(flow)]

    def save_model(self, request, obj, form, change):
        """Emails the customer when the status changes; cancelling here also returns the stock."""
        previous = Order.objects.filter(pk=obj.pk).values_list("status", flat=True).first() if change else None
        if previous is None or previous == obj.status:
            return super().save_model(request, obj, form, change)
        if obj.status == "cancelled":
            obj.status = previous  # save any other edits, then cancel through the shared routine
            super().save_model(request, obj, form, change)
            cancel_order(obj.pk, reason="Cancelled by store", request=request)
            obj.refresh_from_db()
            self.message_user(request, f"{obj.order_number} cancelled, stock returned and the customer notified.")
            if obj.refundable_amount > 0:
                self.message_user(request, format_html('This order was paid - <a href="{}">refund ₹{}</a> when you\'re ready.',
                                                       reverse("admin:order_refund", args=[obj.pk]), obj.refundable_amount),
                                  level=messages.WARNING)
            return None
        super().save_model(request, obj, form, change)
        if previous == "cancelled":
            self.message_user(request, f"{obj.order_number} was re-opened. Its stock was returned when it was "
                                       "cancelled - adjust product stock if needed.", level=messages.WARNING)
        transaction.on_commit(lambda: send_order_status_update(obj, request))
        return None


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ["order", "method", "gateway", "amount_display", "status_badge", "gateway_payment_id", "created_at"]
    list_filter = ["method", "status", "gateway", "created_at"]
    search_fields = ["order__order_number", "gateway_order_id", "gateway_payment_id"]
    date_hierarchy = "created_at"
    list_select_related = ["order"]
    actions = [export_csv_action("payments", [
        ("Order", lambda p: p.order.order_number), ("Method", "get_method_display"), ("Gateway", "gateway"),
        ("Gateway order", "gateway_order_id"), ("Gateway payment", "gateway_payment_id"), ("Amount", "amount"),
        ("Status", "get_status_display"), ("Failure reason", "failure_reason"),
        ("Created", lambda p: timezone.localtime(p.created_at).strftime("%Y-%m-%d %H:%M")),
    ])]

    @admin.display(description="Amount", ordering="amount")
    def amount_display(self, obj):
        return rupees(obj.amount)

    @admin.display(description="Status", ordering="status")
    def status_badge(self, obj):
        return badge(obj.get_status_display(), PAYMENT_TONES.get(obj.status, "muted"))


# ----------------------------------------------------------------- engagement
@admin.register(ProductReview)
class ProductReviewAdmin(admin.ModelAdmin):
    list_display = ["product", "user", "stars", "title", "is_approved", "created_at"]
    list_editable = ["is_approved"]
    list_filter = ["rating", "is_approved", "created_at"]
    search_fields = ["product__name", "user__full_name", "comment"]
    list_select_related = ["product", "user"]
    actions = [bulk_update_action("approve", "Approve selected reviews", is_approved=True),
               bulk_update_action("unapprove", "Hide selected reviews", is_approved=False)]

    @admin.display(description="Rating", ordering="rating")
    def stars(self, obj):
        return format_html('<span class="mmh-stars" title="{} of 5">{}<span class="mmh-stars__off">{}</span></span>',
                           obj.rating, "★" * obj.rating, "★" * (5 - obj.rating))


@admin.register(ContactEnquiry)
class ContactEnquiryAdmin(admin.ModelAdmin):
    list_display = ["subject", "name", "email", "phone", "status_badge", "status", "created_at"]
    list_editable = ["status"]
    list_filter = ["status", "created_at"]
    search_fields = ["name", "email", "subject", "message"]
    date_hierarchy = "created_at"
    actions = [bulk_update_action("mark_in_progress", "Mark selected as in progress", status="in_progress"),
               bulk_update_action("mark_resolved", "Mark selected as resolved", status="resolved"),
               export_csv_action("enquiries", [("Subject", "subject"), ("Name", "name"), ("Email", "email"),
                                               ("Phone", "phone"), ("Message", "message"), ("Status", "get_status_display"),
                                               ("Received", lambda e: timezone.localtime(e.created_at).strftime("%Y-%m-%d %H:%M"))])]

    @admin.display(description="State", ordering="status")
    def status_badge(self, obj):
        return badge(obj.get_status_display(), ENQUIRY_TONES.get(obj.status, "muted"))


@admin.register(NewsletterSubscriber)
class NewsletterSubscriberAdmin(admin.ModelAdmin):
    list_display = ["email", "is_active", "subscribed_at"]
    list_filter = ["is_active", "subscribed_at"]
    search_fields = ["email"]
    actions = [bulk_update_action("unsubscribe", "Unsubscribe selected", is_active=False),
               bulk_update_action("resubscribe", "Re-subscribe selected", is_active=True),
               export_csv_action("subscribers", [("Email", "email"), ("Active", "is_active"),
                                                 ("Subscribed", lambda s: timezone.localtime(s.subscribed_at).strftime("%Y-%m-%d"))])]


# ----------------------------------------------------------------- build your hamper
def photo(obj, size=""):
    if obj.image:
        return format_html('<img src="{}" class="mmh-thumb{}" alt="">', obj.image.url, size)
    return format_html('<span class="mmh-thumb mmh-thumb--empty"><i class="fa-solid fa-image"></i></span>')


def stock_badge(qty):
    if qty == 0:
        return badge("Out of stock", "critical", "fa-circle-xmark")
    if qty <= LOW_STOCK_LEVEL:
        return badge(f"Low · {qty}", "warning", "fa-triangle-exclamation")
    return badge("In stock", "good", "fa-circle-check")


class ContainerForm(forms.ModelForm):
    """Lets the owner tick which gifts and decorations fit this basket, right on the basket page."""

    gift_items = forms.ModelMultipleChoiceField(
        queryset=BuilderItem.objects.filter(kind=BuilderItem.GIFT), required=False, label="Suitable gift items",
        widget=FilteredSelectMultiple("gift items", is_stacked=False),
        help_text="Gift items that fit in this basket. They are listed first in step 2.")
    decor_items = forms.ModelMultipleChoiceField(
        queryset=BuilderItem.objects.filter(kind=BuilderItem.DECOR), required=False, label="Suitable decorations",
        widget=FilteredSelectMultiple("decorations", is_stacked=False),
        help_text="Decorations that suit this basket. They are listed first in step 3.")

    class Meta:
        model = HamperContainer
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            chosen = self.instance.suitable_items.all()
            self.fields["gift_items"].initial = chosen.filter(kind=BuilderItem.GIFT)
            self.fields["decor_items"].initial = chosen.filter(kind=BuilderItem.DECOR)

    def save_suitable(self, container):
        container.suitable_items.set(list(self.cleaned_data.get("gift_items") or [])
                                     + list(self.cleaned_data.get("decor_items") or []))


@admin.register(HamperContainer)
class HamperContainerAdmin(admin.ModelAdmin):
    form = ContainerForm
    list_display = ["container_photo", "container", "kind", "capacity_label", "price", "stock_quantity", "stock_level",
                    "fits", "display_order", "is_active"]
    list_display_links = ["container_photo", "container"]
    list_editable = ["price", "stock_quantity", "display_order", "is_active"]
    list_filter = ["is_active", "kind"]
    search_fields = ["name", "description"]
    prepopulated_fields = {"slug": ("name",)}
    readonly_fields = ["preview"]
    save_on_top = True
    fieldsets = [
        ("Basket / box", {"fields": ["name", "slug", "kind", "description", "image", "preview"]}),
        ("Size & price", {"fields": ["size_label", "capacity", "price", "stock_quantity"]}),
        ("What fits inside", {"fields": ["gift_items", "decor_items"],
                              "description": "Only ticked items can be added to this basket. You can also set this "
                                             "from each gift item or decoration (\"Suitable for\")."}),
        ("Visibility", {"fields": ["display_order", "is_active"]}),
    ]
    actions = [bulk_update_action("activate", "Show selected in the builder", is_active=True),
               bulk_update_action("deactivate", "Hide selected from the builder", is_active=False)]

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            _gifts=Count("suitable_items", filter=Q(suitable_items__kind=BuilderItem.GIFT), distinct=True),
            _decor=Count("suitable_items", filter=Q(suitable_items__kind=BuilderItem.DECOR), distinct=True))

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        form.save_suitable(form.instance)

    @admin.display(description="Photo")
    def container_photo(self, obj):
        return photo(obj)

    @admin.display(description="Preview")
    def preview(self, obj):
        return photo(obj, " mmh-thumb--lg") if obj.pk else "-"

    @admin.display(description="Basket / box", ordering="name")
    def container(self, obj):
        return two_line(obj.name, obj.size_label or obj.get_kind_display())

    @admin.display(description="Holds", ordering="capacity")
    def capacity_label(self, obj):
        return f"{obj.capacity} gifts" if obj.capacity else "No limit"

    @admin.display(description="Stock level", ordering="stock_quantity")
    def stock_level(self, obj):
        return stock_badge(obj.stock_quantity)

    @admin.display(description="Suitable items")
    def fits(self, obj):
        return two_line(f"{obj._gifts} gifts", f"{obj._decor} decorations")


class BuilderItemAdmin(SummaryChangeListMixin, admin.ModelAdmin):
    kind = BuilderItem.GIFT
    list_display = ["item_photo", "item", "category", "price", "stock_quantity", "stock_level", "fits",
                    "max_per_hamper", "is_featured", "is_active"]
    list_display_links = ["item_photo", "item"]
    list_editable = ["price", "stock_quantity", "max_per_hamper", "is_featured", "is_active"]
    list_filter = ["is_active", "is_featured", "suitable_containers", "category"]
    search_fields = ["name", "category", "description"]
    filter_horizontal = ["suitable_containers"]
    readonly_fields = ["preview"]
    save_on_top = True
    list_per_page = 40
    fieldsets = [
        (None, {"fields": ["name", "category", "description", "image", "preview"]}),
        ("Price & stock", {"fields": ["price", "stock_quantity", "max_per_hamper"]}),
        ("Suitable baskets", {"fields": ["suitable_containers"],
                              "description": "Tick every basket / box this fits. It is listed first for those "
                                             "baskets and can't be added to any other."}),
        ("Visibility", {"fields": ["is_featured", "display_order", "is_active"]}),
    ]

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(_fits=Count("suitable_containers", distinct=True))

    def save_model(self, request, obj, form, change):
        obj.kind = self.kind
        super().save_model(request, obj, form, change)

    def get_actions(self, request):
        actions = super().get_actions(request)
        for container in HamperContainer.objects.all()[:12]:
            for add in (True, False):
                name = f"{'fit' if add else 'unfit'}_{container.pk}"
                verb = "Mark as suitable for" if add else "Remove from"
                actions[name] = (self._suitable_action(container, add), name, f"{verb}: {container.name}")
        return actions

    @staticmethod
    def _suitable_action(container, add):
        def action(modeladmin, request, queryset):
            (container.suitable_items.add if add else container.suitable_items.remove)(*queryset)
            modeladmin.message_user(request, f"{queryset.count()} item(s) updated for {container.name}.",
                                    messages.SUCCESS)
        return action

    @admin.display(description="Photo")
    def item_photo(self, obj):
        return photo(obj)

    @admin.display(description="Preview")
    def preview(self, obj):
        return photo(obj, " mmh-thumb--lg") if obj.pk else "-"

    @admin.display(description="Item", ordering="name")
    def item(self, obj):
        return two_line(obj.name, obj.description[:60] if obj.description else "")

    @admin.display(description="Stock level", ordering="stock_quantity")
    def stock_level(self, obj):
        return stock_badge(obj.stock_quantity)

    @admin.display(description="Fits", ordering="_fits")
    def fits(self, obj):
        if not obj._fits:
            return badge("No basket", "warning", "fa-triangle-exclamation")
        return badge(f"{obj._fits} basket{'s' if obj._fits != 1 else ''}", "info", "fa-basket-shopping")

    def get_summary(self, queryset):
        qs = BuilderItem.objects.filter(pk__in=queryset.values("pk"))
        return [
            {"label": "Items", "value": qs.count(), "icon": "fa-gift"},
            {"label": "Units in stock", "value": qs.aggregate(v=Sum("stock_quantity"))["v"] or 0,
             "icon": "fa-boxes-stacked"},
            {"label": "Not in any basket", "value": qs.filter(suitable_containers=None).count(),
             "icon": "fa-basket-shopping", "tone": "warning"},
            {"label": "Out of stock", "value": qs.filter(stock_quantity=0).count(), "icon": "fa-box-open",
             "tone": "critical"},
        ]


@admin.register(GiftItem)
class GiftItemAdmin(BuilderItemAdmin):
    kind = BuilderItem.GIFT


@admin.register(DecorItem)
class DecorItemAdmin(BuilderItemAdmin):
    kind = BuilderItem.DECOR


class CustomHamperLineInline(admin.TabularInline):
    model = CustomHamperLine
    extra = 0
    can_delete = False
    fields = ["item", "kind", "quantity", "unit_price"]
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False

    @admin.display(description="Type")
    def kind(self, obj):
        return obj.item.get_kind_display()

    @admin.display(description="Price")
    def unit_price(self, obj):
        return rupees(obj.item.price)


@admin.register(CustomHamper)
class CustomHamperAdmin(admin.ModelAdmin):
    list_display = ["__str__", "owner", "container", "pieces", "hamper_total", "status_badge", "order_link", "created_at"]
    list_filter = ["status", "container", "created_at"]
    search_fields = ["user__email", "user__first_name", "order__order_number", "message"]
    date_hierarchy = "created_at"
    inlines = [CustomHamperLineInline]
    fields = ["container", "user", "session_key", "message", "status", "order", "created_at"]
    readonly_fields = fields

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("user", "container", "order").prefetch_related(
            "lines__item")

    @admin.display(description="Customer")
    def owner(self, obj):
        return str(obj.user) if obj.user else badge("Guest", "violet")

    @admin.display(description="Items")
    def pieces(self, obj):
        return sum(line.quantity for line in obj.lines.all())

    @admin.display(description="Total")
    def hamper_total(self, obj):
        return rupees(obj.total)

    @admin.display(description="Status", ordering="status")
    def status_badge(self, obj):
        return badge(obj.get_status_display(), "good" if obj.status == "ordered" else "warning")

    @admin.display(description="Order")
    def order_link(self, obj):
        if not obj.order_id:
            return "-"
        return format_html('<a href="{}">{}</a>', reverse("admin:myapp_order_change", args=[obj.order_id]),
                           obj.order.order_number)


# --------------------------------------------------------------------------- #
# Coupons
# --------------------------------------------------------------------------- #
class CouponRedemptionInline(admin.TabularInline):
    model = CouponRedemption
    extra = 0
    can_delete = False
    fields = ["order_link", "customer", "discount", "created_at"]
    readonly_fields = fields
    verbose_name_plural = "Used on these orders"

    def has_add_permission(self, request, obj=None):
        return False

    @admin.display(description="Order")
    def order_link(self, obj):
        return format_html('<a href="{}">{}</a>', reverse("admin:myapp_order_change", args=[obj.order_id]),
                           obj.order.order_number)

    @admin.display(description="Customer")
    def customer(self, obj):
        return obj.user.full_name if obj.user else f"{obj.email} (guest)"


class CouponForm(forms.ModelForm):
    class Meta:
        model = Coupon
        fields = "__all__"
        widgets = {"customers": FilteredSelectMultiple("customers", is_stacked=False)}


@admin.register(Coupon)
class CouponAdmin(admin.ModelAdmin):
    form = CouponForm
    list_display = ["code_cell", "offer", "rules", "validity", "used", "state"]
    list_display_links = ["code_cell"]
    list_filter = ["is_active", "discount_type", "is_public", "first_order_only"]
    search_fields = ["code", "title", "description"]
    inlines = [CouponRedemptionInline]
    actions = ["activate", "deactivate"]
    fieldsets = [
        ("Coupon", {"fields": ["code", "title", "description", "is_active"]}),
        ("Discount", {"fields": ["discount_type", ("value", "max_discount"), "min_order_amount"],
                      "description": "Percentage: value 10 = 10% off (optionally capped). Flat: value 200 = ₹200 off. "
                                     "Free delivery: removes the delivery charge (value is ignored)."}),
        ("When", {"fields": [("valid_from", "valid_until")]}),
        ("Who can use it", {"fields": ["is_public", "customers", "first_order_only",
                                       ("usage_limit", "per_customer_limit")]}),
    ]

    def get_inlines(self, request, obj=None):
        return self.inlines if obj is not None else []  # nothing to list on a brand-new coupon

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            _uses=Count("redemptions", distinct=True), _people=Count("customers", distinct=True),
            _saved=Coalesce(Sum("redemptions__discount"), Value(0), output_field=DecimalField()))

    @admin.display(description="Code", ordering="code")
    def code_cell(self, obj):
        return two_line(obj.code, obj.title)

    @admin.display(description="Offer")
    def offer(self, obj):
        return obj.offer_label

    @admin.display(description="Rules")
    def rules(self, obj):
        bits = []
        if obj.min_order_amount:
            bits.append(f"Min {rupees(obj.min_order_amount)}")
        if obj._people:
            bits.append(f"{obj._people} customer{'s' if obj._people != 1 else ''} only")
        if obj.first_order_only:
            bits.append("First order")
        if not obj.is_public:
            bits.append("Hidden")
        return " · ".join(bits) or "Anyone"

    @admin.display(description="Valid", ordering="valid_until")
    def validity(self, obj):
        start = timezone.localtime(obj.valid_from).strftime("%d %b %Y")
        end = timezone.localtime(obj.valid_until).strftime("%d %b %Y") if obj.valid_until else "no end date"
        return two_line(f"from {start}", f"until {end}")

    @admin.display(description="Used", ordering="_uses")
    def used(self, obj):
        limit = f" / {obj.usage_limit}" if obj.usage_limit else ""
        return two_line(f"{obj._uses}{limit}", f"{rupees(obj._saved)} given")

    @admin.display(description="Status", ordering="is_active")
    def state(self, obj):
        now = timezone.now()
        if not obj.is_active:
            return badge("Off", "muted")
        if obj.valid_until and obj.valid_until <= now:
            return badge("Expired", "critical")
        if obj.valid_from > now:
            return badge("Scheduled", "violet")
        if obj.usage_limit and obj._uses >= obj.usage_limit:
            return badge("Used up", "warning")
        return badge("Live", "good")

    @admin.action(description="Switch on selected coupons")
    def activate(self, request, queryset):
        self.message_user(request, f"{queryset.update(is_active=True)} coupon(s) switched on.")

    @admin.action(description="Switch off selected coupons")
    def deactivate(self, request, queryset):
        self.message_user(request, f"{queryset.update(is_active=False)} coupon(s) switched off.")

    def delete_model(self, request, obj):
        if obj.redemptions.exists():
            obj.is_active = False
            obj.save(update_fields=["is_active"])
            self.message_user(request, f"{obj.code} has been used on orders, so it was switched off instead of "
                                       "deleted (order history keeps it).", messages.WARNING)
            return
        super().delete_model(request, obj)
