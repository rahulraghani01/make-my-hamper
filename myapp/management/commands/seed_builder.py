"""Demo data for Build Your Hamper: 10 baskets/boxes, 10 gift items and 10 decorations.

    python manage.py seed_builder           # add the demo records (skips any that already exist)
    python manage.py seed_builder --clear   # remove the demo records again

Demo records are recognised by their names, so your own baskets and items are never touched.
Images reuse photos already in media/Products - replace them in the admin with real ones.
"""
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from myapp.models import BuilderItem, HamperContainer

# name, kind, description, size, capacity (gift pieces), price, stock
CONTAINERS = [
    ("Petite Wicker Basket", "basket", "Hand-woven wicker basket, perfect for a sweet little gesture.", "Small · 10 x 7 in", 4, 299, 15),
    ("Kraft Gift Bag", "bag", "Sturdy kraft paper bag with rope handles and tissue lining.", "Small · 9 x 11 in", 4, 149, 30),
    ("Classic Rattan Basket", "basket", "Our bestselling rattan basket with a sturdy handle.", "Medium · 13 x 9 in", 8, 499, 20),
    ("Pastel Round Tray", "tray", "Open round tray in soft pastel - lovely for sweets and candles.", "Medium · 12 in round", 6, 399, 12),
    ("Jute Tote Basket", "bag", "Eco-friendly jute tote that can be reused after gifting.", "Medium · 14 x 12 in", 8, 349, 18),
    ("Luxe Velvet Box", "box", "Rigid keepsake box lined with velvet and a magnetic lid.", "Large · 14 x 11 in", 12, 799, 10),
    ("Gold Foil Hamper Box", "box", "Festive gold-foiled box with a window lid.", "Large · 15 x 11 in", 12, 699, 14),
    ("Bamboo Picnic Basket", "basket", "Lidded bamboo basket with leather straps.", "Large · 16 x 11 in", 14, 1199, 8),
    ("Rustic Wooden Crate", "crate", "Pine crate that doubles as home decor.", "Extra large · 16 x 12 in", 16, 999, 8),
    ("Royal Trunk Box", "box", "Grand trunk-style box with brass corners - for big celebrations.", "Extra large · 18 x 13 in", 20, 1499, 5),
]

SMALL = ["Petite Wicker Basket", "Kraft Gift Bag"]
MEDIUM = ["Classic Rattan Basket", "Pastel Round Tray", "Jute Tote Basket"]
LARGE = ["Luxe Velvet Box", "Gold Foil Hamper Box", "Bamboo Picnic Basket", "Rustic Wooden Crate", "Royal Trunk Box"]
ALL = SMALL + MEDIUM + LARGE
OPEN_TOP = ["Pastel Round Tray", "Classic Rattan Basket", "Petite Wicker Basket", "Bamboo Picnic Basket", "Rustic Wooden Crate"]

# name, category, description, price, stock, max per hamper, featured, fits
GIFTS = [
    ("Belgian Chocolate Truffles", "Chocolates", "Box of 6 handmade truffles - dark, milk and hazelnut.", 249, 40, 3, True, ALL),
    ("Almond Rocher Box", "Chocolates", "Crunchy roasted-almond chocolates, 12 pieces.", 349, 30, 3, False, ALL),
    ("Roasted Cashew Jar", "Snacks", "200 g premium cashews, lightly salted.", 299, 35, 3, True, ALL),
    ("Butter Cookie Tin", "Snacks", "Classic Danish-style butter cookies in a keepsake tin.", 399, 25, 2, False, MEDIUM + LARGE),
    ("Darjeeling Tea Tin", "Beverages", "First-flush Darjeeling loose-leaf tea, 100 g.", 449, 20, 2, False, ALL),
    ("Cold Brew Coffee Kit", "Beverages", "Cold brew bags and a glass bottle - ready in 12 hours.", 699, 15, 1, False, LARGE),
    ("Lavender Soy Candle", "Self-care", "Hand-poured soy candle, 30-hour burn time.", 349, 30, 3, True, ALL),
    ("Rose Bath Salt Jar", "Self-care", "Himalayan bath salts with rose petals, 250 g.", 299, 25, 2, False, MEDIUM + LARGE),
    ("Personalised Ceramic Mug", "Keepsakes", "White ceramic mug - we add the name from your card message.", 399, 20, 2, False, MEDIUM + LARGE),
    ("Mini Succulent Pot", "Keepsakes", "Live succulent in a hand-painted terracotta pot.", 249, 18, 2, False, ["Pastel Round Tray"] + LARGE),
]

DECOR = [
    ("Satin Ribbon Bow", "Ribbons", "Large satin bow in blush pink.", 79, 60, 2, True, ALL),
    ("Organza Ribbon Wrap", "Ribbons", "Sheer organza ribbon tied around the hamper.", 59, 60, 2, False, ALL),
    ("Jute Twine & Tag", "Ribbons", "Rustic jute twine with a kraft gift tag.", 49, 60, 1, False, ALL),
    ("Dried Flower Bunch", "Florals", "Lavender, bunny tails and baby's breath.", 149, 30, 2, True, MEDIUM + LARGE),
    ("Fresh Rose Stem", "Florals", "Single long-stem red rose tucked into the hamper.", 99, 25, 3, False, ALL),
    ("Fairy Light String", "Lights", "Warm-white battery LED string, 2 m.", 129, 40, 1, True, MEDIUM + LARGE),
    ("Mini LED Candle", "Lights", "Flameless flickering tea light.", 69, 50, 3, False, ALL),
    ("Cellophane Wrap", "Wrapping", "Clear cellophane wrap with a gathered top.", 49, 80, 1, False, OPEN_TOP),
    ("Shredded Paper Filler", "Wrapping", "Crinkle-cut paper filler in pastel shades.", 39, 80, 1, False, ALL),
    ("Wax Seal Gift Tag", "Tags", "Kraft tag with a gold wax seal and your message.", 89, 40, 1, False, ALL),
]


class Command(BaseCommand):
    help = "Adds 10 demo baskets/boxes, 10 gift items and 10 decorations for Build Your Hamper (or --clear them)."

    def add_arguments(self, parser):
        parser.add_argument("--clear", action="store_true", help="Delete the demo records instead of adding them.")

    def handle(self, *args, **options):
        names_c = [c[0] for c in CONTAINERS]
        names_i = [g[0] for g in GIFTS + DECOR]
        if options["clear"]:
            items = BuilderItem.objects.filter(name__in=names_i)
            boxes = HamperContainer.objects.filter(name__in=names_c)
            if boxes.filter(custom_hampers__isnull=False).exists() or items.filter(hamper_lines__isnull=False).exists():
                self.stderr.write("Some demo records are used in customer hampers/orders - deactivating them instead.")
                items.update(is_active=False)
                boxes.update(is_active=False)
                return
            n_items, _ = items.delete()
            n_boxes, _ = boxes.delete()
            self.stdout.write(self.style.SUCCESS("Removed the demo builder records."))
            return

        images = self._images()

        def image(i):
            return images[i % len(images)] if images else ""

        with transaction.atomic():
            boxes, made = {}, [0, 0, 0]
            for i, (name, kind, desc, size, cap, price, stock) in enumerate(CONTAINERS):
                box, created = HamperContainer.objects.get_or_create(name=name, defaults=dict(
                    kind=kind, description=desc, size_label=size, capacity=cap, price=price,
                    stock_quantity=stock, display_order=i, image=image(i)))
                boxes[name] = box
                made[0] += created
            for slot, (kind, rows) in enumerate([(BuilderItem.GIFT, GIFTS), (BuilderItem.DECOR, DECOR)], start=1):
                for i, (name, cat, desc, price, stock, most, featured, fits) in enumerate(rows):
                    item, created = BuilderItem.objects.get_or_create(name=name, kind=kind, defaults=dict(
                        category=cat, description=desc, price=price, stock_quantity=stock, max_per_hamper=most,
                        is_featured=featured, display_order=i, image=image(10 * slot + i * 3)))
                    if created:
                        item.suitable_containers.set([boxes[n] for n in fits])
                    made[slot] += created
        self.stdout.write(self.style.SUCCESS(
            f"Added {made[0]} baskets/boxes, {made[1]} gift items and {made[2]} decorations "
            f"(existing ones skipped). Open /build-hamper to try it."))

    @staticmethod
    def _images():
        folder = Path(settings.MEDIA_ROOT) / "Products"
        if not folder.is_dir():
            return []
        skip = ("banner", "slider")
        return sorted(f"Products/{p.name}" for p in folder.iterdir()
                      if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp") and not p.name.startswith(skip)
                      and not any(s in p.name for s in skip))
