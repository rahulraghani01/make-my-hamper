"""Runs light housekeeping in the background of normal page requests, so the store works
without a separate scheduler (Task Scheduler / cron can still run the command as well)."""
import logging
import threading

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)
RELEASE_EVERY_SECONDS = 5 * 60


def _release():
    from django.db import close_old_connections

    from .orders import release_unpaid_orders
    try:
        released = release_unpaid_orders(settings.UNPAID_ORDER_TIMEOUT_MINUTES)
        if released:
            logger.info("Released unpaid orders: %s", ", ".join(released))
    except Exception:
        logger.exception("release_unpaid_orders failed")
    try:
        from .refunds import sync_processing_refunds
        sync_processing_refunds()
    except Exception:
        logger.exception("sync_processing_refunds failed")
    finally:
        close_old_connections()


class HousekeepingMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        # cache.add succeeds for only one request per interval
        if getattr(settings, "AUTO_RELEASE_UNPAID_ORDERS", True) and \
                cache.add("housekeeping:release-unpaid", 1, RELEASE_EVERY_SECONDS):
            if getattr(settings, "HOUSEKEEPING_INLINE", False):
                _release()  # serverless: run now (a thread would be frozen once the reply is sent)
            else:
                threading.Thread(target=_release, daemon=True).start()
        return response


class NotFoundPageMiddleware:
    """While DEBUG is on, Django shows its yellow technical 404 page for unknown URLs.
    This swaps it for the store's own 404 page so it can be seen during development too.
    (With DEBUG off, handler404 in urls.py does the same job.)"""

    SKIP = ("/static/", "/media/")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if (settings.DEBUG and response.status_code == 404 and not getattr(response, "is_custom_404", False)
                and not request.path.startswith(self.SKIP + (f"/{settings.ADMIN_URL}/",))
                and "text/html" in response.get("Content-Type", "")):
            from .views import not_found
            return not_found(request)
        return response
