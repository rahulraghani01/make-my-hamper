"""Cancels online-payment orders that were never paid and returns their stock.

Schedule it (cron / Windows Task Scheduler) every 15 minutes:
    python manage.py release_unpaid_orders
"""
from django.conf import settings
from django.core.management.base import BaseCommand

from myapp.orders import release_unpaid_orders


class Command(BaseCommand):
    help = "Cancel online orders left unpaid longer than UNPAID_ORDER_TIMEOUT_MINUTES and release their stock."

    def add_arguments(self, parser):
        parser.add_argument("--minutes", type=int, default=settings.UNPAID_ORDER_TIMEOUT_MINUTES,
                            help="Age in minutes after which an unpaid order is released.")

    def handle(self, *args, minutes, **options):
        if minutes < 5:
            self.stderr.write("Use at least 5 minutes so customers can finish paying.")
            return
        released = release_unpaid_orders(minutes)
        if released:
            self.stdout.write(self.style.SUCCESS(f"Released {len(released)} unpaid order(s): {', '.join(released)}"))
        else:
            self.stdout.write("No unpaid orders to release.")
