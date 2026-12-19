"""
Make My Hamper - data model.

Catalogue:   HamperType, Occasion, Event, Recipient, Collection, Product, ProductImage
Navigation:  NavMenu, NavMenuLink (drives the secondary navigation bar)
Customers:   User (session-based, hashed passwords), Address, Wishlist, Cart, CartItem
Sales:       Order, OrderItem, Payment
Engagement:  ProductReview, ContactEnquiry, NewsletterSubscriber
"""
import secrets
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.contrib.auth.hashers import check_password, identify_hasher, make_password
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.utils import timezone
from django.db import models
from django.db.models import Q
from django.utils.html import format_html
from django.utils.text import slugify

phone_validator = RegexValidator(r"^[6-9]\d{9}$", "Enter a valid 10-digit Indian mobile number.")
pincode_validator = RegexValidator(r"^\d{6}$", "Enter a valid 6-digit pincode.")
money_validator = MinValueValidator(Decimal("0.00"))


def unique_slug(instance, value, field="slug"):
    """Build a slug from `value` that is unique for the instance's model."""
    base = slugify(value)[:200] or "item"
    slug, n = base, 2
    model = instance.__class__
    while model.objects.filter(**{field: slug}).exclude(pk=instance.pk).exists():
        slug = f"{base}-{n}"
        n += 1
    return slug


# --------------------------------------------------------------------------- #
# Customers
# --------------------------------------------------------------------------- #
class User(models.Model):
    """Store customer. Authentication stays session based (request.session['login_id'])."""

    full_name = models.CharField(max_length=200)
    email = models.EmailField(unique=True)
    phone = models.CharField(max_length=10, unique=True, validators=[phone_validator])
    password = models.CharField(max_length=128)
    user_type = models.CharField(max_length=50, choices=[("customer", "Customer"), ("admin", "Admin")], default="customer")
    image = models.ImageField(upload_to="profile", null=True, blank=True)
    city = models.CharField(max_length=100, blank=True)
    is_active = models.BooleanField(default=True)
    email_verified_at = models.DateTimeField(null=True, blank=True, help_text="Set when the customer confirms a 6-digit email code.")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Customer"

    def __str__(self):
        return self.full_name

    def set_password(self, raw_password):
        self.password = make_password(raw_password)

    def check_password(self, raw_password):
        """Checks a hashed password; also accepts (and upgrades) legacy plaintext passwords."""
        try:
            identify_hasher(self.password)
        except ValueError:
            if self.password and self.password == raw_password:
                self.set_password(raw_password)
                self.save(update_fields=["password"])
                return True
            return False
        return check_password(raw_password, self.password)


class Address(models.Model):
    ADDRESS_TYPES = [("home", "Home"), ("work", "Work"), ("other", "Other")]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="addresses")
    full_name = models.CharField(max_length=200)
    phone = models.CharField(max_length=10, validators=[phone_validator])
    line1 = models.CharField("Address line 1", max_length=255)
    line2 = models.CharField("Address line 2", max_length=255, blank=True)
    landmark = models.CharField(max_length=120, blank=True)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=100)
    pincode = models.CharField(max_length=6, validators=[pincode_validator])
    address_type = models.CharField(max_length=10, choices=ADDRESS_TYPES, default="home")
    is_default = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-is_default", "-created_at"]
        verbose_name_plural = "Addresses"

    def __str__(self):
        return f"{self.full_name}, {self.city} - {self.pincode}"

    def save(self, *args, **kwargs):
        if self.is_default:
            Address.objects.filter(user=self.user, is_default=True).exclude(pk=self.pk).update(is_default=False)
        elif not Address.objects.filter(user=self.user).exclude(pk=self.pk).exists():
            self.is_default = True
        super().save(*args, **kwargs)

    @property
    def one_line(self):
        parts = [self.line1, self.line2, self.landmark, self.city, self.state, self.pincode]
        return ", ".join(p for p in parts if p)


# --------------------------------------------------------------------------- #
# Catalogue taxonomy
# --------------------------------------------------------------------------- #
class Taxonomy(models.Model):
    name = models.CharField(max_length=120, unique=True)
    slug = models.SlugField(max_length=140, unique=True, blank=True)
    description = models.TextField(blank=True)
    image = models.ImageField(upload_to="taxonomy", blank=True)
    display_order = models.PositiveIntegerField(default=0)
    show_in_menu = models.BooleanField(default=True, help_text="List in the navigation dropdown.")
    show_on_home = models.BooleanField(default=False, help_text="Show as a card on the homepage.")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    url_prefix = ""

    class Meta:
        abstract = True
        ordering = ["display_order", "name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(self, self.name)
        super().save(*args, **kwargs)

    @property
    def url(self):
        return f"/{self.url_prefix}/{self.slug}"

    def thumbnail(self):
        if self.image:
            return format_html('<img src="{}" style="width:60px;height:60px;object-fit:cover;border-radius:8px">', self.image.url)
        return "-"


class HamperType(Taxonomy):
    url_prefix = "hamper-type"

    class Meta(Taxonomy.Meta):
        verbose_name = "Hamper type"


class Occasion(Taxonomy):
    url_prefix = "occasion"

    class Meta(Taxonomy.Meta):
        verbose_name = "Gifting occasion"


class Event(Taxonomy):
    url_prefix = "event"

    class Meta(Taxonomy.Meta):
        verbose_name = "Event"


class Recipient(Taxonomy):
    url_prefix = "for"
    home_label = models.CharField(max_length=60, blank=True, help_text='Card label on the homepage, e.g. "For Father".')

    class Meta(Taxonomy.Meta):
        verbose_name = "Gift for (recipient)"
        verbose_name_plural = "Gift for (recipients)"

    @property
    def label(self):
        return self.home_label or f"For {self.name}"


class Collection(Taxonomy):
    RULE_MANUAL = "manual"
    RULES = [
        (RULE_MANUAL, "Only hampers added to this collection"),
        ("trending", "All trending hampers"),
        ("featured", "All featured hampers"),
        ("new_arrival", "All new arrivals"),
        ("best_deal", "Hampers with the highest discounts"),
        ("price", "Hampers priced at or below the maximum price"),
    ]
    url_prefix = "collection"
    rule = models.CharField(max_length=20, choices=RULES, default=RULE_MANUAL,
                            help_text="Hampers added manually are always included as well.")
    max_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, validators=[money_validator],
                                    help_text="Used by the price rule (selling price ≤ this amount).")
    min_discount = models.PositiveIntegerField(default=15, validators=[MaxValueValidator(95)],
                                               help_text="Used by the best-deal rule (discount % ≥ this).")

    class Meta(Taxonomy.Meta):
        verbose_name = "Gift collection"

    def clean(self):
        if self.rule == "price" and not self.max_price:
            raise ValidationError({"max_price": "A maximum price is required for price-based collections."})

    def filter_products(self, queryset):
        rule_q = Q(collections=self)
        if self.rule == "trending":
            rule_q |= Q(is_trending=True)
        elif self.rule == "featured":
            rule_q |= Q(is_featured=True)
        elif self.rule == "new_arrival":
            rule_q |= Q(is_new_arrival=True)
        elif self.rule == "price" and self.max_price:
            rule_q |= Q(selling_price__lte=self.max_price)
        elif self.rule == "best_deal":
            # discount % >= min_discount  <=>  selling <= original * (1 - d/100)
            factor = Decimal(100 - self.min_discount) / Decimal(100)
            rule_q |= Q(selling_price__lte=models.F("original_price") * factor) & Q(selling_price__lt=models.F("original_price"))
        return queryset.filter(rule_q).distinct()


# --------------------------------------------------------------------------- #
# Products
# --------------------------------------------------------------------------- #
class ActiveProductManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(is_active=True)


class Product(models.Model):
    name = models.CharField("Hamper name", max_length=200)
    slug = models.SlugField(max_length=220, unique=True, blank=True)
    sku = models.CharField("SKU", max_length=40, unique=True, blank=True)
    short_description = models.CharField(max_length=255)
    description = models.TextField()
    hamper_contents = models.TextField(blank=True, help_text="One item per line.")
    specifications = models.TextField(blank=True, help_text='One per line as "Label: Value", e.g. "Box size: 12 x 10 in".')
    highlights = models.TextField(blank=True, help_text="One highlight per line.")
    customization_options = models.TextField(blank=True, help_text="One option per line, e.g. Personalised message card.")
    is_personalizable = models.BooleanField(default=False, help_text="Allow customers to add a gift message.")
    delivery_info = models.TextField(blank=True, help_text="Leave blank to use the standard delivery information.")

    original_price = models.DecimalField(max_digits=10, decimal_places=2, validators=[money_validator])
    selling_price = models.DecimalField(max_digits=10, decimal_places=2, validators=[money_validator])
    stock_quantity = models.PositiveIntegerField(default=0)

    hamper_types = models.ManyToManyField(HamperType, blank=True, related_name="products")
    occasions = models.ManyToManyField(Occasion, blank=True, related_name="products")
    events = models.ManyToManyField(Event, blank=True, related_name="products")
    recipients = models.ManyToManyField(Recipient, blank=True, related_name="products")
    collections = models.ManyToManyField(Collection, blank=True, related_name="products")

    is_featured = models.BooleanField(default=False)
    is_trending = models.BooleanField(default=False)
    is_new_arrival = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = models.Manager()
    active = ActiveProductManager()

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Hamper"
        constraints = [
            models.CheckConstraint(condition=Q(selling_price__lte=models.F("original_price")),
                                   name="product_selling_lte_original"),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        if self.selling_price is not None and self.original_price is not None and self.selling_price > self.original_price:
            raise ValidationError({"selling_price": "Selling price cannot be higher than the original price."})

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(self, self.name)
        if not self.sku:
            self.sku = unique_slug(self, "MMH-" + self.name[:12], field="sku").upper()[:40]
        super().save(*args, **kwargs)

    @property
    def url(self):
        return f"/hamper/{self.slug}"

    @property
    def discount_amount(self):
        return max(self.original_price - self.selling_price, Decimal("0"))

    @property
    def discount_percent(self):
        if not self.original_price or self.selling_price >= self.original_price:
            return 0
        pct = (self.discount_amount / self.original_price * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        return int(pct)

    @property
    def in_stock(self):
        return self.stock_quantity > 0

    @property
    def low_stock(self):
        return 0 < self.stock_quantity <= 5

    @property
    def primary_image(self):
        images = list(self.images.all())  # uses prefetch_related cache when available
        for img in images:
            if img.is_primary:
                return img
        return images[0] if images else None

    @property
    def image_url(self):
        img = self.primary_image
        return img.image.url if img else "/static/assets/img/hampers/placeholder-hamper.jpg"

    @property
    def gallery(self):
        """All photos, primary first (uses the prefetch cache; no extra query per product)."""
        images = list(self.images.all())
        images.sort(key=lambda i: (not i.is_primary, i.display_order, i.id))
        return images

    @staticmethod
    def _lines(text):
        return [line.strip(" -•\t") for line in (text or "").splitlines() if line.strip(" -•\t")]

    @property
    def contents_list(self):
        return self._lines(self.hamper_contents)

    @property
    def highlights_list(self):
        return self._lines(self.highlights)

    @property
    def customization_list(self):
        return self._lines(self.customization_options)

    @property
    def specifications_list(self):
        specs = []
        for line in self._lines(self.specifications):
            label, _, value = line.partition(":")
            specs.append((label.strip(), value.strip()) if value else ("", label.strip()))
        return specs

    def product_photo(self):
        img = self.primary_image
        if img:
            return format_html('<img src="{}" style="width:70px;height:70px;object-fit:cover;border-radius:8px">', img.image.url)
        return "-"
    product_photo.short_description = "Photo"


class ProductImage(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField(upload_to="products")
    alt_text = models.CharField(max_length=200, blank=True)
    is_primary = models.BooleanField(default=False)
    display_order = models.PositiveIntegerField(default=0)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-is_primary", "display_order", "id"]
        constraints = [
            models.UniqueConstraint(fields=["product"], condition=Q(is_primary=True), name="one_primary_image_per_product"),
        ]

    def __str__(self):
        return self.alt_text or f"Image of {self.product}"

    def save(self, *args, **kwargs):
        if not self.alt_text:
            self.alt_text = self.product.name
        if self.is_primary:
            ProductImage.objects.filter(product=self.product, is_primary=True).exclude(pk=self.pk).update(is_primary=False)
        elif not ProductImage.objects.filter(product=self.product, is_primary=True).exclude(pk=self.pk).exists():
            self.is_primary = True
        super().save(*args, **kwargs)


# --------------------------------------------------------------------------- #
# Navigation
# --------------------------------------------------------------------------- #
class NavMenu(models.Model):
    """A top-level tab in the secondary navigation bar."""

    SOURCES = [
        ("custom", "Custom links (below)"),
        ("occasion", "Gifting occasions"),
        ("event", "Events"),
        ("hamper_type", "Hamper types"),
        ("recipient", "Gift for (recipients)"),
        ("collection", "Gift collections"),
    ]
    title = models.CharField(max_length=60)
    url = models.CharField(max_length=200, help_text="Direct path, e.g. /shop")
    source = models.CharField(max_length=20, choices=SOURCES, default="custom",
                              help_text="Where dropdown items come from. Taxonomy items marked 'show in menu' are used.")
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["display_order", "id"]
        verbose_name = "Navigation tab"

    def __str__(self):
        return self.title


class NavMenuLink(models.Model):
    menu = models.ForeignKey(NavMenu, on_delete=models.CASCADE, related_name="links")
    title = models.CharField(max_length=80)
    url = models.CharField(max_length=200)
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["display_order", "id"]
        verbose_name = "Navigation link"

    def __str__(self):
        return self.title


# --------------------------------------------------------------------------- #
# Wishlist & cart
# --------------------------------------------------------------------------- #
class Wishlist(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="wishlists")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="wishlisted_by")
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-added_at"]
        constraints = [models.UniqueConstraint(fields=["user", "product"], name="unique_wishlist_item")]

    def __str__(self):
        return f"{self.user.full_name} - {self.product.name}"


class Cart(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="cart")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Cart of {self.user}"


class CartItem(models.Model):
    MAX_QUANTITY = 10

    cart = models.ForeignKey(Cart, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="cart_items")
    quantity = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1), MaxValueValidator(MAX_QUANTITY)])
    gift_message = models.CharField(max_length=300, blank=True)
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["added_at"]
        constraints = [
            models.UniqueConstraint(fields=["cart", "product"], name="unique_cart_product"),
            models.CheckConstraint(condition=Q(quantity__gte=1), name="cart_item_quantity_gte_1"),
        ]

    def __str__(self):
        return f"{self.quantity} x {self.product}"

    @property
    def line_total(self):
        return self.product.selling_price * self.quantity

    @property
    def line_original_total(self):
        return self.product.original_price * self.quantity


# --------------------------------------------------------------------------- #
# Orders & payments
# --------------------------------------------------------------------------- #
class Order(models.Model):
    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("confirmed", "Confirmed"),
        ("processing", "Processing"),
        ("shipped", "Shipped"),
        ("delivered", "Delivered"),
        ("cancelled", "Cancelled"),
    ]
    PAYMENT_METHODS = [("cod", "Cash on Delivery"), ("online", "Online Payment")]
    PAYMENT_STATUS = [("pending", "Pending"), ("paid", "Paid"), ("failed", "Failed"),
                      ("partially_refunded", "Partly refunded"), ("refunded", "Refunded")]
    PAID_STATES = ("paid", "partially_refunded", "refunded")  # money was received at some point
    REFUND_WINDOW_HOURS = 48  # problems must be reported this soon after delivery
    CANCELLABLE = ("pending", "confirmed")

    order_number = models.CharField(max_length=24, unique=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="orders")
    is_guest = models.BooleanField("Guest checkout", default=False, db_index=True,
                                   help_text="Placed without an account - contact the customer using the details below.")
    access_key = models.CharField(max_length=40, blank=True, editable=False,
                                  help_text="Secret used in the order link emailed to the customer.")

    # customer & delivery snapshot (kept even if the address is later edited or deleted)
    customer_name = models.CharField(max_length=200)
    customer_email = models.EmailField()
    customer_phone = models.CharField(max_length=10)
    shipping_name = models.CharField(max_length=200)
    shipping_phone = models.CharField(max_length=10)
    shipping_line1 = models.CharField(max_length=255)
    shipping_line2 = models.CharField(max_length=255, blank=True)
    shipping_landmark = models.CharField(max_length=120, blank=True)
    shipping_city = models.CharField(max_length=100)
    shipping_state = models.CharField(max_length=100)
    shipping_pincode = models.CharField(max_length=6)
    order_notes = models.CharField(max_length=500, blank=True)

    subtotal = models.DecimalField(max_digits=12, decimal_places=2, help_text="Total at original prices.")
    discount_total = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"))
    shipping_charge = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    coupon_code = models.CharField(max_length=30, blank=True, help_text="Coupon used on this order, if any.")
    coupon_discount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"),
                                          help_text="Amount taken off by the coupon (included in the total).")
    grand_total = models.DecimalField(max_digits=12, decimal_places=2)

    payment_method = models.CharField(max_length=10, choices=PAYMENT_METHODS)
    payment_status = models.CharField(max_length=20, choices=PAYMENT_STATUS, default="pending")
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="pending")
    cancel_reason = models.CharField(max_length=20, blank=True, help_text="Why the customer cancelled.")
    cancel_note = models.TextField(blank=True, help_text="The customer's own words when cancelling.")
    delivered_at = models.DateTimeField(null=True, blank=True, editable=False,
                                        help_text="When the order was marked Delivered (starts the 48-hour problem-report window).")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.CheckConstraint(condition=Q(grand_total__gte=0), name="order_total_gte_0")]

    def __str__(self):
        return self.order_number

    def save(self, *args, **kwargs):
        if self.status == "delivered" and self.delivered_at is None:
            self.delivered_at = timezone.now()
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = list(kwargs["update_fields"]) + ["delivered_at"]
        if not self.access_key:
            self.access_key = secrets.token_urlsafe(24)
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = list(kwargs["update_fields"]) + ["access_key"]
        super().save(*args, **kwargs)

    @property
    def customer_type(self):
        return "Guest" if self.is_guest else "Registered"

    @property
    def can_cancel(self):
        """Customers may cancel (or, for paid orders, ask to cancel) until packing starts."""
        # one request at a time, and no new request once the store has declined one
        return (self.status in self.CANCELLABLE and self.payment_status not in ("partially_refunded", "refunded")
                and not self.refunds.filter(kind="cancellation", status__in=("requested", "rejected")).exists())

    @property
    def cancel_needs_review(self):
        """Paid orders are only cancelled (and refunded) after the store reviews the request."""
        return self.payment_status in ("paid", "partially_refunded")

    @property
    def pending_cancellation(self):
        return self.refunds.filter(kind="cancellation", status="requested").first()

    @property
    def paid_amount(self):
        return self.grand_total if self.payment_status in self.PAID_STATES else Decimal("0")

    @property
    def refunded_amount(self):
        """Money already returned or on its way (refunds that are processing count, so nothing is refunded twice)."""
        return self.refunds.filter(status__in=Refund.COMMITTED).aggregate(v=models.Sum("amount"))["v"] or Decimal("0")

    @property
    def refundable_amount(self):
        return max(self.paid_amount - self.refunded_amount, Decimal("0"))

    @property
    def open_refund_request(self):
        return self.refunds.filter(status="requested").first()

    @property
    def problem_report_deadline(self):
        if self.status != "delivered":
            return None
        return (self.delivered_at or self.updated_at) + timedelta(hours=self.REFUND_WINDOW_HOURS)

    @property
    def can_report_problem(self):
        """Delivered within the last 48 hours, no request waiting, and fewer than 3 reports so far."""
        deadline = self.problem_report_deadline
        return bool(deadline and timezone.now() <= deadline and self.payment_status != "refunded"
                    and not self.refunds.filter(status="requested").exists()
                    and self.refunds.filter(kind="request").count() < 3)

    @property
    def awaiting_online_payment(self):
        return self.payment_method == "online" and self.payment_status in ("pending", "failed") and self.status != "cancelled"

    @property
    def shipping_address(self):
        parts = [self.shipping_line1, self.shipping_line2, self.shipping_landmark,
                 self.shipping_city, self.shipping_state, self.shipping_pincode]
        return ", ".join(p for p in parts if p)


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, related_name="order_items")
    product_name = models.CharField(max_length=200)
    sku = models.CharField(max_length=40)
    unit_original_price = models.DecimalField(max_digits=10, decimal_places=2)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    gift_message = models.CharField(max_length=300, blank=True)
    # custom hampers (Build Your Hamper): the build, and a snapshot of what went inside
    custom_hamper = models.ForeignKey("CustomHamper", on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name="order_items")
    details = models.TextField(blank=True, help_text="Contents of a custom hamper, one per line.")

    def __str__(self):
        return f"{self.quantity} x {self.product_name}"

    @property
    def details_list(self):
        return [line for line in self.details.splitlines() if line.strip()]

    @property
    def line_total(self):
        return self.unit_price * self.quantity


class Payment(models.Model):
    """A payment attempt. Card / UPI details are never stored - only gateway reference ids."""

    STATUS = [("created", "Created"), ("success", "Success"), ("failed", "Failed")]
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="payments")
    method = models.CharField(max_length=10, choices=Order.PAYMENT_METHODS)
    gateway = models.CharField(max_length=30, blank=True, help_text="e.g. razorpay")
    gateway_order_id = models.CharField(max_length=100, blank=True)
    gateway_payment_id = models.CharField(max_length=100, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=10, choices=STATUS, default="created")
    failure_reason = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.order} - {self.get_status_display()}"


class Refund(models.Model):
    """Money going back to a customer: an automatic refund for a cancelled prepaid order, a refund the
    store issues from the admin, or a customer's problem report (damaged / wrong / missing items)."""

    KINDS = [("cancellation", "Cancellation request"), ("request", "Problem report"), ("store", "Issued by store")]
    REASONS = [
        ("changed_mind", "Changed my mind"),
        ("ordered_by_mistake", "Ordered by mistake"),
        ("wrong_details", "Wrong address, date or hamper chosen"),
        ("delivery_time", "Delivery won't arrive in time"),
        ("better_price", "Found a better option"),
        ("occasion_cancelled", "The occasion was cancelled"),
        ("damaged", "Hamper arrived damaged"),
        ("spoiled", "Food item spoiled or expired"),
        ("wrong_item", "Wrong hamper or item"),
        ("missing_item", "Item missing from the hamper"),
        ("late_delivery", "Delivered too late for the occasion"),
        ("not_delivered", "Hamper not delivered"),
        ("cancelled", "Order cancelled"),
        ("duplicate", "Charged twice"),
        ("other", "Something else"),
    ]
    CUSTOMER_REASONS = ("damaged", "spoiled", "wrong_item", "missing_item", "late_delivery", "other")
    CANCEL_REASONS = ("wrong_details", "delivery_time", "better_price",
                      "occasion_cancelled", "other")
    PHOTO_REASONS = ("damaged", "spoiled", "wrong_item", "missing_item")  # need photo proof
    STATUS = [
        ("requested", "Requested"),      # customer report waiting for the store
        ("processing", "Processing"),    # approved; Razorpay is sending the money back
        ("refunded", "Refunded"),
        ("rejected", "Not approved"),
        ("failed", "Failed"),            # gateway refused - the store must retry or refund manually
    ]
    COMMITTED = ("processing", "refunded")
    METHODS = [("razorpay", "Razorpay (original payment method)"), ("manual", "UPI / bank transfer")]

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="refunds")
    payment = models.ForeignKey(Payment, on_delete=models.SET_NULL, null=True, blank=True, related_name="refunds")
    kind = models.CharField(max_length=15, choices=KINDS, default="store")
    reason = models.CharField(max_length=20, choices=REASONS, default="other")
    details = models.TextField(blank=True, help_text="What the customer told us.")
    photo1 = models.ImageField(upload_to="refunds/", blank=True)
    photo2 = models.ImageField(upload_to="refunds/", blank=True)
    photo3 = models.ImageField(upload_to="refunds/", blank=True)
    amount_requested = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"),
                                 help_text="Amount refunded (or to refund).")
    method = models.CharField(max_length=10, choices=METHODS, default="razorpay")
    payout_details = models.CharField("Customer's UPI / bank details", max_length=200, blank=True,
                                      help_text="Where to send a manual refund (Cash on Delivery orders).")
    status = models.CharField(max_length=12, choices=STATUS, default="requested", db_index=True)
    gateway_refund_id = models.CharField(max_length=100, blank=True, db_index=True)
    reference = models.CharField("Transfer reference / UTR", max_length=100, blank=True)
    store_note = models.CharField("Message to customer", max_length=300, blank=True,
                                  help_text="Shown to the customer, e.g. why a request was not approved.")
    failure_reason = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.CheckConstraint(condition=Q(amount__gte=0), name="refund_amount_gte_0")]

    def __str__(self):
        return f"Refund for {self.order} - {self.get_status_display()}"

    @property
    def photos(self):
        return [p for p in (self.photo1, self.photo2, self.photo3) if p]

    @property
    def customer_status(self):
        """One-line status for the customer."""
        if self.status == "requested" and self.kind == "cancellation":
            return ("We're reviewing your cancellation request - we reply within 1 business day. "
                    "Your order is on hold until then.")
        if self.status == "requested":
            return "We're reviewing your request - we reply within 1 business day."
        if self.status == "rejected" and self.kind == "cancellation":
            return "Cancellation not approved - your order will continue as normal." + (f" {self.store_note}" if self.store_note else "")
        if self.status == "processing":
            return "Refund approved and on its way to your original payment method (usually 5-7 business days; UPI is often faster)."
        if self.status == "refunded":
            where = "your original payment method" if self.method == "razorpay" else "your UPI / bank account"
            return f"Refunded to {where}" + (f" on {timezone.localtime(self.processed_at):%d %b %Y}." if self.processed_at else ".")
        if self.status == "rejected":
            return "This request was not approved." + (f" {self.store_note}" if self.store_note else "")
        return "We're sorting out this refund - our team will contact you."


# --------------------------------------------------------------------------- #
# Engagement
# --------------------------------------------------------------------------- #
class ProductReview(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="reviews")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="reviews")
    rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    title = models.CharField(max_length=120, blank=True)
    comment = models.TextField()
    is_approved = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["user", "product"], name="one_review_per_user_product"),
            models.CheckConstraint(condition=Q(rating__gte=1) & Q(rating__lte=5), name="review_rating_1_to_5"),
        ]

    def __str__(self):
        return f"{self.product} - {self.rating}★ by {self.user}"


class ContactEnquiry(models.Model):
    STATUS = [("new", "New"), ("in_progress", "In progress"), ("resolved", "Resolved")]
    name = models.CharField(max_length=120)
    email = models.EmailField()
    phone = models.CharField(max_length=15, blank=True)
    subject = models.CharField(max_length=200)
    message = models.TextField()
    status = models.CharField(max_length=12, choices=STATUS, default="new")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "Contact enquiries"

    def __str__(self):
        return f"{self.subject} ({self.name})"


class NewsletterSubscriber(models.Model):
    email = models.EmailField(unique=True)
    is_active = models.BooleanField(default=True)
    subscribed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-subscribed_at"]

    def __str__(self):
        return self.email


# --------------------------------------------------------------------------- #
# Build Your Hamper - customers pick a basket, gift items and decorations
# --------------------------------------------------------------------------- #
class HamperContainer(models.Model):
    """Step 1: the basket / box the custom hamper is built in."""

    KINDS = [("basket", "Basket"), ("box", "Box"), ("tray", "Tray"), ("bag", "Bag"), ("crate", "Crate")]

    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, unique=True, blank=True)
    kind = models.CharField(max_length=10, choices=KINDS, default="basket")
    description = models.CharField(max_length=255, blank=True)
    image = models.ImageField(upload_to="builder/containers", blank=True)
    size_label = models.CharField("Size", max_length=60, blank=True, help_text='e.g. "Large · 14 x 10 in"')
    capacity = models.PositiveSmallIntegerField(
        default=8, help_text="Maximum number of gift items (pieces) that fit. 0 = no limit. Decorations don't count.")
    price = models.DecimalField(max_digits=10, decimal_places=2, validators=[money_validator])
    stock_quantity = models.PositiveIntegerField(default=10)
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["display_order", "price", "name"]
        verbose_name = "basket / box"
        verbose_name_plural = "baskets & boxes"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(self, self.name)
        super().save(*args, **kwargs)

    @property
    def image_url(self):
        return self.image.url if self.image else "/static/assets/img/hampers/placeholder-hamper.jpg"


class BuilderItem(models.Model):
    """Steps 2 and 3: gift items that go inside, and decorations for the outside."""

    GIFT, DECOR = "gift", "decor"
    KINDS = [(GIFT, "Gift item"), (DECOR, "Decoration")]

    kind = models.CharField(max_length=6, choices=KINDS, default=GIFT, db_index=True)
    name = models.CharField(max_length=150)
    category = models.CharField(max_length=60, blank=True,
                                help_text='Used for the filter chips, e.g. "Chocolates", "Snacks", "Florals", "Wrapping".')
    description = models.CharField(max_length=255, blank=True)
    image = models.ImageField(upload_to="builder/items", blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2, validators=[money_validator])
    stock_quantity = models.PositiveIntegerField(default=20)
    max_per_hamper = models.PositiveSmallIntegerField(default=5, validators=[MinValueValidator(1)],
                                                      help_text="Most a customer can add to one hamper.")
    suitable_containers = models.ManyToManyField(
        HamperContainer, blank=True, related_name="suitable_items", verbose_name="suitable for",
        help_text="Baskets / boxes this fits. Suitable items are listed first, and only they can be added.")
    is_featured = models.BooleanField(default=False, help_text="Show near the top of the list.")
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["display_order", "name"]
        verbose_name = "builder item"

    def __str__(self):
        return self.name

    @property
    def image_url(self):
        return self.image.url if self.image else "/static/assets/img/hampers/placeholder-hamper.jpg"


class GiftItemManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(kind=BuilderItem.GIFT)


class DecorItemManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(kind=BuilderItem.DECOR)


class GiftItem(BuilderItem):
    objects = GiftItemManager()

    class Meta:
        proxy = True
        verbose_name = "gift item"


class DecorItem(BuilderItem):
    objects = DecorItemManager()

    class Meta:
        proxy = True
        verbose_name = "decoration"


class CustomHamper(models.Model):
    """A hamper a customer built. Lives in the cart (status "cart") until the order is placed."""

    STATUS = [("cart", "In cart"), ("ordered", "Ordered")]

    user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True, related_name="custom_hampers")
    session_key = models.CharField(max_length=40, blank=True, db_index=True, help_text="Guest's browser session.")
    container = models.ForeignKey(HamperContainer, on_delete=models.CASCADE, related_name="custom_hampers")
    message = models.CharField("card message", max_length=300, blank=True)
    status = models.CharField(max_length=8, choices=STATUS, default="cart", db_index=True)
    order = models.ForeignKey("Order", on_delete=models.SET_NULL, null=True, blank=True, related_name="custom_hampers")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Custom hamper #{self.pk} ({self.container})"

    @property
    def total(self):
        return self.container.price + sum((line.item.price * line.quantity for line in self.lines.all()), Decimal("0"))

    def contents(self):
        """Human-readable lines used for the cart, order snapshot and invoice."""
        rows = [f"{self.container.get_kind_display()}: {self.container.name}"]
        lines = sorted(self.lines.all(), key=lambda line: (line.item.kind == BuilderItem.DECOR, line.id))
        for line in lines:  # gift items first, then decorations
            label = "Decoration" if line.item.kind == BuilderItem.DECOR else "Item"
            rows.append(f"{label}: {line.item.name}" + (f" x {line.quantity}" if line.quantity > 1 else ""))
        return rows


class CustomHamperLine(models.Model):
    custom_hamper = models.ForeignKey(CustomHamper, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey(BuilderItem, on_delete=models.CASCADE, related_name="hamper_lines")
    quantity = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(1)])

    class Meta:
        ordering = ["item__kind", "id"]


# --------------------------------------------------------------------------- #
# Coupons - created in the admin panel, applied in the cart or at checkout
# --------------------------------------------------------------------------- #
class Coupon(models.Model):
    TYPES = [("percent", "Percentage off"), ("fixed", "Flat amount off (₹)"), ("free_shipping", "Free delivery")]

    code = models.CharField(max_length=30, unique=True,
                            help_text="What customers type, e.g. WELCOME10. Letters, numbers, - and _ only; "
                                      "saved in capitals.")
    title = models.CharField(max_length=120, help_text="Shown to customers, e.g. '10% off your first hamper'.")
    description = models.CharField(max_length=255, blank=True, help_text="Optional fine print shown under the title.")
    discount_type = models.CharField(max_length=15, choices=TYPES, default="percent")
    value = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"),
                                validators=[MinValueValidator(Decimal("0"))],
                                help_text="Percent (1-100) or rupees, depending on the type. Not used for free delivery.")
    max_discount = models.DecimalField("Maximum discount (₹)", max_digits=10, decimal_places=2, null=True, blank=True,
                                       validators=[MinValueValidator(Decimal("0"))],
                                       help_text="Cap for percentage coupons, e.g. 10% off up to ₹300. Leave empty for no cap.")
    min_order_amount = models.DecimalField("Minimum order (₹)", max_digits=10, decimal_places=2, default=Decimal("0"),
                                           validators=[MinValueValidator(Decimal("0"))],
                                           help_text="Cart value (after product discounts, before delivery) needed to use it.")
    valid_from = models.DateTimeField(default=timezone.now)
    valid_until = models.DateTimeField(null=True, blank=True, help_text="Leave empty to never expire.")
    is_active = models.BooleanField(default=True, help_text="Untick to switch the coupon off immediately.")
    is_public = models.BooleanField("Show in available coupons", default=True,
                                    help_text="List it in the cart and checkout so customers can tap to apply. "
                                              "Untick for secret codes you share yourself.")
    customers = models.ManyToManyField(User, blank=True, related_name="coupons",
                                       help_text="Leave empty so everyone can use it. Pick customers to make it "
                                                 "a personal coupon only they can use (shown in their cart).")
    first_order_only = models.BooleanField(default=False, help_text="Only for customers who haven't ordered before.")
    usage_limit = models.PositiveIntegerField("Total uses allowed", null=True, blank=True,
                                              help_text="Across all customers. Leave empty for unlimited.")
    per_customer_limit = models.PositiveIntegerField("Uses per customer", default=1, validators=[MinValueValidator(1)])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.code

    def clean(self):
        from django.core.exceptions import ValidationError
        import re
        self.code = (self.code or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9_-]{3,30}", self.code):
            raise ValidationError({"code": "Use 3-30 letters, numbers, - or _ (no spaces)."})
        if self.discount_type == "percent" and not (0 < self.value <= 100):
            raise ValidationError({"value": "Enter a percentage between 1 and 100."})
        if self.discount_type == "fixed" and self.value <= 0:
            raise ValidationError({"value": "Enter the amount in rupees to take off."})
        if self.valid_until and self.valid_from and self.valid_until <= self.valid_from:
            raise ValidationError({"valid_until": "The end date must be after the start date."})

    def save(self, *args, **kwargs):
        self.code = (self.code or "").strip().upper()
        super().save(*args, **kwargs)

    @property
    def offer_label(self):
        if self.discount_type == "free_shipping":
            return "Free delivery"
        if self.discount_type == "percent":
            label = f"{self.value.normalize():f}% off"
            return label + (f" (up to ₹{self.max_discount:,.0f})" if self.max_discount else "")
        return f"₹{self.value:,.0f} off"


class CouponRedemption(models.Model):
    """One use of a coupon. Deleted when the order is cancelled, so the use is given back."""

    coupon = models.ForeignKey(Coupon, on_delete=models.PROTECT, related_name="redemptions")
    order = models.OneToOneField(Order, on_delete=models.CASCADE, related_name="coupon_redemption")
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="coupon_redemptions")
    email = models.EmailField(db_index=True)
    discount = models.DecimalField(max_digits=12, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.coupon.code} on {self.order.order_number}"
