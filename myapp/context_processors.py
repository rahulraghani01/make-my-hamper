"""Data shared by every storefront page: navigation, header counts and store settings."""
from django.conf import settings

from .models import Collection, Event, HamperType, NavMenu, Occasion, Recipient, Wishlist
from .utils import cart_count, get_current_user, guest_wishlist_ids

TAXONOMY_SOURCES = {
    "occasion": Occasion,
    "event": Event,
    "hamper_type": HamperType,
    "recipient": Recipient,
    "collection": Collection,
}


def _path(url):
    return url.split("?")[0].split("#")[0].rstrip("/") or "/"


def build_navigation(current_path="/"):
    current = _path(current_path)
    menus = []
    for menu in NavMenu.objects.filter(is_active=True).prefetch_related("links"):
        if menu.source == "custom":
            children = [{"title": link.title, "url": link.url} for link in menu.links.all() if link.is_active]
        else:
            model = TAXONOMY_SOURCES[menu.source]
            children = [{"title": item.name, "url": item.url}
                        for item in model.objects.filter(is_active=True, show_in_menu=True)]
        menu_path = _path(menu.url)
        if menu_path == "/":
            active = current == "/"
        else:
            paths = {menu_path} | {_path(c["url"]) for c in children}
            active = current in paths or current.startswith(menu_path + "/")
        menus.append({"title": menu.title, "url": menu.url, "children": children,
                      "wide": len(children) > 8, "active": active})
    return menus


def store(request):
    if request.path.startswith(f"/{settings.ADMIN_URL}/"):
        return {}

    user = get_current_user(request)
    wishlist_ids = set()
    if user:
        wishlist_ids = set(Wishlist.objects.filter(user=user).values_list("product_id", flat=True))
    else:
        wishlist_ids = set(guest_wishlist_ids(request))

    return {
        "current_user": user,
        "cart_count": cart_count(request),
        "wishlist_count": len(wishlist_ids),
        "wishlist_ids": wishlist_ids,
        "nav_menus": build_navigation(request.path),
        "footer_occasions": Occasion.objects.filter(is_active=True, show_in_menu=True)[:6],
        "footer_hamper_types": HamperType.objects.filter(is_active=True, show_in_menu=True)[:6],
        "store_name": settings.STORE_NAME,
        "store_tagline": settings.STORE_TAGLINE,
        "store_contact": settings.STORE_CONTACT,
        "store_social": settings.STORE_SOCIAL,
        "free_shipping_threshold": settings.FREE_SHIPPING_THRESHOLD,
        "chatbot_enabled": settings.CHATBOT_ENABLED,
    }
