import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import urllib.error
import urllib.request
from decimal import Decimal
from urllib.parse import quote

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.hashers import make_password
from django.contrib.staticfiles import finders
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, F, Q, Sum
from django.db.models.functions import Coalesce
from django.core.cache import cache
from django.core import signing
from django.template.loader import render_to_string
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .emails import (password_reset_token, send_contact_alert, send_newsletter_confirm, send_order_confirmation, send_password_reset_email,
                     site_url)
from .models import (Address, Refund, BuilderItem, CartItem, Collection, ContactEnquiry, Event, HamperType, NewsletterSubscriber,
                     Occasion, Order, OrderItem, Payment, Product, ProductReview, Recipient, User, Wishlist)
from . import builder
from . import coupons, otp, throttle
from .images import is_real_image
from .orders import cancel_order, mark_order_paid, mark_payment_failed
from .utils import (add_to_cart, cart_items, cart_summary, find_cart_item, get_cart, get_current_user,
                    get_product_or_none, guest_cart_data, guest_wishlist_ids, login_required, login_session,
                    logout_session, save_guest_wishlist,
                    clamp_int, parse_decimal, parse_int, product_queryset, recently_viewed, referer_path,
                    refresh_session_hash, remember_viewed, safe_next_url, save_guest_cart, shipping_for)

logger = logging.getLogger(__name__)

PHONE_RE = re.compile(r"^[6-9]\d{9}$")
PINCODE_RE = re.compile(r"^[1-9]\d{5}$")  # Indian pincodes never start with 0


def clean_phone(value):
    """Accepts '98765 43210', '+91-98765-43210', '098765 43210' ... and returns the 10 digits."""
    digits = re.sub(r"\D", "", str(value or ""))[:15]
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits
PRODUCTS_PER_PAGE = 12

SORT_OPTIONS = [
    ("latest", "Latest"),
    ("popular", "Popularity"),
    ("price_asc", "Price: Low to High"),
    ("price_desc", "Price: High to Low"),
    ("discount", "Biggest Discount"),
]
PRICE_RANGES = [
    ("", "399", "Under ₹399"),
    ("400", "799", "₹400 - ₹799"),
    ("800", "1499", "₹800 - ₹1,499"),
    ("1500", "2999", "₹1,500 - ₹2,999"),
    ("3000", "", "₹3,000 & above"),
]
TAXONOMY_KINDS = {
    # kind: (model, GET parameter, product relation, page heading, listing url)
    "occasion": (Occasion, "occasion", "occasions", "Gifting Occasions", "/occasion"),
    "event": (Event, "event", "events", "Events", "/event"),
    "hamper_type": (HamperType, "type", "hamper_types", "Types of Hamper", "/hamper-types"),
    "recipient": (Recipient, "for", "recipients", "Gift For", "/for"),
    "collection": (Collection, "collection", "collections", "Gift Collections", "/collections"),
}


def not_found(request, exception=None, message="The page you're looking for has moved, sold out, or never existed."):
    """Custom 404: used for unknown URLs (handler404, and NotFoundPageMiddleware while DEBUG is on)
    and for missing hampers, orders and pages inside views."""
    try:
        products = product_queryset()
        suggestions = list(products.filter(is_trending=True)[:4]) or list(products.filter(is_featured=True)[:4]) \
            or list(products[:4])
    except Exception:  # the 404 page must never fail
        suggestions = []
    words = re.sub(r"[^a-z0-9]+", " ", request.path.lower()).split()
    guess = " ".join(w for w in words if not w.isdigit() and len(w) > 2)[:60]
    response = render(request, "404.html", {"message": message, "suggestions": suggestions,
                                            "search_guess": guess, "requested_path": request.path[:120]},
                      status=404)
    response.is_custom_404 = True
    return response


def clean(value, max_length=None):
    value = (value or "").strip()
    return value[:max_length] if max_length else value


# --------------------------------------------------------------------------- #
# Home & static pages
# --------------------------------------------------------------------------- #
HOME_VIDEO_STATIC = "assets/video/hamper-packing.mp4"
MARQUEE_MIN_ITEMS = 10


def home_video_url():
    """URL of the hamper-packing background video, or "" when none is available.

    A HOME_VIDEO_URL setting (e.g. a CDN link) wins; otherwise the file is picked up from
    static/assets/video/hamper-packing.mp4 once it has been added. Without either, the
    section falls back to its poster image instead of requesting a missing file.
    """
    configured = getattr(settings, "HOME_VIDEO_URL", "")
    if configured:
        return configured
    return f"{settings.STATIC_URL}{HOME_VIDEO_STATIC}" if finders.find(HOME_VIDEO_STATIC) else ""


def marquee_items(queryset):
    """Active categories as {name, url}, repeated so one marquee group is wider than the screen."""
    items = [{"name": item.name, "url": item.url} for item in queryset]
    if not items:
        return []
    repeated = list(items)
    while len(repeated) < MARQUEE_MIN_ITEMS:
        repeated += items
    return repeated


def index(request):
    products = product_queryset()
    trending = list(products.filter(is_trending=True)[:4]) or list(products.filter(is_featured=True)[:4])
    budget_collections = []
    for collection in Collection.objects.filter(is_active=True, rule="price", show_in_menu=True).order_by("max_price"):
        collection.product_count = collection.filter_products(Product.active.all()).count()
        budget_collections.append(collection)

    context = {
        "home_occasions": Occasion.objects.filter(is_active=True, show_on_home=True)[:6],
        "home_hamper_types": HamperType.objects.filter(is_active=True, show_on_home=True)[:6],
        "trending_products": trending,
        "home_recipients": Recipient.objects.filter(is_active=True, show_on_home=True)[:6],
        "home_collections": Collection.objects.filter(is_active=True, show_on_home=True)[:4],
        "budget_collections": budget_collections,
        "personalized_type": HamperType.objects.filter(is_active=True, slug="personalized-hamper").first(),
        "testimonials": ProductReview.objects.filter(is_approved=True, rating__gte=4)
                                             .select_related("user", "product")[:6],
        "marquee_types": marquee_items(HamperType.objects.filter(is_active=True)),
        "marquee_occasions": marquee_items(Occasion.objects.filter(is_active=True)),
        "home_video": home_video_url(),
    }
    return render(request, "index.html", context)


def about(request):
    return render(request, "about.html")


def contact(request):
    form = {}
    errors = {}
    if request.method == "POST":
        form = {key: clean(request.POST.get(key), limit) for key, limit in
                (("name", 120), ("email", 254), ("phone", 20), ("subject", 200), ("message", 3000))}
        form["phone"] = clean_phone(form["phone"]) if form["phone"] else ""
        if len(form["name"]) < 2:
            errors["name"] = "Please enter your name."
        try:
            validate_email(form["email"])
        except ValidationError:
            errors["email"] = "Please enter a valid email address."
        if form["phone"] and not PHONE_RE.match(form["phone"]):
            errors["phone"] = "Please enter a valid 10-digit mobile number."
        if len(form["subject"]) < 3:
            errors["subject"] = "Please add a subject."
        if len(form["message"]) < 10:
            errors["message"] = "Please tell us a little more (at least 10 characters)."
        if request.POST.get("website"):  # hidden field only bots fill in
            messages.success(request, "Thank you for reaching out! Our gifting team will get back to you within 24 hours.")
            return redirect("/contact")
        if not errors and not throttle.allow([("contact-ip", throttle.client_ip(request), 3),
                                              ("contact-email", form["email"], 3)], 10 * 60):
            messages.error(request, "You've sent a few messages already. Please wait a few minutes, "
                                    "or call / WhatsApp us for anything urgent.")
            return render(request, "contact.html", {"form": form, "errors": errors})
        if not errors:
            send_contact_alert(ContactEnquiry.objects.create(**form), request)
            messages.success(request, "Thank you for reaching out! Our gifting team will get back to you within 24 hours.")
            return redirect("/contact")
        messages.error(request, "Please correct the highlighted fields.")
    else:
        user = get_current_user(request)
        if user:
            form = {"name": user.full_name, "email": user.email, "phone": user.phone}
        subject = clean(request.GET.get("subject"), 200)
        if subject:
            form["subject"] = subject
    return render(request, "contact.html", {"form": form, "errors": errors})


@require_POST
def newsletter_subscribe(request):
    email = clean(request.POST.get("email"), 254).lower()
    back = redirect(referer_path(request))
    if request.POST.get("website"):  # honeypot
        return back
    try:
        validate_email(email)
    except ValidationError:
        messages.error(request, "Please enter a valid email address to subscribe.")
        return back
    subscriber = NewsletterSubscriber.objects.filter(email=email).first()
    if subscriber and subscriber.is_active:
        messages.success(request, "You're already subscribed - thank you!")
        return back
    if not throttle.allow([("newsletter-ip", throttle.client_ip(request), 5),
                           ("newsletter-email", email, 2)], 60 * 60):
        messages.error(request, "Please check your inbox for the confirmation email we already sent, "
                                "or try again later.")
        return back
    if subscriber is None:
        subscriber = NewsletterSubscriber.objects.create(email=email, is_active=False)
    token = signing.dumps(email, salt=NEWSLETTER_SALT)
    send_newsletter_confirm(email, request.build_absolute_uri(f"/newsletter/confirm/{token}"), request)
    messages.success(request, "Almost done! We've emailed you a link - tap it to confirm your subscription.")
    return back


NEWSLETTER_SALT = "newsletter-confirm"


def newsletter_confirm(request, token):
    try:
        email = signing.loads(token, salt=NEWSLETTER_SALT, max_age=7 * 24 * 3600)
    except signing.BadSignature:
        messages.error(request, "That confirmation link is invalid or has expired. Please subscribe again.")
        return redirect("/")
    NewsletterSubscriber.objects.update_or_create(email=email, defaults={"is_active": True})
    messages.success(request, "You're subscribed! Watch your inbox for new collections and gifting ideas.")
    return redirect("/")


def privacy_policy(request):
    return render(request, "privacy.html")


def terms(request):
    return render(request, "terms.html")


def return_policy(request):
    return render(request, "return.html")


# --------------------------------------------------------------------------- #
# Catalogue: listing, filtering, taxonomy pages
# --------------------------------------------------------------------------- #
def _selected(request, param):
    return [s for s in request.GET.getlist(param) if s]


def filter_products(request, preset_kind=None, preset_obj=None):
    """Applies every shop filter from the query string and returns (queryset, applied-filter dict)."""
    qs = Product.active.all()
    applied = {}

    query = clean(request.GET.get("q"), 100)
    if query:
        # matches the hamper itself, what's inside it, and every gift category it belongs to
        matches = qs.filter(Q(name__icontains=query) | Q(short_description__icontains=query) |
                            Q(hamper_contents__icontains=query) | Q(sku__iexact=query) |
                            Q(hamper_types__name__icontains=query) | Q(occasions__name__icontains=query) |
                            Q(recipients__name__icontains=query) | Q(events__name__icontains=query) |
                            Q(collections__name__icontains=query))
        qs = Product.active.filter(id__in=matches.values("id"))
        applied["q"] = query

    tab = request.GET.get("tab")
    if tab == "new":
        qs = qs.filter(is_new_arrival=True)
    elif tab == "featured":
        qs = qs.filter(is_featured=True)
    elif tab == "trending":
        qs = qs.filter(is_trending=True)
    applied["tab"] = tab if tab in ("new", "featured", "trending") else ""

    for kind, (model, param, relation, _heading, _url) in TAXONOMY_KINDS.items():
        slugs = _selected(request, param)
        if preset_kind == kind and preset_obj is not None:
            slugs = [preset_obj.slug]  # a category page always shows only its own category
        if not slugs:
            applied[param] = []
            continue
        if kind == "collection":
            ids = set()
            for collection in model.objects.filter(slug__in=slugs, is_active=True):
                ids.update(collection.filter_products(Product.active.all()).values_list("id", flat=True))
            qs = qs.filter(id__in=ids)
        else:
            qs = qs.filter(id__in=Product.objects.filter(**{f"{relation}__slug__in": slugs}).values("id"))
        applied[param] = slugs

    min_price = parse_decimal(request.GET.get("min_price")) if request.GET.get("min_price") else None
    max_price = parse_decimal(request.GET.get("max_price")) if request.GET.get("max_price") else None
    if min_price is not None and max_price is not None and min_price > max_price:
        min_price, max_price = max_price, min_price  # "1000 - 500" means 500 to 1000
    if min_price is not None:
        qs = qs.filter(selling_price__gte=min_price)
    if max_price is not None:
        qs = qs.filter(selling_price__lte=max_price)
    applied["min_price"] = "" if min_price is None else str(int(min_price))
    applied["max_price"] = "" if max_price is None else str(int(max_price))

    availability = request.GET.get("availability")
    if availability == "in_stock":
        qs = qs.filter(stock_quantity__gt=0)
    elif availability == "out_of_stock":
        qs = qs.filter(stock_quantity=0)
    applied["availability"] = availability if availability in ("in_stock", "out_of_stock") else ""

    sort = request.GET.get("sort") or "latest"
    if sort == "price_asc":
        qs = qs.order_by("selling_price", "-created_at")
    elif sort == "price_desc":
        qs = qs.order_by("-selling_price", "-created_at")
    elif sort == "popular":
        qs = qs.annotate(popularity=Coalesce(
            Sum("order_items__quantity", filter=~Q(order_items__order__status="cancelled")), 0)
        ).order_by("-popularity", "-is_trending", "-created_at")
    elif sort == "discount":
        qs = qs.annotate(saving=F("original_price") - F("selling_price")).order_by("-saving", "-created_at")
    else:
        sort = "latest"
        qs = qs.order_by("-created_at")
    applied["sort"] = sort
    return qs.prefetch_related("images"), applied


def _render_shop(request, title, subtitle="", preset_kind=None, preset_obj=None, banner_image=None, breadcrumb=None):
    qs, applied = filter_products(request, preset_kind, preset_obj)
    page = Paginator(qs, PRODUCTS_PER_PAGE).get_page(request.GET.get("page"))

    params = request.GET.copy()
    params.pop("page", None)
    price_params = params.copy()
    for key in ("min_price", "max_price"):
        price_params.pop(key, None)
    sidebar = []
    for kind, (model, param, _relation, heading, _url) in TAXONOMY_KINDS.items():
        if kind == preset_kind:
            continue
        options = [{"slug": o.slug, "name": o.name, "checked": o.slug in applied.get(param, [])}
                   for o in model.objects.filter(is_active=True, show_in_menu=True)]
        if options:
            sidebar.append({"param": param, "heading": heading, "options": options,
                            "open": any(o["checked"] for o in options)})

    active_price = f'{applied["min_price"]}-{applied["max_price"]}'
    context = {
        "page_title": title,
        "page_subtitle": subtitle,
        "banner_image": banner_image,
        "breadcrumb": breadcrumb or [],
        "page_obj": page,
        "products": page.object_list,
        "total_results": page.paginator.count,
        "applied": applied,
        "sidebar_filters": sidebar,
        "sort_options": SORT_OPTIONS,
        "price_ranges": [{"min": lo, "max": hi, "label": label, "checked": active_price == f"{lo}-{hi}"}
                         for lo, hi, label in PRICE_RANGES],
        "querystring": params.urlencode(),
        "price_querystring": price_params.urlencode(),
        "has_filters": any(applied.get(k) for k in ("q", "tab", "min_price", "max_price", "availability"))
                       or any(applied.get(p) for _m, p, *_ in TAXONOMY_KINDS.values()),
        "base_path": request.path,
    }
    return render(request, "shop-grid.html", context)


def shop(request):
    titles = {"new": ("New Arrivals", "Fresh hampers, just added to our shelves."),
              "featured": ("Featured Hampers", "Our most-loved hampers, handpicked for you."),
              "trending": ("Trending Hampers", "The hampers everyone is loving right now.")}
    title, subtitle = titles.get(request.GET.get("tab"), ("All Hampers", "Thoughtfully curated hampers for every person and every moment."))
    if request.GET.get("q"):
        title, subtitle = f'Search results for "{clean(request.GET.get("q"), 100)}"', ""
    return _render_shop(request, title, subtitle, breadcrumb=[("Shop", "/shop")])


def _taxonomy_shop(request, kind, slug):
    model, _param, _relation, heading, listing_url = TAXONOMY_KINDS[kind]
    obj = model.objects.filter(slug=slug, is_active=True).first()
    if obj is None:
        return not_found(request, message="This gift category is no longer available.")
    title = obj.label if kind == "recipient" else obj.name
    if kind == "occasion":
        title = f"{obj.name} Hampers"
    elif kind == "collection" and obj.rule == "price":
        title = f"Gifts {obj.name}"
    return _render_shop(request, title, obj.description, kind, obj,
                        banner_image=obj.image.url if obj.image else None,
                        breadcrumb=[(heading, listing_url), (obj.name, obj.url)])


def occasion_shop(request, slug):
    return _taxonomy_shop(request, "occasion", slug)


def event_shop(request, slug):
    return _taxonomy_shop(request, "event", slug)


def hamper_type_shop(request, slug):
    return _taxonomy_shop(request, "hamper_type", slug)


def recipient_shop(request, slug):
    return _taxonomy_shop(request, "recipient", slug)


def collection_shop(request, slug):
    return _taxonomy_shop(request, "collection", slug)


def _taxonomy_listing(request, kind, subtitle):
    model, _param, relation, heading, listing_url = TAXONOMY_KINDS[kind]
    items = list(model.objects.filter(is_active=True, show_in_menu=True))
    for item in items:
        if kind == "collection":
            item.product_count = item.filter_products(Product.active.all()).count()
        else:
            item.product_count = getattr(item, "products").filter(is_active=True).count()
    return render(request, "category.html", {"page_title": heading, "page_subtitle": subtitle,
                                             "items": items, "kind": kind, "listing_url": listing_url,
                                             "breadcrumb": [(heading, listing_url)]})


def category(request):
    """Legacy /category page - now lists the hamper types."""
    return _taxonomy_listing(request, "hamper_type", "Find the hamper style that suits them best.")


def occasion_list(request):
    return _taxonomy_listing(request, "occasion", "Find the perfect gift for every occasion.")


def event_list(request):
    return _taxonomy_listing(request, "event", "Hampers for celebrations big and small.")


def hamper_type_list(request):
    return _taxonomy_listing(request, "hamper_type", "Explore our hampers by what's inside.")


def recipient_list(request):
    return _taxonomy_listing(request, "recipient", "Who are you celebrating?")


def collection_list(request):
    return _taxonomy_listing(request, "collection", "Collections made for you.")


# --------------------------------------------------------------------------- #
# Product details & reviews
# --------------------------------------------------------------------------- #
def product_detail(request, slug):
    product = get_product_or_none(slug=slug)
    if product is None:
        return not_found(request, message="This hamper is no longer available. Explore our other hampers instead.")

    related = list(product_queryset()
                   .filter(Q(hamper_types__in=product.hamper_types.all()) | Q(occasions__in=product.occasions.all()))
                   .exclude(id=product.id).distinct().order_by("-is_trending", "-created_at")[:4])
    if len(related) < 4:
        exclude = [product.id] + [p.id for p in related]
        related += list(product_queryset().exclude(id__in=exclude).order_by("-is_trending", "-created_at")[:4 - len(related)])

    reviews = product.reviews.filter(is_approved=True).select_related("user")
    rating = reviews.aggregate(avg=Avg("rating"), count=Count("id"))
    user = get_current_user(request)
    can_review = False
    if user:
        has_ordered = _bought(user, product)
        can_review = has_ordered and not product.reviews.filter(user=user).exists()

    context = {
        "product": product,
        "images": product.gallery,
        "related_products": related,
        "recently_viewed": recently_viewed(request, exclude_id=product.id)[:4],
        "reviews": reviews[:10],
        "rating_avg": round(rating["avg"] or 0, 1),
        "rating_count": rating["count"],
        "can_review": can_review,
        "max_quantity": min(product.stock_quantity, CartItem.MAX_QUANTITY),
        "delivery_info": product.delivery_info or settings.STANDARD_DELIVERY_INFO,
    }
    remember_viewed(request, product)
    return render(request, "shop-single.html", context)


def shopsingle(request, id):
    """Legacy /shopsingle/<id> links redirect to the slug-based URL."""
    product = get_product_or_none(id=id)
    if product is None:
        return not_found(request)
    return redirect(product.url, permanent=True)


def _bought(user, product):
    """Verified purchase: an order for this hamper that was paid online or has been delivered."""
    return OrderItem.objects.filter(order__user=user, product=product).filter(
        Q(order__status="delivered") | Q(order__payment_status="paid")
    ).exclude(order__status="cancelled").exists()


@require_POST
@login_required
def submit_review(request, id):
    product = get_product_or_none(id=id)
    if product is None:
        return not_found(request)
    user = request.customer
    if not _bought(user, product):
        messages.error(request, "You can review a hamper once your order has been paid for or delivered.")
        return redirect(product.url)
    rating = parse_int(request.POST.get("rating"), minimum=1, maximum=5)
    comment = clean(request.POST.get("comment"), 2000)
    if rating is None or len(comment) < 10:
        messages.error(request, "Please choose a rating and write at least 10 characters.")
        return redirect(product.url + "#reviews")
    if product.reviews.filter(user=user).exists():
        messages.info(request, "You have already reviewed this hamper.")
        return redirect(product.url + "#reviews")
    try:
        with transaction.atomic():  # savepoint: a double-click race can't break the request
            ProductReview.objects.create(user=user, product=product, rating=rating,
                                         title=clean(request.POST.get("title"), 120), comment=comment)
    except IntegrityError:
        messages.info(request, "You have already reviewed this hamper.")
    else:
        messages.success(request, "Thank you for sharing your experience!")
    return redirect(product.url + "#reviews")


# --------------------------------------------------------------------------- #
# Wishlist
# --------------------------------------------------------------------------- #
class _GuestWishlistEntry:
    """Same shape as a Wishlist row for the template; id is the product id for guests."""

    def __init__(self, product):
        self.id = product.id
        self.product = product


def wishlist(request):
    """Signed-in customers see their saved wishlist; guests see the hampers saved in this browser."""
    user = get_current_user(request)
    if user:
        items = Wishlist.objects.filter(user=user, product__is_active=True) \
                                .select_related("product").prefetch_related("product__images")
    else:
        ids = guest_wishlist_ids(request)
        products = {p.id: p for p in Product.objects.filter(id__in=ids, is_active=True).prefetch_related("images")}
        items = [_GuestWishlistEntry(products[i]) for i in reversed(ids) if i in products]
    return render(request, "wishlist.html", {"wishlist_items": items, "guest": not user})


@require_POST
def wishlist_add(request, id):
    product = get_product_or_none(id=id)
    if product is None:
        messages.error(request, "This hamper is no longer available.")
        return redirect(referer_path(request))
    user = get_current_user(request)
    if user:
        _, created = Wishlist.objects.get_or_create(user=user, product=product)
    else:
        ids = guest_wishlist_ids(request)
        created = product.id not in ids
        save_guest_wishlist(request, ids + [product.id])
    if created:
        messages.success(request, f"{product.name} added to your wishlist.")
    else:
        messages.info(request, f"{product.name} is already in your wishlist.")
    return redirect(referer_path(request, "/wishlist"))


@require_POST
def wishlist_toggle(request, id):
    user = get_current_user(request)
    if user:
        deleted, _ = Wishlist.objects.filter(user=user, product_id=id).delete()
    else:
        ids = guest_wishlist_ids(request)
        deleted = id in ids
        if deleted:
            save_guest_wishlist(request, [i for i in ids if i != id])
    if deleted:
        messages.success(request, "Removed from your wishlist.")
        return redirect(referer_path(request, "/wishlist"))
    return wishlist_add(request, id)


@require_POST
def wishlist_remove(request, id):
    user = get_current_user(request)
    if user:
        Wishlist.objects.filter(user=user, id=id).delete()
    else:  # guests: id is the product id
        save_guest_wishlist(request, [i for i in guest_wishlist_ids(request) if i != id])
    messages.success(request, "Hamper removed from your wishlist.")
    return redirect("/wishlist")


@require_POST
def wishlist_move_to_cart(request, id):
    user = get_current_user(request)
    if user:
        entry = Wishlist.objects.filter(user=user, id=id).select_related("product").first()
    else:
        product = get_product_or_none(id=id) if id in guest_wishlist_ids(request) else None
        entry = _GuestWishlistEntry(product) if product else None
    if entry is None:
        return redirect("/wishlist")
    ok, msg = add_to_cart(request, entry.product, 1)
    if ok:
        if user:
            entry.delete()
        else:
            save_guest_wishlist(request, [i for i in guest_wishlist_ids(request) if i != id])
        messages.success(request, f"{entry.product.name} moved to your cart.")
    else:
        messages.error(request, msg)
    return redirect("/wishlist")


# --------------------------------------------------------------------------- #
# Cart
# --------------------------------------------------------------------------- #
def cart(request):
    """Works for guests (session cart) and signed-in customers (saved cart)."""
    user = get_current_user(request)
    summary = _summary(request, user)
    return render(request, "shop-cart.html", {"cart": summary, **_coupon_context(summary, user)})


def _summary(request, user, email=""):
    """Cart totals including the applied coupon (if it still applies)."""
    return coupons.apply_to_summary(cart_summary(all_cart_lines(request)),
                                    request.session.get(coupons.SESSION_KEY), user, email)


def _coupon_context(summary, user):
    if not summary["items"]:
        return {"available_coupons": []}
    return {"available_coupons": coupons.available_for(user, summary["total"], summary["shipping"])}


COUPON_TRIES = 15  # wrong codes allowed per visitor every 10 minutes (stops guessing private codes)


@require_POST
def coupon_apply(request):
    """Apply or remove a coupon. Answers JSON (with re-rendered totals) for fetch() calls,
    otherwise redirects back with a message."""
    user = get_current_user(request)
    ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    remove = request.POST.get("action") == "remove"
    code = coupons.normalize(request.POST.get("code"))
    ok, message = True, ""
    if remove:
        request.session.pop(coupons.SESSION_KEY, None)
        message = "Coupon removed."
    elif not code:
        ok, message = False, "Please enter a coupon code."
    elif throttle.blocked(limits := [("coupon-ip", throttle.client_ip(request), COUPON_TRIES),
                                     ("coupon-session", request.session.session_key or "", COUPON_TRIES)]):
        ok, message = False, "Too many attempts. Please wait a few minutes and try again."
    else:
        summary = cart_summary(all_cart_lines(request))
        coupon = coupons.find(code)
        if coupon is None:  # only unknown codes count towards the limit (that's what guessing looks like)
            for scope, ident, _limit in limits:
                if ident:
                    throttle.hit(scope, ident, 10 * 60)
        result = coupons.check(coupon, summary["total"], summary["shipping"], user)
        if result.ok:
            request.session[coupons.SESSION_KEY] = result.coupon.code
            message = (f"{result.coupon.code} applied - delivery is free!" if result.free_shipping
                       else f"{result.coupon.code} applied - you save ₹{result.discount:,.0f}!")
        else:
            ok, message = False, result.error
    if not ajax:
        (messages.success if ok else messages.error)(request, message)
        return redirect(referer_path(request))
    summary = _summary(request, user)
    context = {"cart": summary, **_coupon_context(summary, user), "request": request}
    page = "checkout" if request.POST.get("page") == "checkout" else "cart"
    return JsonResponse({
        "ok": ok, "message": message,
        "totals": render_to_string("cart-totals.html", {**context, "page": page}, request=request),
        "coupons": render_to_string("coupon-box.html", {**context, "page": page}, request=request),
        "grand_total": f"{summary['grand_total']:,.2f}", "grand_total_short": f"{summary['grand_total']:,.0f}",
    }, status=200 if ok else 400)


def all_cart_lines(request):
    """Normal cart lines plus custom hampers (Build Your Hamper)."""
    return cart_items(request) + builder.cart_lines(request, get_current_user(request))


@require_POST
def cart_add(request, id):
    product = get_product_or_none(id=id)
    if product is None:
        messages.error(request, "This hamper is no longer available.")
        return redirect(referer_path(request))
    quantity = clamp_int(request.POST.get("quantity"), 1, 1, CartItem.MAX_QUANTITY)
    gift_message = clean(request.POST.get("gift_message"), 300) if product.is_personalizable else ""
    ok, msg = add_to_cart(request, product, quantity, gift_message)
    (messages.success if ok else messages.error)(request, msg)
    if ok and request.POST.get("buy_now"):
        return redirect("/checkout")
    return redirect(referer_path(request, "/cart"))


@require_POST
def cart_update(request, item_id):
    item = find_cart_item(request, item_id)
    if item is None:
        return redirect("/cart")
    action = request.POST.get("action")
    stock = item.product.stock_quantity
    allowed = min(stock, CartItem.MAX_QUANTITY)
    if action == "increase":
        if item.quantity >= allowed:
            messages.error(request, f"Only {allowed} of {item.product.name} can be ordered.")
        else:
            item.quantity += 1
            item.save(update_fields=["quantity"])
    elif action == "decrease":
        if item.quantity <= 1:
            item.delete()
            messages.success(request, f"{item.product.name} removed from your cart.")
        else:
            item.quantity = min(item.quantity - 1, max(allowed, 1))
            item.save(update_fields=["quantity"])
    elif action == "message":
        if item.product.is_personalizable:
            item.gift_message = clean(request.POST.get("gift_message"), 300)
            item.save(update_fields=["gift_message"])
            messages.success(request, "Gift message saved.")
    return redirect("/cart")


@require_POST
def cart_remove(request, item_id):
    item = find_cart_item(request, item_id)
    if item is not None:
        item.delete()
        messages.success(request, "Hamper removed from your cart.")
    return redirect("/cart")


@require_POST
def cart_clear(request):
    user = get_current_user(request)
    if user:
        CartItem.objects.filter(cart__user=user).delete()
    else:
        save_guest_cart(request, {})
    for hamper in builder.cart_hampers(request, user):
        hamper.delete()
    messages.success(request, "Your cart is now empty.")
    return redirect("/cart")


# --------------------------------------------------------------------------- #
# Checkout & orders
# --------------------------------------------------------------------------- #
def razorpay_enabled():
    return bool(settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET)


ADDRESS_FIELDS = ("full_name", "phone", "line1", "line2", "landmark", "city", "state", "pincode", "address_type")


def _validate_address(post):
    """Cleans and validates the delivery address fields. Returns (data, errors)."""
    data = {
        "full_name": clean(post.get("full_name"), 200),
        "phone": clean_phone(post.get("phone")),
        "line1": clean(post.get("line1"), 255),
        "line2": clean(post.get("line2"), 255),
        "landmark": clean(post.get("landmark"), 120),
        "city": clean(post.get("city"), 100),
        "state": clean(post.get("state"), 100),
        "pincode": clean(post.get("pincode"), 6),
        "address_type": post.get("address_type") if post.get("address_type") in dict(Address.ADDRESS_TYPES) else "home",
    }
    errors = {}
    if len(data["full_name"]) < 2:
        errors["full_name"] = "Please enter the recipient's name."
    if not PHONE_RE.match(data["phone"]):
        errors["phone"] = "Enter a valid 10-digit mobile number."
    if len(data["line1"]) < 5:
        errors["line1"] = "Please enter the house / street address."
    if len(data["city"]) < 2:
        errors["city"] = "Please enter the city."
    if len(data["state"]) < 2:
        errors["state"] = "Please enter the state."
    if not PINCODE_RE.match(data["pincode"]):
        errors["pincode"] = "Enter a valid 6-digit pincode."
    return data, errors


def _address_from_post(post, user, address=None):
    data, errors = _validate_address(post)
    if errors:
        return None, errors, data
    address = address or Address(user=user)
    for key, value in data.items():
        setattr(address, key, value)
    address.is_default = bool(post.get("is_default")) or address.is_default
    address.save()
    return address, {}, data


def _save_checkout_address(user, address, make_default=False):
    """Adds a new checkout address to the address book unless the same one is already there."""
    same = {f: getattr(address, f) for f in ("full_name", "phone", "line1", "line2", "landmark", "city",
                                              "state", "pincode")}
    existing = user.addresses.filter(**same).first()
    if existing:
        return existing
    address.is_default = make_default or not user.addresses.exists()
    address.save()
    return address


def _validate_guest_contact(post):
    """Contact details of a customer checking out without an account. Returns (data, errors)."""
    data = {
        "contact_name": clean(post.get("contact_name"), 200),
        "contact_email": clean(post.get("contact_email"), 254).lower(),
        "contact_phone": clean_phone(post.get("contact_phone")),
    }
    errors = {}
    if len(data["contact_name"]) < 2:
        errors["contact_name"] = "Please enter your full name."
    try:
        validate_email(data["contact_email"])
    except ValidationError:
        errors["contact_email"] = "Enter a valid email address - we'll send your order updates here."
    if not PHONE_RE.match(data["contact_phone"]):
        errors["contact_phone"] = "Enter a valid 10-digit mobile number."
    return data, errors


def _generate_order_number():
    while True:
        number = "MMH" + timezone.localtime().strftime("%y%m%d") + secrets.token_hex(3).upper()
        if not Order.objects.filter(order_number=number).exists():
            return number


# Guests: the orders this browser placed or unlocked (newest first), and the contact and
# address details they last used, so a repeat checkout is pre-filled.
GUEST_ORDERS_KEY = "guest_orders"
GUEST_DETAILS_KEY = "guest_checkout_details"
GUEST_ORDERS_LIMIT = 20


def _grant_order_access(request, order):
    numbers = [n for n in request.session.get(GUEST_ORDERS_KEY, []) if n != order.order_number]
    request.session[GUEST_ORDERS_KEY] = ([order.order_number] + numbers)[:GUEST_ORDERS_LIMIT]


def _accessible_order(request, order_number):
    """The order if this visitor may see it: the signed-in customer who owns it, or a browser
    that placed it or unlocked it (track-order form or the private link in the order emails)."""
    order = Order.objects.filter(order_number=order_number).first()
    if order is None:
        return None
    user = get_current_user(request)
    if user and order.user_id == user.id:
        return order
    if order.order_number in request.session.get(GUEST_ORDERS_KEY, []):
        return order
    return None


def checkout(request):
    user = get_current_user(request)
    summary = _summary(request, user)
    if not summary["items"]:
        messages.info(request, "Your cart is empty. Add a hamper to check out.")
        return redirect("/cart")
    if summary["issues"]:
        messages.error(request, "Some hampers in your cart need attention before checkout.")
        return redirect("/cart")

    addresses = list(user.addresses.all()) if user else []
    errors = {}
    if user:
        form = {"full_name": user.full_name, "phone": user.phone}
    else:
        form = dict(request.session.get(GUEST_DETAILS_KEY) or {})
    if request.method == "POST":
        payment_method = request.POST.get("payment_method")
        if payment_method not in ("cod", "online") or (payment_method == "online" and not razorpay_enabled()):
            errors["payment_method"] = "Please choose a payment method."
        elif payment_method == "online" and summary["grand_total"] < MIN_ONLINE_AMOUNT:
            payment_method = "cod"  # nothing to collect online (Razorpay's minimum is Rs 1)
        address = None
        if user:
            contact = {"name": user.full_name, "email": user.email, "phone": user.phone}
            address_id = request.POST.get("address_id")
            if address_id and address_id != "new":
                address = user.addresses.filter(id=parse_int(address_id, 0)).first()
                if address is None:
                    errors["address"] = "Please choose a delivery address."
            else:
                # validated now, saved to the address book only once the order is placed
                address_data, address_errors = _validate_address(request.POST)
                errors.update(address_errors)
                form = address_data
                if not address_errors:
                    address = Address(user=user, **address_data)
        else:
            contact_data, contact_errors = _validate_guest_contact(request.POST)
            address_data, address_errors = _validate_address(request.POST)
            errors.update(contact_errors)
            errors.update(address_errors)
            form = {**address_data, **contact_data}
            contact = {"name": contact_data["contact_name"], "email": contact_data["contact_email"],
                       "phone": contact_data["contact_phone"]}
            if not address_errors:
                address = Address(**address_data)  # not saved - guests have no address book
        coupon_code = request.session.get(coupons.SESSION_KEY) or ""
        if not errors and coupon_code:
            # checked again now that a guest's email is known (per-customer / first-order rules)
            summary = _summary(request, user, contact["email"])
            if summary["coupon_error"]:
                errors["coupon"] = f"Coupon {coupon_code}: {summary['coupon_error']}"
        if not errors:
            order, error = _place_order(request, user, contact, address, payment_method,
                                        clean(request.POST.get("order_notes"), 500), coupon_code)
            if order is None:
                messages.error(request, error)
                return redirect("/checkout" if error.startswith("Coupon") else "/cart")
            request.session.pop(coupons.SESSION_KEY, None)
            if user and address.pk is None:
                _save_checkout_address(user, address, bool(request.POST.get("is_default")))
            if user is None:
                _grant_order_access(request, order)
                request.session[GUEST_DETAILS_KEY] = form
            if payment_method == "online":
                return redirect(f"/payment/{order.order_number}")
            send_order_confirmation(order, request)
            messages.success(request, "Your order has been placed!")
            return redirect(f"/order-success/{order.order_number}")
        messages.error(request, errors["coupon"] if list(errors) == ["coupon"] else "Please check the highlighted details.")

    return render(request, "shop-checkout.html", {
        "cart": summary, **_coupon_context(summary, user), "addresses": addresses, "errors": errors, "form": form,
        "guest": user is None,
        "online_enabled": razorpay_enabled(),
        "selected_address": request.POST.get("address_id") or (str(addresses[0].id) if addresses else "new"),
        "selected_payment": request.POST.get("payment_method") or "cod",
    })


def _place_order(request, user, contact, address, payment_method, notes, coupon_code=""):
    """Creates the order atomically: locks stock, snapshots prices, decrements stock, empties cart.

    `user` is None for a guest checkout; `contact` holds the name, email and phone used to reach
    the customer, and `address` may be an unsaved Address.
    """
    with transaction.atomic():
        if user:
            cart_obj = get_cart(user, create=False)
            lines = [(i.product_id, i.quantity, i.gift_message)
                     for i in CartItem.objects.filter(cart=cart_obj, product__is_active=True)]
        else:
            lines = [(i.product.id, i.quantity, i.gift_message) for i in cart_items(request)]
        hampers = builder.cart_hampers(request, user)
        if not lines and not hampers:
            return None, "Your cart is empty."
        locked, error = builder.lock_and_check(hampers)
        if error:
            return None, error
        products = {p.id: p for p in Product.objects.select_for_update()
                    .filter(id__in=[pid for pid, _, _ in lines], is_active=True)}
        for pid, quantity, _ in lines:
            product = products.get(pid)
            if product is None:
                return None, "A hamper in your cart is no longer available. Please review your cart."
            if quantity > product.stock_quantity:
                return None, f"Sorry, only {product.stock_quantity} of {product.name} left. Please update your cart."

        custom_total = sum(locked["totals"].values(), Decimal("0"))
        subtotal = sum((products[pid].original_price * qty for pid, qty, _ in lines), Decimal("0")) + custom_total
        total = sum((products[pid].selling_price * qty for pid, qty, _ in lines), Decimal("0")) + custom_total
        shipping = shipping_for(total)
        coupon, coupon_discount = None, Decimal("0")
        if coupon_code:
            coupon = coupons.find(coupon_code, lock=True)  # row lock: usage limits hold under concurrency
            result = coupons.check(coupon, total, shipping, user, contact["email"])
            if not result.ok:
                return None, f"Coupon {coupons.normalize(coupon_code)}: {result.error}"
            coupon_discount = result.discount
        order = Order.objects.create(
            order_number=_generate_order_number(), user=user, is_guest=user is None,
            customer_name=contact["name"], customer_email=contact["email"], customer_phone=contact["phone"],
            shipping_name=address.full_name, shipping_phone=address.phone, shipping_line1=address.line1,
            shipping_line2=address.line2, shipping_landmark=address.landmark, shipping_city=address.city,
            shipping_state=address.state, shipping_pincode=address.pincode, order_notes=notes,
            subtotal=subtotal, discount_total=subtotal - total, shipping_charge=shipping,
            coupon_code=coupon.code if coupon else "", coupon_discount=coupon_discount,
            grand_total=total + shipping - coupon_discount, payment_method=payment_method, payment_status="pending",
            status="confirmed" if payment_method == "cod" else "pending",
        )
        OrderItem.objects.bulk_create([
            OrderItem(order=order, product=products[pid], product_name=products[pid].name,
                      sku=products[pid].sku, unit_original_price=products[pid].original_price,
                      unit_price=products[pid].selling_price, quantity=qty, gift_message=message)
            for pid, qty, message in lines
        ] + [
            OrderItem(order=order, product=None, custom_hamper=h, product_name=f"Custom Hamper · {h.container.name}",
                      sku=f"CUSTOM-{h.pk}", unit_original_price=locked["totals"][h.pk], unit_price=locked["totals"][h.pk],
                      quantity=1, gift_message=h.message, details="\n".join(h.contents()))
            for h in hampers
        ])
        if coupon:
            coupons.record(order, coupon, coupon_discount, user, contact["email"])
        builder.consume(locked, hampers, order)
        for pid, qty, _ in lines:
            Product.objects.filter(id=pid).update(stock_quantity=F("stock_quantity") - qty)
        Payment.objects.create(order=order, method=payment_method, amount=order.grand_total,
                               gateway="" if payment_method == "cod" else "razorpay")
        if user:
            CartItem.objects.filter(cart=cart_obj).delete()
    if user is None:
        save_guest_cart(request, {})
    return order, ""


MIN_ONLINE_AMOUNT = 1  # rupees: Razorpay rejects orders below 100 paise


class RazorpayAuthError(Exception):
    """The configured key id / secret were rejected by Razorpay (HTTP 401)."""


def _razorpay_request(path, payload):
    auth = base64.b64encode(f"{settings.RAZORPAY_KEY_ID}:{settings.RAZORPAY_KEY_SECRET}".encode()).decode()
    req = urllib.request.Request("https://api.razorpay.com/v1/" + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": f"Basic {auth}"})
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise RazorpayAuthError("Razorpay rejected the API keys - check RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET") from exc
        # the body says why (e.g. account not activated, amount over the limit); without it a 400 is a mystery
        logger.error("Razorpay %s returned HTTP %s: %s", path, exc.code, exc.read().decode(errors="replace")[:500])
        raise


def payment_page(request, order_number):
    order = _accessible_order(request, order_number)
    if order is None:
        return not_found(request, message="We couldn't find that order.")
    if not order.awaiting_online_payment:
        return redirect(f"/orders/{order.order_number}")
    if not razorpay_enabled():
        messages.error(request, "Online payment is not available right now. You can switch this order to Cash on Delivery.")
        return render(request, "payment-method.html", {"order": order, "gateway_ready": False})

    amount_paise = int(round(order.grand_total * 100))
    if amount_paise < 100:
        messages.info(request, "There's nothing to pay online for this order, so please confirm it with Cash on Delivery.")
        return render(request, "payment-method.html", {"order": order, "gateway_ready": False})
    payment = order.payments.filter(method="online", status="created").exclude(gateway_order_id="").first()
    if payment is None:
        try:
            rp_order = _razorpay_request("orders", {"amount": amount_paise, "currency": "INR",
                                                    "receipt": order.order_number})
        except RazorpayAuthError as exc:
            logger.error("Razorpay order creation for %s failed: %s", order.order_number, exc)
            messages.error(request, "Online payment is not available right now. You can switch this order to Cash on Delivery.")
            return render(request, "payment-method.html", {"order": order, "gateway_ready": False}, status=401)
        except (OSError, ValueError, KeyError) as exc:  # URLError, timeouts, connection resets
            logger.exception("Razorpay order creation failed for %s: %s", order.order_number, exc)
            messages.error(request, "We couldn't reach the payment gateway. Please try again in a moment.")
            return render(request, "payment-method.html", {"order": order, "gateway_ready": False}, status=500)
        payment = order.payments.filter(method="online", status="created", gateway_order_id="").first() \
            or Payment(order=order, method="online", gateway="razorpay", amount=order.grand_total)
        payment.gateway_order_id = rp_order["id"]
        payment.save()
    return render(request, "payment-method.html", {
        "order": order, "gateway_ready": True, "razorpay_key": settings.RAZORPAY_KEY_ID,
        "razorpay_order_id": payment.gateway_order_id, "amount_paise": amount_paise,
    })


def _payment_rejected(request, order_number):
    """Shows the payment page again with HTTP 400, so the customer can retry or pick COD."""
    response = payment_page(request, order_number)
    if response.status_code == 200:
        response.status_code = 400
    return response


@require_POST
def payment_verify(request, order_number):
    order = _accessible_order(request, order_number)
    if order is None:
        return not_found(request)
    rp_order_id = clean(request.POST.get("razorpay_order_id"), 100)
    rp_payment_id = clean(request.POST.get("razorpay_payment_id"), 100)
    signature = clean(request.POST.get("razorpay_signature"), 200)
    payment = order.payments.filter(gateway_order_id=rp_order_id).first() if rp_order_id else None
    failure_report = bool(request.POST.get("error_description"))
    if payment is None or not razorpay_enabled() or (not failure_report and not (rp_payment_id and signature)):
        messages.error(request, "We couldn't verify this payment. Please try again.")
        return _payment_rejected(request, order.order_number)

    expected = hmac.new(settings.RAZORPAY_KEY_SECRET.encode(), f"{rp_order_id}|{rp_payment_id}".encode(),
                        hashlib.sha256).hexdigest()
    if rp_payment_id and hmac.compare_digest(expected, signature):
        order, _ = mark_order_paid(rp_order_id, rp_payment_id, request=request)
        if order.status == "cancelled":
            messages.warning(request, "We received your payment, but this order had already been cancelled, "
                                      "so we've started a full refund to your original payment method.")
            return redirect(f"/orders/{order.order_number}")
        messages.success(request, "Payment received - thank you! Your order is confirmed.")
        return redirect(f"/order-success/{order.order_number}")
    mark_payment_failed(rp_order_id, rp_payment_id,
                        clean(request.POST.get("error_description"), 255) or "Signature verification failed")
    messages.error(request, "The payment did not go through. You can try again or choose Cash on Delivery.")
    if failure_report:
        return redirect(f"/payment/{order.order_number}")
    return _payment_rejected(request, order.order_number)


@csrf_exempt
@require_POST
def razorpay_webhook(request):
    """Server-to-server payment events from Razorpay.

    Confirms orders even when the customer closes the browser before the payment callback.
    Authenticated by the X-Razorpay-Signature HMAC (so it is exempt from CSRF, which only
    applies to browser form posts).
    """
    secret = settings.RAZORPAY_WEBHOOK_SECRET
    if not secret:
        return JsonResponse({"error": "Webhook not configured"}, status=503)
    signature = request.headers.get("X-Razorpay-Signature", "")
    expected = hmac.new(secret.encode(), request.body, hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(expected, signature):
        logger.warning("Rejected Razorpay webhook with an invalid signature")
        return JsonResponse({"error": "Invalid signature"}, status=400)
    try:
        payload = json.loads(request.body.decode())
        event = payload.get("event", "")
        entity = payload.get("payload", {}).get("payment", {}).get("entity", {})
        rp_order_id = str(entity.get("order_id") or "")
        rp_payment_id = str(entity.get("id") or "")
    except (ValueError, AttributeError):
        return JsonResponse({"error": "Malformed payload"}, status=400)

    if event in ("refund.processed", "refund.failed"):
        from .refunds import apply_gateway_event
        refund_entity = payload.get("payload", {}).get("refund", {}).get("entity", {})
        apply_gateway_event(event, refund_entity if isinstance(refund_entity, dict) else {})
        return JsonResponse({"status": "ok"})
    if not rp_order_id:
        return JsonResponse({"status": "ignored"})
    if event in ("payment.captured", "order.paid"):
        order, _ = mark_order_paid(rp_order_id, rp_payment_id, amount_paise=entity.get("amount"))
    elif event == "payment.failed":
        order = mark_payment_failed(rp_order_id, rp_payment_id, str(entity.get("error_description") or ""))
    else:
        return JsonResponse({"status": "ignored"})
    if order is None:
        logger.info("Razorpay webhook %s for unknown order %s", event, rp_order_id)
    return JsonResponse({"status": "ok"})


@require_POST
def payment_switch_to_cod(request, order_number):
    order = _accessible_order(request, order_number)
    if order is None or not order.awaiting_online_payment:
        return redirect("/track-order")
    order.payment_method, order.payment_status, order.status = "cod", "pending", "confirmed"
    order.save(update_fields=["payment_method", "payment_status", "status", "updated_at"])
    # Keep the gateway record: if the customer had already paid and the success arrives late,
    # mark_order_paid must still find it and switch the order back to online/paid.
    order.payments.filter(status="created").update(status="failed",
                                                   failure_reason="Customer switched to Cash on Delivery")
    Payment.objects.create(order=order, method="cod", amount=order.grand_total)
    send_order_confirmation(order, request)
    messages.success(request, "Your order is confirmed with Cash on Delivery.")
    return redirect(f"/order-success/{order.order_number}")


def order_success(request, order_number):
    order = _accessible_order(request, order_number)
    if order is None:
        return not_found(request, message="We couldn't find that order.")
    return render(request, "shop-checkout-complete.html", {"order": order})


@login_required
def order_list(request):
    orders = request.customer.orders.annotate(item_count=Sum("items__quantity"))
    return render(request, "order-list.html", {"orders": orders})


def order_detail(request, order_number):
    key = request.GET.get("key")
    if key:
        # private link from an order email: unlock the order in this browser, then drop the key
        # from the address bar so it cannot leak through the Referer header
        order = Order.objects.filter(order_number=order_number).first()
        if order and order.access_key and hmac.compare_digest(key.encode(), order.access_key.encode()):
            _grant_order_access(request, order)
            return redirect(f"/orders/{order.order_number}")
    order = _accessible_order(request, order_number)
    if order is None:
        if get_current_user(request) is None:
            messages.info(request, "Enter your order number with the email or phone you used to see this order.")
            return redirect(f"/track-order?order={quote(order_number)}")
        return not_found(request, message="We couldn't find that order.")
    steps = ["pending", "confirmed", "processing", "shipped", "delivered"]
    current = steps.index(order.status) if order.status in steps else -1
    timeline = [{"key": s, "label": dict(Order.STATUS_CHOICES)[s], "done": i <= current} for i, s in enumerate(steps)]
    user = get_current_user(request)
    return render(request, "order-detail.html", {
        "order": order, "items": order.items.select_related("product").prefetch_related("product__images"),
        "refunds": list(order.refunds.all()),
        "pending_cancellation": order.pending_cancellation,
        "timeline": timeline, "owner_view": bool(user and order.user_id == user.id),
    })


REFUND_PHOTO_MAX_BYTES = 8 * 1024 * 1024


def _uploaded_photos(request, errors):
    """Up to 3 real images (JPG / PNG / WEBP, under 8 MB) from the "photos" field."""
    photos = [f for f in request.FILES.getlist("photos") if f][:3]
    for f in photos:
        if f.size > REFUND_PHOTO_MAX_BYTES or not is_real_image(f):
            errors["photos"] = "Photos must be JPG, PNG or WEBP images under 8 MB."
            break
    return photos


def _attach_photos(refund, photos):
    for field, f in zip(("photo1", "photo2", "photo3"), photos):
        f.seek(0)
        setattr(refund, field, f)


CANCEL_MIN_WORDS = 50


def _word_count(text):
    """Words that contain at least one letter or digit (so '- - -' or '!!!' don't count)."""
    return sum(1 for w in (text or "").split() if any(ch.isalnum() for ch in w))


def order_cancel(request, order_number):
    """Cancel page: the customer says why (photos optional).

    Unpaid orders are cancelled straight away. Paid orders become a cancellation request: the order
    is held and the store reviews it, then approves (cancel + refund under the policy) or declines
    (the order goes ahead)."""
    order = _accessible_order(request, order_number)
    if order is None:
        return not_found(request, message="We couldn't find that order.")
    if not order.can_cancel:
        if order.pending_cancellation:
            messages.info(request, "We already have your cancellation request - we'll reply within 1 business day.")
        else:
            messages.error(request, "This order can no longer be cancelled online. Please contact us for help.")
        return redirect(f"/orders/{order.order_number}")

    review = order.cancel_needs_review
    form, errors = {"reason": "", "details": ""}, {}
    if request.method == "POST":
        form = {"reason": request.POST.get("reason", ""), "details": clean(request.POST.get("details"), 3000)}
        if form["reason"] not in Refund.CANCEL_REASONS:
            errors["reason"] = "Please choose a reason."
        words = _word_count(form["details"])
        if words < CANCEL_MIN_WORDS:
            errors["details"] = (f"Please explain your reason in at least {CANCEL_MIN_WORDS} words "
                                 f"(you've written {words}).")
        photos = _uploaded_photos(request, errors)
        if not errors:
            Order.objects.filter(pk=order.pk).update(cancel_reason=form["reason"], cancel_note=form["details"])
            if not review:
                cancel_order(order.pk, reason="Cancelled by customer", request=request, refund=False)
                messages.success(request, f"Order {order.order_number} has been cancelled.")
                return redirect(f"/orders/{order.order_number}")
            refund = Refund(order=order, kind="cancellation", reason=form["reason"], details=form["details"],
                            method="razorpay" if order.payment_method == "online" else "manual",
                            amount_requested=order.refundable_amount, status="requested")
            _attach_photos(refund, photos)
            refund.save()
            from .emails import send_refund_alert, send_refund_update
            send_refund_update(refund, request)
            send_refund_alert(refund, "New cancellation request - please review before packing", request)
            messages.success(request, "Your cancellation request has been sent. We'll review it and reply within "
                                      "1 business day - your order is on hold until then.")
            return redirect(f"/orders/{order.order_number}")
        messages.error(request, "Please check the highlighted details.")
    return render(request, "order-cancel.html", {
        "order": order, "form": form, "errors": errors, "review": review, "min_words": CANCEL_MIN_WORDS,
        "reasons": [(k, v) for k, v in Refund.REASONS if k in Refund.CANCEL_REASONS],
    })


def refund_request(request, order_number):
    """'Report a problem' for a delivered order: reason, details, photos (and UPI details for cash orders)."""
    order = _accessible_order(request, order_number)
    if order is None:
        return not_found(request, message="We couldn't find that order.")
    if not order.can_report_problem:
        if order.open_refund_request:
            messages.info(request, "We already have your request for this order - we'll reply within 1 business day.")
        else:
            messages.error(request, f"Problems can be reported online within {Order.REFUND_WINDOW_HOURS} hours of "
                                    "delivery. Please contact us and we'll do our best to help.")
        return redirect(f"/orders/{order.order_number}")

    reasons = [(k, v) for k, v in Refund.REASONS if k in Refund.CUSTOMER_REASONS]
    cash = order.payment_method == "cod"
    form, errors = {"reason": "", "details": "", "payout_details": ""}, {}
    if request.method == "POST":
        form = {"reason": request.POST.get("reason", ""), "details": clean(request.POST.get("details"), 1000),
                "payout_details": clean(request.POST.get("payout_details"), 200)}
        photos = _uploaded_photos(request, errors)
        if form["reason"] not in Refund.CUSTOMER_REASONS:
            errors["reason"] = "Please tell us what went wrong."
        if len(form["details"]) < 10:
            errors["details"] = "Please describe the problem in a sentence or two."
        if form["reason"] in Refund.PHOTO_REASONS and not photos:
            errors["photos"] = "Please add at least one photo of the problem (box, hamper or item)."
        if cash and len(form["payout_details"]) < 5:
            errors["payout_details"] = "Enter the UPI ID (or bank account and IFSC) to send your refund to."
        if not errors:
            refund = Refund(order=order, kind="request", reason=form["reason"], details=form["details"],
                            payout_details=form["payout_details"], method="manual" if cash else "razorpay",
                            amount_requested=order.refundable_amount or None, status="requested")
            _attach_photos(refund, photos)
            refund.save()
            from .emails import send_refund_alert, send_refund_update
            send_refund_update(refund, request)
            send_refund_alert(refund, "New refund request", request)
            messages.success(request, "Thank you - we've received your request and will reply within 1 business day.")
            return redirect(f"/orders/{order.order_number}")
        messages.error(request, "Please check the highlighted details.")
    return render(request, "refund-request.html", {
        "order": order, "reasons": reasons, "form": form, "errors": errors, "cash": cash,
        "photo_reasons": Refund.PHOTO_REASONS, "deadline": order.problem_report_deadline,
    })


TRACK_ATTEMPTS_LIMIT = 10      # failed look-ups allowed per visitor IP ...
TRACK_ATTEMPTS_WINDOW = 15 * 60  # ... in this many seconds


def _client_ip(request):
    return request.META.get("REMOTE_ADDR", "")


def _digits(value):
    return re.sub(r"\D", "", value or "")


def track_order(request):
    """Order tracking for everyone - guests find an order with its number plus the email or phone
    used at checkout. Orders found (or placed) in this browser are listed for quick access."""
    form = {"order_number": clean(request.GET.get("order"), 24).upper(), "contact": ""}
    error = ""
    if request.method == "POST":
        form = {"order_number": re.sub(r"[\s#-]", "", clean(request.POST.get("order_number"), 40)).upper(),
                "contact": clean(request.POST.get("contact"), 254)}
        attempts_key = f"track-order-fail:{_client_ip(request)}"
        if not form["order_number"] or not form["contact"]:
            error = "Please enter your order number and the email or mobile number used at checkout."
        elif (cache.get(attempts_key) or 0) >= TRACK_ATTEMPTS_LIMIT:
            error = "Too many attempts. Please wait a few minutes and try again, or contact us for help."
        else:
            order = Order.objects.filter(order_number__iexact=form["order_number"]).first()
            contact = form["contact"].lower()
            phone = _digits(contact)[-10:]
            matched = order is not None and (
                ("@" in contact and contact == order.customer_email.lower())
                or (len(phone) == 10 and phone in (order.customer_phone, order.shipping_phone))
            )
            if matched:
                # the failure counter is deliberately left running (it expires on its own)
                _grant_order_access(request, order)
                return redirect(f"/orders/{order.order_number}")
            cache.add(attempts_key, 0, TRACK_ATTEMPTS_WINDOW)
            try:
                cache.incr(attempts_key)
            except ValueError:
                cache.set(attempts_key, 1, TRACK_ATTEMPTS_WINDOW)
            error = ("We couldn't find an order with those details. Check the order number in your "
                     "confirmation email and use the same email or mobile number you ordered with.")

    numbers = request.session.get(GUEST_ORDERS_KEY, [])
    found = {o.order_number: o for o in Order.objects.filter(order_number__in=numbers)
             .annotate(item_count=Sum("items__quantity"))}
    recent = [found[n] for n in numbers if n in found]
    return render(request, "track-order.html", {"form": form, "error": error, "recent_orders": recent})


# --------------------------------------------------------------------------- #
# Addresses
# --------------------------------------------------------------------------- #
@login_required
def address_list(request):
    return render(request, "address-list.html", {"addresses": request.customer.addresses.all()})


@login_required
def addaddress(request, id=None):
    address = None
    if id is not None:
        address = request.customer.addresses.filter(id=id).first()
        if address is None:
            return not_found(request, message="We couldn't find that address.")
    errors, form = {}, {}
    if request.method == "POST":
        saved, errors, form = _address_from_post(request.POST, request.customer, address)
        if saved:
            messages.success(request, "Address saved.")
            return redirect(safe_next_url(request, request.POST.get("next"), "/addresses"))
        messages.error(request, "Please correct the highlighted fields.")
    elif address:
        form = {f: getattr(address, f) for f in ("full_name", "phone", "line1", "line2", "landmark", "city",
                                                 "state", "pincode", "address_type", "is_default")}
    else:
        form = {"full_name": request.customer.full_name, "phone": request.customer.phone}
    return render(request, "add-address.html", {"form": form, "errors": errors, "address": address,
                                                "next": safe_next_url(request, request.GET.get("next"), "")})


@require_POST
@login_required
def address_delete(request, id):
    address = request.customer.addresses.filter(id=id).first()
    if address:
        was_default = address.is_default
        address.delete()
        if was_default:
            replacement = request.customer.addresses.first()
            if replacement:
                replacement.is_default = True
                replacement.save()
        messages.success(request, "Address removed.")
    return redirect("/addresses")


@require_POST
@login_required
def address_make_default(request, id):
    address = request.customer.addresses.filter(id=id).first()
    if address:
        address.is_default = True
        address.save()
        messages.success(request, "Default address updated.")
    return redirect("/addresses")


# --------------------------------------------------------------------------- #
# Account & authentication (session based)
# --------------------------------------------------------------------------- #
@login_required
def userprofile(request):
    user = request.customer
    return render(request, "user-profile.html", {
        "userdata": user,
        "recent_orders": user.orders.all()[:3],
        "order_count": user.orders.count(),
        "address_count": user.addresses.count(),
    })


@require_POST
@login_required
def update_profile(request):
    profile = request.customer
    full_name = clean(request.POST.get("full_name"), 200)
    phone = clean_phone(request.POST.get("phone"))
    city = clean(request.POST.get("city"), 100)
    if len(full_name) < 2:
        messages.error(request, "Please enter your full name.")
    elif not PHONE_RE.match(phone):
        messages.error(request, "Please enter a valid 10-digit mobile number.")
    elif User.objects.filter(phone=phone).exclude(id=profile.id).exists():
        messages.error(request, "This mobile number is already linked to another account.")
    else:
        profile.full_name, profile.phone, profile.city = full_name, phone, city
        profile.save(update_fields=["full_name", "phone", "city", "updated_at"])
        request.session["login_username"] = full_name
        messages.success(request, "Your profile was updated successfully!")
    return redirect("/user-profile")


@require_POST
@login_required
def update_profile_image(request):
    image = request.FILES.get("image")
    if not image:
        messages.error(request, "Please select an image to upload.")
    elif image.size > 2 * 1024 * 1024:
        messages.error(request, "Please choose an image smaller than 2 MB.")
    elif (image.content_type or "") not in ("image/jpeg", "image/png", "image/webp") or not is_real_image(image):
        messages.error(request, "Please upload a JPG, PNG or WEBP image.")
    else:
        user = request.customer
        user.image = image
        user.save(update_fields=["image", "updated_at"])
        messages.success(request, "Profile image updated successfully.")
    return redirect("/user-profile")


@require_POST
@login_required
def update_password(request):
    user = request.customer
    old_password = request.POST.get("old_password") or ""
    new_password = request.POST.get("new_password") or ""
    confirm_password = request.POST.get("confirm_password") or ""
    if not user.check_password(old_password):
        messages.error(request, "Old password is incorrect.")
    elif len(new_password) < 8:
        messages.error(request, "Your new password must be at least 8 characters long.")
    elif new_password != confirm_password:
        messages.error(request, "New passwords do not match.")
    else:
        user.set_password(new_password)
        user.save(update_fields=["password", "updated_at"])
        refresh_session_hash(request, user)  # stay signed in here; other devices are signed out
        messages.success(request, "Password updated successfully. Other devices have been signed out.")
    return redirect("/user-profile")


def login(request):
    if get_current_user(request):
        return redirect("/user-profile")
    return render(request, "login.html", {"next": safe_next_url(request, request.GET.get("next"), ""),
                                          "email": request.session.pop("failed_login_email", ""),
                                          "mode": "code" if request.GET.get("mode") == "code" else "password"})


def signup(request):
    if get_current_user(request):
        return redirect("/user-profile")
    form = request.session.pop("signup_prefill", {})
    return render(request, "register.html", {"form": form, "errors": {"email": "Enter the email address you'd like to use."} if form else {},
                                             "next": safe_next_url(request, request.GET.get("next"), form.get("next", ""))})


RESET_SESSION_TOKEN = "_password_reset_token"
RESET_URL_TOKEN = "set-password"


def forgotpassword(request):
    """Emails a single-use reset link. The reply is identical whether or not the email is
    registered, so the form cannot be used to discover customer accounts."""
    if request.method == "POST":
        email = clean(request.POST.get("email"), 254).lower()
        try:
            validate_email(email)
        except ValidationError:
            messages.error(request, "Please enter a valid email address.")
            return render(request, "forgot-password.html", {"email": email})
        user = User.objects.filter(email__iexact=email, is_active=True).first()
        # one email per address per minute, to stop the form being used to flood an inbox
        if user and cache.add(f"password-reset:{user.pk}", True, 60):
            uid = urlsafe_base64_encode(force_bytes(user.pk))
            reset_url = f"{site_url(request)}/reset-password/{uid}/{password_reset_token.make_token(user)}"
            send_password_reset_email(user, reset_url, request)
        request.session["password_reset_email"] = email
        return redirect("/forgot-password?sent=1")
    sent_to = request.session.get("password_reset_email", "") if request.GET.get("sent") else ""
    return render(request, "forgot-password.html", {"sent_to": sent_to,
                                                    "valid_minutes": settings.PASSWORD_RESET_TIMEOUT // 60})


def reset_password(request, uidb64, token):
    """Opens the emailed link, then moves the token into the session so it does not stay in the
    address bar (where it could leak through the Referer header to other sites)."""
    try:
        user = User.objects.filter(pk=int(force_str(urlsafe_base64_decode(uidb64))), is_active=True).first()
    except (TypeError, ValueError, OverflowError):
        user = None
    if token != RESET_URL_TOKEN:
        if user and password_reset_token.check_token(user, token):
            request.session[RESET_SESSION_TOKEN] = token
            return redirect(f"/reset-password/{uidb64}/{RESET_URL_TOKEN}")
        return render(request, "reset-password.html", {"invalid": True})
    token = request.session.get(RESET_SESSION_TOKEN, "")
    if user is None or not password_reset_token.check_token(user, token):
        return render(request, "reset-password.html", {"invalid": True})

    errors = {}
    if request.method == "POST":
        password = request.POST.get("password") or ""
        confirm = request.POST.get("confirm_password") or ""
        if len(password) < 8:
            errors["password"] = "Use at least 8 characters."
        elif password != confirm:
            errors["confirm_password"] = "Passwords do not match."
        if not errors:
            user.set_password(password)  # changes the hash, so this link stops working
            user.save(update_fields=["password", "updated_at"])
            request.session.pop(RESET_SESSION_TOKEN, None)
            messages.success(request, "Your password has been reset. Please sign in with your new password.")
            return redirect("/login")
        messages.error(request, "Please correct the highlighted fields.")
    return render(request, "reset-password.html", {"errors": errors, "reset_user": user})


def registerUser(request):
    if request.method != "POST":
        return redirect("/signup")
    form = {key: clean(request.POST.get(key), 254) for key in ("full_name", "email", "phone", "city")}
    form["phone"] = clean_phone(form["phone"])
    form["email"] = form["email"].lower()
    password = request.POST.get("password") or ""
    confirm = request.POST.get("confirm_password") or ""
    next_url = safe_next_url(request, request.POST.get("next"), "")
    errors = {}
    if len(form["full_name"]) < 2:
        errors["full_name"] = "Please enter your full name."
    try:
        validate_email(form["email"])
    except ValidationError:
        errors["email"] = "Please enter a valid email address."
    else:
        if User.objects.filter(email__iexact=form["email"]).exists():
            errors["email"] = "This email is already registered. Please sign in."
    if not PHONE_RE.match(form["phone"]):
        errors["phone"] = "Enter a valid 10-digit mobile number."
    elif User.objects.filter(phone=form["phone"]).exists():
        errors["phone"] = "This mobile number is already registered."
    if len(password) < 8:
        errors["password"] = "Use at least 8 characters."
    elif password != confirm:
        errors["confirm_password"] = "Passwords do not match."
    if errors:
        messages.error(request, "Please correct the highlighted fields.")
        return render(request, "register.html", {"form": form, "errors": errors, "next": next_url})

    # the account is only created after the customer enters the 6-digit code we email them
    sent, error = otp.start(request, "signup", form["email"], name=form["full_name"], next_url=next_url,
                            data={"full_name": form["full_name"], "phone": form["phone"], "city": form["city"][:100],
                                  "password": make_password(password)})
    if not sent:
        otp.clear(request)
        messages.error(request, error)
        return render(request, "register.html", {"form": form, "errors": {}, "next": next_url})
    return redirect("/verify-email")


def _finish_signup(request, flow):
    data = flow["data"]
    if User.objects.filter(email__iexact=flow["email"]).exists() or User.objects.filter(phone=data["phone"]).exists():
        messages.error(request, "An account with these details already exists. Please sign in.")
        return redirect("/login")
    user = User(full_name=data["full_name"], email=flow["email"], phone=data["phone"], city=data["city"],
                user_type="customer", password=data["password"], email_verified_at=timezone.now())
    try:
        user.save()
    except IntegrityError:
        messages.error(request, "An account with these details already exists. Please sign in.")
        return redirect("/login")
    login_session(request, user)
    messages.success(request, f"Email verified - welcome to Make My Hamper, {user.full_name.split()[0]}!")
    return redirect(flow.get("next") or "/")


def _finish_login(request, flow):
    user = User.objects.filter(email__iexact=flow["email"], is_active=True).first()
    if user is None:
        messages.error(request, "We couldn't find that account. Please sign up.")
        return redirect("/signup")
    if not user.email_verified_at:
        user.email_verified_at = timezone.now()
        user.save(update_fields=["email_verified_at"])
    moved = login_session(request, user)
    messages.success(request, "Signed in with your email code. Welcome back!")
    if moved:
        messages.info(request, "The hampers you added before signing in are now in your cart.")
    return redirect(flow.get("next") or "/")


def login_code(request):
    """Password-free sign-in: emails a 6-digit code. The next page looks the same whether or not the
    address is registered, so it can't be used to discover customer accounts."""
    if request.method != "POST":
        return redirect("/login?mode=code")
    email = clean(request.POST.get("email"), 254).lower()
    next_url = safe_next_url(request, request.POST.get("next"), "/")
    try:
        validate_email(email)
    except ValidationError:
        messages.error(request, "Please enter a valid email address.")
        request.session["failed_login_email"] = email
        return redirect("/login?mode=code")
    user = User.objects.filter(email__iexact=email, is_active=True).first()
    sent, error = otp.start(request, "login", email, name=user.full_name if user else "", next_url=next_url,
                            deliver=user is not None)
    if not sent:
        otp.clear(request)
        messages.error(request, error)
        request.session["failed_login_email"] = email
        return redirect("/login?mode=code")
    return redirect("/verify-email")


def verify_email(request):
    """Step two of sign-up and of password-free sign-in: enter the 6-digit code."""
    flow = otp.get_flow(request)
    if flow is None:
        messages.info(request, "Your verification session has ended. Please start again.")
        return redirect("/login")
    error = ""
    if request.method == "POST":
        done, error = otp.verify(request, request.POST.get("code"))
        if done:
            return _finish_signup(request, done) if done["purpose"] == "signup" else _finish_login(request, done)
        flow = otp.get_flow(request)
        if flow is None:
            messages.error(request, error)
            return redirect("/login")
    return render(request, "verify-email.html", {
        "flow": flow, "masked_email": otp.mask_email(flow["email"]), "error": error,
        "code_length": otp.CODE_LENGTH, "resend_in": otp.seconds_until_resend(flow),
        "expires_in": otp.seconds_until_expiry(flow), "valid_minutes": otp.OTP_VALID_SECONDS // 60,
    })


@require_POST
def verify_email_resend(request):
    sent, error = otp.send_code(request)
    flow = otp.get_flow(request)
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JsonResponse({"ok": sent, "error": error,
                             "resend_in": otp.seconds_until_resend(flow) if flow else 0,
                             "expires_in": otp.seconds_until_expiry(flow) if flow else 0},
                            status=200 if sent else 429)
    if sent:
        messages.success(request, "A new code is on its way. Check your inbox.")
    else:
        messages.error(request, error)
    return redirect("/verify-email")


def verify_email_change(request):
    """'Wrong email?' - go back to the form with the details already filled in."""
    flow = otp.get_flow(request)
    otp.clear(request)
    if flow and flow["purpose"] == "signup":
        data = flow["data"]
        request.session["signup_prefill"] = {"full_name": data["full_name"], "phone": data["phone"],
                                             "city": data["city"], "next": flow.get("next", "")}
        return redirect("/signup")
    return redirect("/login?mode=code")


def verifyuser(request):
    if request.method != "POST":
        return redirect("/login")
    email = clean(request.POST.get("email"), 254).lower()
    password = request.POST.get("password") or ""
    next_url = safe_next_url(request, request.POST.get("next"), "/")
    back = "/login" + (f"?next={quote(next_url)}" if next_url != "/" else "")
    request.session["failed_login_email"] = email
    if throttle.login_blocked("login", request, email):
        messages.error(request, "Too many sign-in attempts. Please wait 15 minutes, reset your password, "
                                "or sign in with an email code instead.")
        return redirect(back)
    user = User.objects.filter(email__iexact=email, is_active=True).first()
    if user is None or not user.check_password(password):
        throttle.login_failed("login", request, email)
        messages.error(request, "Invalid email or password.")
        return redirect(back)
    throttle.login_succeeded("login", request, email)
    request.session.pop("failed_login_email", None)
    moved = login_session(request, user)
    messages.success(request, "Login successful. Welcome back!")
    if moved:
        messages.info(request, "The hampers you added before signing in are now in your cart.")
    return redirect(next_url)


def logout(request):
    # Signing out changes state, so it needs a POST (a link or image on another site can't do it).
    if request.method != "POST":
        if get_current_user(request) is None:
            return redirect("/login")
        return render(request, "logout-confirm.html")
    logout_session(request)
    messages.success(request, "You have been signed out.")
    return redirect("/login")


# --------------------------------------------------------------------------- #
# Siya - AI gift assistant (see chatbot.py)
# --------------------------------------------------------------------------- #
CHAT_LIMITS = [  # (cache key prefix, max messages, window in seconds)
    ("hami-session", 25, 10 * 60),
    ("hami-ip", 60, 10 * 60),
]


def _chat_rate_limited(request):
    if not request.session.session_key:
        request.session.save()
    ids = {"hami-session": request.session.session_key, "hami-ip": _client_ip(request)}
    for prefix, limit, window in CHAT_LIMITS:
        key = f"{prefix}:{ids[prefix]}"
        cache.add(key, 0, window)
        try:
            count = cache.incr(key)
        except ValueError:
            cache.set(key, 1, window)
            count = 1
        if count > limit:
            return True
    return False


def chat_api(request):
    """GET: the conversation so far. POST {"message": "..."}: Siya's answer."""
    from . import chatbot

    if not settings.CHATBOT_ENABLED:
        return JsonResponse({"error": "The assistant is not available."}, status=404)
    if request.method == "GET":
        return JsonResponse({"name": chatbot.BOT_NAME, "welcome": chatbot.WELCOME,
                             "suggestions": chatbot.WELCOME_SUGGESTIONS,
                             "messages": chatbot.transcript(request.session),
                             "last_suggestions": chatbot.last_suggestions(request.session)})
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    try:
        payload = json.loads(request.body.decode() or "{}")
    except (ValueError, UnicodeDecodeError):
        payload = {}
    raw = payload.get("message") if isinstance(payload, dict) else ""
    message = clean(raw if isinstance(raw, str) else "", chatbot.MAX_MESSAGE_LENGTH)
    if not message:
        return JsonResponse({"error": "Please type a message."}, status=400)
    if _chat_rate_limited(request):
        return JsonResponse({"error": "You're sending messages too quickly. Please wait a few minutes."}, status=429)
    return JsonResponse(chatbot.chat(request.session, message))


@require_POST
def chat_reset(request):
    from . import chatbot
    request.session.pop(chatbot.HISTORY_KEY, None)
    request.session.pop(chatbot.SEARCH_KEY, None)
    request.session.pop(chatbot.CHIPS_KEY, None)
    return JsonResponse({"ok": True})


# --------------------------------------------------------------------------- #
# Build Your Hamper (see builder.py)
# --------------------------------------------------------------------------- #
def build_hamper(request):
    containers = [builder.container_json(c) for c in builder.active_containers()]
    return render(request, "build-hamper.html", {
        "containers": containers, "has_builder": bool(containers),
        "builder_config": {"containers": containers, "itemsUrl": "/build-hamper/api/items",
                           "addUrl": "/build-hamper/add", "perPage": builder.ITEMS_PER_PAGE,
                           "maxMessage": builder.MAX_MESSAGE,
                           "freeShipping": settings.FREE_SHIPPING_THRESHOLD},
    })


def build_hamper_items(request):
    """GET ?kind=gift|decor&container=<id>&page=<n>&q=&category= - 20 items per page, suitable ones first."""
    kind = request.GET.get("kind")
    if kind not in (BuilderItem.GIFT, BuilderItem.DECOR):
        return JsonResponse({"error": "Unknown item type."}, status=400)
    container_id = parse_int(request.GET.get("container"), None, minimum=1)
    page = parse_int(request.GET.get("page"), 1, minimum=1, maximum=500)
    items, has_more = builder.browse_items(kind, container_id, clean(request.GET.get("q"), 60),
                                           clean(request.GET.get("category"), 60), page)
    data = {"items": items, "page": page, "has_more": has_more}
    if page == 1:
        data["categories"] = builder.categories(kind, container_id)
    return JsonResponse(data)


@require_POST
def build_hamper_add(request):
    """Final step: validates the whole build on the server and puts it in the cart."""
    try:
        payload = json.loads(request.body.decode() or "{}")
    except (ValueError, UnicodeDecodeError):
        payload = None
    build, error = builder.validate_build(payload)
    if error:
        return JsonResponse({"ok": False, "error": error}, status=400)
    hamper = builder.save_build(request, get_current_user(request), build)
    messages.success(request, "Your custom hamper has been added to the cart!")
    return JsonResponse({"ok": True, "id": hamper.pk, "redirect": "/cart"})


@require_POST
def build_hamper_remove(request, pk):
    user = get_current_user(request)
    hamper = next((h for h in builder.cart_hampers(request, user) if h.pk == pk), None)
    if hamper is not None:
        hamper.delete()
        messages.success(request, "Custom hamper removed from your cart.")
    return redirect("/cart")


def cron_release_unpaid(request):
    """Called once a day by Vercel Cron (see vercel.json) as a backup for the built-in housekeeping."""
    expected = f"Bearer {settings.CRON_SECRET}" if settings.CRON_SECRET else None
    if not expected or not hmac.compare_digest(request.headers.get("Authorization", ""), expected):
        return HttpResponse(status=401)
    from .orders import release_unpaid_orders
    released = release_unpaid_orders(settings.UNPAID_ORDER_TIMEOUT_MINUTES)
    from .refunds import sync_processing_refunds
    return JsonResponse({"released": released, "refunds_updated": sync_processing_refunds()})
