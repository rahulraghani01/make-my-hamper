"""Build Your Hamper: browse helpers, validation, cart lines and stock handling for custom hampers.

A custom hamper = one basket / box (HamperContainer) + gift items + decorations (BuilderItem).
Only items marked "suitable for" the chosen basket can be added, and the basket's capacity limits
how many gift items fit. Prices are always taken from the database, never from the browser.

In the cart a custom hamper is one line (quantity 1). CustomCartLine gives it the same interface
as a normal cart line, so cart totals, stock checks and templates work unchanged.
"""
from decimal import Decimal

from django.db.models import Case, Exists, F, IntegerField, OuterRef, Q, Value, When

from .models import BuilderItem, CustomHamper, CustomHamperLine, HamperContainer

ITEMS_PER_PAGE = 20
MAX_MESSAGE = 300


# --------------------------------------------------------------------------- #
# Browsing
# --------------------------------------------------------------------------- #
def active_containers():
    return HamperContainer.objects.filter(is_active=True)


def container_json(c):
    return {"id": c.id, "name": c.name, "kind": c.get_kind_display(), "description": c.description,
            "size": c.size_label, "capacity": c.capacity, "price": float(c.price), "image": c.image_url,
            "in_stock": c.stock_quantity > 0}


def item_json(item, fits):
    return {"id": item.id, "kind": item.kind, "name": item.name, "category": item.category,
            "description": item.description, "price": float(item.price), "image": item.image_url,
            "in_stock": item.stock_quantity > 0, "max": max(1, min(item.max_per_hamper, item.stock_quantity)),
            "fits": bool(fits), "fits_in": [c.id for c in item.suitable_containers.all()]}


def browse_items(kind, container_id=None, query="", category="", page=1):
    """One page of gift items or decorations. Items suitable for the basket come first."""
    qs = BuilderItem.objects.filter(kind=kind, is_active=True)
    if query:
        qs = qs.filter(Q(name__icontains=query) | Q(category__icontains=query) | Q(description__icontains=query))
    if category:
        qs = qs.filter(category__iexact=category)
    suitable = BuilderItem.suitable_containers.through.objects.filter(builderitem_id=OuterRef("pk"),
                                                                      hampercontainer_id=container_id or 0)
    qs = qs.annotate(fits=Exists(suitable),
                     available=Case(When(stock_quantity__gt=0, then=Value(1)), default=Value(0),
                                    output_field=IntegerField()))
    qs = qs.order_by("-fits", "-available", "-is_featured", "display_order", "name", "id") \
        .prefetch_related("suitable_containers")
    start = (max(page, 1) - 1) * ITEMS_PER_PAGE
    rows = list(qs[start:start + ITEMS_PER_PAGE + 1])
    return [item_json(i, i.fits) for i in rows[:ITEMS_PER_PAGE]], len(rows) > ITEMS_PER_PAGE


def categories(kind, container_id=None):
    qs = BuilderItem.objects.filter(kind=kind, is_active=True).exclude(category="")
    if container_id:
        qs = qs.filter(suitable_containers=container_id)
    return sorted(set(qs.values_list("category", flat=True)), key=str.lower)


# --------------------------------------------------------------------------- #
# Validation & saving
# --------------------------------------------------------------------------- #
def _quantities(rows):
    out = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        try:
            item_id, qty = int(row.get("id")), int(row.get("qty", 1))
        except (TypeError, ValueError):
            continue
        if qty > 0:
            out[item_id] = out.get(item_id, 0) + qty
    return out


def validate_build(payload):
    """Checks a build sent by the browser. Returns (build, error)."""
    if not isinstance(payload, dict):
        return None, "Something went wrong. Please try again."
    try:
        container = active_containers().filter(id=int(payload.get("container"))).first()
    except (TypeError, ValueError):
        container = None
    if container is None:
        return None, "Please choose a basket or box first."
    if container.stock_quantity <= 0:
        return None, f"Sorry, {container.name} is out of stock. Please choose another basket."

    gifts, decor = _quantities(payload.get("items")), _quantities(payload.get("decor"))
    if not gifts:
        return None, "Add at least one gift item to your hamper."
    if set(gifts) & set(decor):  # the same item can't be counted in both lists
        return None, "Some items are no longer available. Please review your selection."
    wanted = {**gifts, **decor}
    items = {i.id: i for i in BuilderItem.objects.filter(id__in=wanted, is_active=True)
             .prefetch_related("suitable_containers")}
    lines = []
    for expected, chosen in (("gift", gifts), ("decor", decor)):
        for item_id, qty in chosen.items():
            item = items.get(item_id)
            if item is None or item.kind != expected:
                return None, "Some items are no longer available. Please review your selection."
            if container not in item.suitable_containers.all():
                return None, f"{item.name} doesn't fit in {container.name}. Please remove it."
            if qty > item.max_per_hamper:
                return None, f"You can add up to {item.max_per_hamper} of {item.name}."
            if qty > item.stock_quantity:
                return None, f"Only {item.stock_quantity} of {item.name} left in stock."
            lines.append((item, qty))
    pieces = sum(gifts.values())
    if container.capacity and pieces > container.capacity:
        return None, f"{container.name} holds up to {container.capacity} items - you have {pieces}."
    message = str(payload.get("message") or "").strip()[:MAX_MESSAGE]
    return {"container": container, "lines": lines, "message": message}, ""


def owner_filter(request, user):
    if user:
        return {"user": user}
    if not request.session.session_key:
        request.session.save()
    return {"user": None, "session_key": request.session.session_key}


def save_build(request, user, build):
    hamper = CustomHamper.objects.create(container=build["container"], message=build["message"],
                                         **owner_filter(request, user))
    CustomHamperLine.objects.bulk_create([CustomHamperLine(custom_hamper=hamper, item=item, quantity=qty)
                                          for item, qty in build["lines"]])
    return hamper


def cart_hampers(request, user):
    """Custom hampers in this visitor's cart."""
    if not user and not request.session.session_key:
        return []
    return list(CustomHamper.objects.filter(status="cart", **owner_filter(request, user))
                .select_related("container").prefetch_related("lines__item__suitable_containers")
                .order_by("created_at"))


def move_guest_hampers(old_session_key, user):
    """After sign-in: the guest's custom hampers move into the customer's cart."""
    if old_session_key:
        CustomHamper.objects.filter(status="cart", user=None, session_key=old_session_key) \
            .update(user=user, session_key="")


# --------------------------------------------------------------------------- #
# Cart line
# --------------------------------------------------------------------------- #
class _HamperAsProduct:
    """The bits of the Product interface the cart and checkout templates use."""

    def __init__(self, hamper, total, available):
        self.id = None
        self.name = f"Custom Hamper · {hamper.container.name}"
        self.url = "/build-hamper"
        self.image_url = hamper.container.image_url
        self.selling_price = self.original_price = total
        self.discount_percent = 0
        self.is_personalizable = False
        self.stock_quantity = 1 if available else 0
        self.in_stock = available


class CustomCartLine:
    is_custom = True
    MAX_QUANTITY = 1

    def __init__(self, hamper):
        self.hamper = hamper
        self.id = hamper.pk
        self.quantity = 1
        self.gift_message = hamper.message
        self.contents = hamper.contents()
        total = hamper.total
        self.product = _HamperAsProduct(hamper, total, self.is_available())

    def is_available(self):
        c = self.hamper.container
        if not c.is_active or c.stock_quantity < 1:
            return False
        for line in self.hamper.lines.all():
            item = line.item
            if (not item.is_active or item.stock_quantity < line.quantity
                    or c.id not in {s.id for s in item.suitable_containers.all()}):
                return False
        return True

    @property
    def line_total(self):
        return self.product.selling_price

    @property
    def line_original_total(self):
        return self.product.original_price


def cart_lines(request, user):
    return [CustomCartLine(h) for h in cart_hampers(request, user)]


# --------------------------------------------------------------------------- #
# Ordering (called inside the checkout transaction)
# --------------------------------------------------------------------------- #
def lock_and_check(hampers):
    """Locks every component and checks stock across all custom hampers. Returns (prices, error)."""
    need_containers, need_items = {}, {}
    for h in hampers:
        need_containers[h.container_id] = need_containers.get(h.container_id, 0) + 1
        for line in h.lines.all():
            need_items[line.item_id] = need_items.get(line.item_id, 0) + line.quantity
    containers = {c.id: c for c in HamperContainer.objects.select_for_update().filter(id__in=need_containers)}
    items = {i.id: i for i in BuilderItem.objects.select_for_update().filter(id__in=need_items)}
    for cid, qty in need_containers.items():
        c = containers.get(cid)
        if c is None or not c.is_active or c.stock_quantity < qty:
            return None, "A basket in your custom hamper is no longer available. Please rebuild it."
    for iid, qty in need_items.items():
        i = items.get(iid)
        if i is None or not i.is_active or i.stock_quantity < qty:
            name = i.name if i else "An item"
            return None, f"{name} in your custom hamper is out of stock. Please update your hamper."
    totals = {h.pk: containers[h.container_id].price
              + sum((items[line.item_id].price * line.quantity for line in h.lines.all()), Decimal("0"))
              for h in hampers}
    return {"totals": totals, "containers": need_containers, "items": need_items}, ""


def consume(locked, hampers, order):
    for cid, qty in locked["containers"].items():
        HamperContainer.objects.filter(id=cid).update(stock_quantity=F("stock_quantity") - qty)
    for iid, qty in locked["items"].items():
        BuilderItem.objects.filter(id=iid).update(stock_quantity=F("stock_quantity") - qty)
    CustomHamper.objects.filter(pk__in=[h.pk for h in hampers]).update(status="ordered", order=order)


def restock(custom_hamper):
    """Returns a cancelled custom hamper's basket and items to stock."""
    if custom_hamper is None:
        return
    HamperContainer.objects.filter(id=custom_hamper.container_id).update(stock_quantity=F("stock_quantity") + 1)
    for line in custom_hamper.lines.all():
        BuilderItem.objects.filter(id=line.item_id).update(stock_quantity=F("stock_quantity") + line.quantity)
