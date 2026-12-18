"""Shared helpers: session authentication, cart pricing, catalogue querysets."""
from decimal import Decimal
from functools import wraps
from urllib.parse import quote

from django.conf import settings
from django.contrib import messages
from django.db.models import Sum
from django.shortcuts import redirect
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.http import url_has_allowed_host_and_scheme

from .models import Cart, CartItem, Product, User

RECENTLY_VIEWED_KEY = "recently_viewed"
RECENTLY_VIEWED_LIMIT = 8


# --------------------------------------------------------------------------- #
# Session authentication
# --------------------------------------------------------------------------- #
def session_auth_hash(user):
    """Changes whenever the password changes, so other signed-in sessions end after a reset."""
    return salted_hmac("myapp.session_auth_hash", user.password, algorithm="sha256").hexdigest()


def get_current_user(request):
    """Returns the logged-in customer (cached on the request) or None."""
    if not hasattr(request, "_mmh_user"):
        user = None
        uid = request.session.get("login_id")
        if uid:
            user = User.objects.filter(id=uid, is_active=True).first()
            stored_hash = request.session.get("login_hash")
            if user is not None and stored_hash is None:
                request.session["login_hash"] = session_auth_hash(user)  # sessions from before this check
            elif user is not None and not constant_time_compare(stored_hash, session_auth_hash(user)):
                user = None
            if user is None:
                logout_session(request)
        request._mmh_user = user
    return request._mmh_user


def login_session(request, user):
    """Signs the customer in and moves any guest cart into their saved cart.

    Returns the number of guest cart lines that were moved.
    """
    from .builder import move_guest_hampers
    old_session_key = request.session.session_key
    saved_ids = guest_wishlist_ids(request)
    request.session.cycle_key()  # prevent session fixation
    move_guest_hampers(old_session_key, user)
    if saved_ids:
        merge_guest_wishlist(request, user, saved_ids)
        request.session.pop(GUEST_WISHLIST_KEY, None)
    request.session["login_id"] = user.id
    request.session["login_username"] = user.full_name
    request.session["login_email"] = user.email
    request.session["login_hash"] = session_auth_hash(user)
    request._mmh_user = user
    return merge_guest_cart(request, user)


GUEST_WISHLIST_KEY = "guest_wishlist"
GUEST_WISHLIST_MAX = 100


def guest_wishlist_ids(request):
    """Product ids a signed-out visitor has saved (kept in their session)."""
    ids = request.session.get(GUEST_WISHLIST_KEY) or []
    return [i for i in ids if isinstance(i, int)]


def save_guest_wishlist(request, ids):
    request.session[GUEST_WISHLIST_KEY] = list(dict.fromkeys(ids))[-GUEST_WISHLIST_MAX:]


def merge_guest_wishlist(request, user, ids):
    """After sign-in: hampers saved as a guest join the customer's wishlist."""
    from .models import Product, Wishlist
    for product in Product.objects.filter(id__in=ids, is_active=True):
        Wishlist.objects.get_or_create(user=user, product=product)


def refresh_session_hash(request, user):
    """Keeps the current session signed in after the customer changes their own password."""
    request.session["login_hash"] = session_auth_hash(user)


def logout_session(request):
    for key in ("login_id", "login_username", "login_email", "login_hash"):
        request.session.pop(key, None)
    request._mmh_user = None


def safe_next_url(request, url, fallback="/"):
    if url and url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()},
                                               require_https=request.is_secure()):
        return url
    return fallback


def referer_path(request, fallback="/"):
    return safe_next_url(request, request.META.get("HTTP_REFERER"), fallback)


def login_required(view):
    """Redirects anonymous visitors to the login page and back afterwards."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        user = get_current_user(request)
        if user is None:
            messages.info(request, "Please sign in to continue.")
            next_url = request.get_full_path() if request.method == "GET" else referer_path(request)
            return redirect("/login?next=" + quote(next_url))
        request.customer = user
        return view(request, *args, **kwargs)

    return wrapper


# --------------------------------------------------------------------------- #
# Catalogue
# --------------------------------------------------------------------------- #
def product_queryset():
    return Product.active.prefetch_related("images")


def get_product_or_none(**lookup):
    return product_queryset().filter(**lookup).first()


def remember_viewed(request, product):
    viewed = [pid for pid in request.session.get(RECENTLY_VIEWED_KEY, []) if pid != product.id]
    request.session[RECENTLY_VIEWED_KEY] = ([product.id] + viewed)[:RECENTLY_VIEWED_LIMIT]


def recently_viewed(request, exclude_id=None):
    ids = [pid for pid in request.session.get(RECENTLY_VIEWED_KEY, []) if pid != exclude_id]
    products = {p.id: p for p in product_queryset().filter(id__in=ids)}
    return [products[pid] for pid in ids if pid in products]


# --------------------------------------------------------------------------- #
# Cart pricing - always computed on the server from current product prices
# --------------------------------------------------------------------------- #
def get_cart(user, create=True):
    if create:
        cart, _ = Cart.objects.get_or_create(user=user)
        return cart
    return Cart.objects.filter(user=user).first()


# Guest cart: visitors who are not signed in keep their cart in the session as
# {"<product id>": {"q": quantity, "m": gift message}}. Only ids and quantities are
# stored - prices are always read from the database. It is merged into the
# customer's saved cart when they sign in or create an account.
GUEST_CART_KEY = "guest_cart"


def guest_cart_data(request):
    raw = request.session.get(GUEST_CART_KEY)
    if not isinstance(raw, dict):
        return {}
    data = {}
    for key, entry in raw.items():
        quantity = parse_int(entry.get("q"), minimum=1, maximum=CartItem.MAX_QUANTITY) if isinstance(entry, dict) else None
        if parse_int(key, minimum=1) and quantity:
            data[str(key)] = {"q": quantity, "m": str(entry.get("m") or "")[:300]}
    return data


def save_guest_cart(request, data):
    if data:
        request.session[GUEST_CART_KEY] = data
    else:
        request.session.pop(GUEST_CART_KEY, None)


class GuestCartItem:
    """Session cart line with the same interface the cart views and templates use for CartItem.

    Its id is the product id, so /cart/update/<id> and /cart/remove/<id> work for guests too.
    """

    MAX_QUANTITY = CartItem.MAX_QUANTITY

    def __init__(self, request, product, quantity, gift_message=""):
        self._request = request
        self.id = product.id
        self.product = product
        self.quantity = quantity
        self.gift_message = gift_message

    @property
    def line_total(self):
        return self.product.selling_price * self.quantity

    @property
    def line_original_total(self):
        return self.product.original_price * self.quantity

    def save(self, **kwargs):
        data = guest_cart_data(self._request)
        data[str(self.product.id)] = {"q": self.quantity, "m": self.gift_message}
        save_guest_cart(self._request, data)

    def delete(self):
        data = guest_cart_data(self._request)
        data.pop(str(self.product.id), None)
        save_guest_cart(self._request, data)


def cart_items(request):
    """Lines in the visitor's cart (saved cart when signed in, session cart otherwise)."""
    user = get_current_user(request)
    if user:
        cart = get_cart(user, create=False)
        if cart is None:
            return []
        return list(cart.items.filter(product__is_active=True)
                    .select_related("product").prefetch_related("product__images"))
    data = guest_cart_data(request)
    products = {p.id: p for p in product_queryset().filter(id__in=[int(k) for k in data])}
    return [GuestCartItem(request, products[int(k)], v["q"], v["m"]) for k, v in data.items() if int(k) in products]


def find_cart_item(request, item_id):
    user = get_current_user(request)
    if user:
        return CartItem.objects.filter(id=item_id, cart__user=user).select_related("product").first()
    return next((item for item in cart_items(request) if item.id == item_id), None)


def cart_count(request):
    from .models import CustomHamper
    user = get_current_user(request)
    if user:
        products = CartItem.objects.filter(cart__user=user, product__is_active=True).aggregate(n=Sum("quantity"))["n"] or 0
        return products + CustomHamper.objects.filter(status="cart", user=user).count()
    custom = (CustomHamper.objects.filter(status="cart", user=None, session_key=request.session.session_key).count()
              if request.session.session_key else 0)
    return sum(v["q"] for v in guest_cart_data(request).values()) + custom


def add_to_cart(request, product, quantity, gift_message="", user=None):
    """Adds a product to the signed-in customer's cart, or the session cart for guests.

    Quantities are capped at the available stock and CartItem.MAX_QUANTITY.
    Returns (ok, message).
    """
    user = user or get_current_user(request)
    if not product.is_active:
        return False, "This hamper is no longer available."
    if product.stock_quantity <= 0:
        return False, f"Sorry, {product.name} is currently out of stock."
    if user:
        cart = get_cart(user)
        item = CartItem.objects.filter(cart=cart, product=product).first() \
            or CartItem(cart=cart, product=product, quantity=0)
    else:
        entry = guest_cart_data(request).get(str(product.id))
        item = GuestCartItem(request, product, entry["q"] if entry else 0, entry["m"] if entry else "")
    current = item.quantity
    allowed = min(product.stock_quantity, CartItem.MAX_QUANTITY)
    if current >= allowed:
        return False, f"You already have the maximum available quantity ({allowed}) of {product.name} in your cart."
    item.quantity = min(current + quantity, allowed)
    if gift_message:
        item.gift_message = gift_message
    item.save()
    if item.quantity < current + quantity:
        return True, f"Only {allowed} available - your cart has been updated to {item.quantity}."
    return True, f"{product.name} added to your cart."


def merge_guest_cart(request, user):
    """Moves the session cart into the customer's saved cart after sign-in."""
    data = guest_cart_data(request)
    if not data:
        return 0
    moved = 0
    products = {p.id: p for p in product_queryset().filter(id__in=[int(k) for k in data])}
    for key, entry in data.items():
        product = products.get(int(key))
        if product and add_to_cart(request, product, entry["q"], entry["m"], user=user)[0]:
            moved += 1
    save_guest_cart(request, {})
    return moved


def shipping_for(amount):
    if amount <= 0 or amount >= Decimal(settings.FREE_SHIPPING_THRESHOLD):
        return Decimal("0")
    return Decimal(settings.SHIPPING_CHARGE)


def cart_summary(items):
    """Server-side totals for a list of cart lines (CartItem or GuestCartItem)."""
    items = list(items or [])
    subtotal = sum((i.line_original_total for i in items), Decimal("0"))
    total = sum((i.line_total for i in items), Decimal("0"))
    discount = subtotal - total
    shipping = shipping_for(total)
    issues = []
    for item in items:
        stock = item.product.stock_quantity
        item.max_quantity = max(min(stock, item.MAX_QUANTITY), 1)
        if stock == 0:
            item.stock_issue = "This hamper is currently out of stock."
        elif item.quantity > stock:
            item.stock_issue = f"Only {stock} left in stock - please reduce the quantity."
        else:
            item.stock_issue = ""
        if item.stock_issue:
            issues.append(f"{item.product.name}: {item.stock_issue}")
    remaining_for_free = max(Decimal(settings.FREE_SHIPPING_THRESHOLD) - total, Decimal("0")) if total else Decimal("0")
    return {
        "items": items,
        "count": sum(i.quantity for i in items),
        "subtotal": subtotal,
        "discount": discount,
        "total": total,
        "shipping": shipping,
        "grand_total": total + shipping,
        "issues": issues,
        "free_shipping_remaining": remaining_for_free,
    }


def parse_int(value, default=None, minimum=None, maximum=None):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    if minimum is not None and number < minimum:
        return default
    if maximum is not None and number > maximum:
        return default
    return number


def clamp_int(value, default, minimum, maximum):
    """Like parse_int, but numbers outside the range are pulled to the nearest limit (50 -> 10)."""
    number = parse_int(value)
    if number is None:
        return default
    return max(minimum, min(number, maximum))


def parse_decimal(value):
    try:
        number = Decimal(str(value).strip())
    except Exception:
        return None
    return number if number.is_finite() and number >= 0 else None
