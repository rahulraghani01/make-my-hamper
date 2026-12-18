"""
Seeds the Make My Hamper navigation and catalogue structure.

    python manage.py seed_store            # navigation, occasions, events, hamper types, recipients, collections
    python manage.py seed_store --demo     # ...plus a starter set of demo hampers with photos

Safe to run repeatedly: existing records (matched by slug / title) are left as they are.
"""
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.files import File
from django.core.management.base import BaseCommand
from django.db import transaction

from myapp.models import (Collection, Event, HamperType, NavMenu, NavMenuLink, Occasion, Product, ProductImage,
                          Recipient)

IMG = Path(settings.BASE_DIR) / "myapp" / "static" / "assets" / "img"

# (name, slug, show_in_menu, show_on_home, image, description)
OCCASIONS = [
    ("Birthday", "birthday", True, True, "hero/slider-4.jpg", "Hampers that make birthdays sweeter, brighter and more memorable."),
    ("Anniversary", "anniversary", True, True, "gallery/07.jpg", "Celebrate love stories with hampers made for two."),
    ("Wedding", "wedding", True, True, "gallery/01.jpg", "Elegant hampers for the newlyweds, the families and the wedding party."),
    ("Engagement", "engagement", True, False, "", "Mark the beginning of forever with a thoughtful hamper."),
    ("Valentine's Day", "valentines-day", True, True, "choose/01.jpg", "Say it with a hamper full of love."),
    ("Mother's Day", "mothers-day", True, False, "", "Pamper the woman who does it all."),
    ("Father's Day", "fathers-day", True, False, "", "Thoughtful hampers for the hero of the family."),
    ("Raksha Bandhan", "raksha-bandhan", True, False, "", "Celebrate the sibling bond with sweet surprises."),
    ("Diwali", "diwali", True, False, "", "Festive hampers to light up the season of joy."),
    ("Christmas", "christmas", True, False, "", "Wrap up the year with festive cheer."),
    ("Baby Shower", "baby-shower", True, True, "hero/slider-2.jpg", "Gentle, joyful hampers to welcome the little one."),
    ("Graduation", "graduation", True, False, "", "Cheer on new beginnings and big achievements."),
    ("Festivals", "festivals", False, True, "banner/popup-banner.jpg", "Festive hampers for Diwali, Rakhi, Christmas and every celebration in between."),
]
EVENTS = [
    ("Corporate Events", "corporate-events", "Client gifting, employee appreciation and conference hampers - with bulk and branding options."),
    ("Birthday Celebrations", "birthday-celebrations", "Return gifts and party hampers for birthday celebrations."),
    ("Wedding Events", "wedding-events", "Welcome hampers, bridesmaid boxes and wedding favours."),
    ("Baby Shower Events", "baby-shower-events", "Favours and hampers for baby shower celebrations."),
    ("Festive Events", "festive-events", "Hampers for festive gatherings, pujas and get-togethers."),
    ("Personal Celebrations", "personal-celebrations", "Promotions, housewarmings, milestones and every little win."),
]
HAMPER_TYPES = [
    ("Snack Bite", "snack-bite", True, "banner/shop-banner.jpg", "Crunchy, savoury and sweet snacks packed for sharing."),
    ("Chocolate Maze", "chocolate-maze", True, "product/10.png", "A delightful maze of chocolates for every chocolate lover."),
    ("Sweet Treats", "sweet-treats", False, "", "Mithai, cookies and confections for a sweet celebration."),
    ("Dry Fruit Hamper", "dry-fruit-hamper", True, "banner/popup-banner.jpg", "Premium dry fruits and nuts, beautifully presented."),
    ("Beauty Hamper", "beauty-hamper", True, "product/16.png", "Fragrances and beauty essentials to pamper them."),
    ("Self Care Hamper", "self-care-hamper", True, "gallery/04.jpg", "Relaxing self-care rituals in a box."),
    ("Luxury Hamper", "luxury-hamper", True, "product/06.png", "Our most indulgent hampers for unforgettable moments."),
    ("Personalized Hamper", "personalized-hamper", False, "gallery/05.jpg", "Hampers with personal messages and thoughtfully chosen surprises."),
    ("Tea and Coffee Hamper", "tea-and-coffee-hamper", False, "product/21.png", "Brews, mugs and nibbles for the tea and coffee lover."),
    ("Gourmet Hamper", "gourmet-hamper", False, "", "Fine foods and gourmet treats for the connoisseur."),
    ("Celebration Hamper", "celebration-hamper", False, "", "Everything you need to make a celebration complete."),
]
# (name, slug, menu, home, home_label, image)
RECIPIENTS = [
    ("Father", "father", True, True, "For Father", "gallery/02.jpg"),
    ("Mother", "mother", True, True, "For Mother", "gallery/06.jpg"),
    ("Brother", "brother", True, True, "For Brother", "about/01.jpg"),
    ("Sister", "sister", True, True, "For Sister", "banner/side-banner.jpg"),
    ("Husband", "husband", True, False, "", ""),
    ("Wife", "wife", True, False, "", ""),
    ("Boyfriend", "boyfriend", True, False, "", ""),
    ("Girlfriend", "girlfriend", True, False, "", ""),
    ("Friends", "friends", True, True, "For Friends", "about/03.jpg"),
    ("Kids", "kids", True, False, "", ""),
    ("Colleagues", "colleagues", True, False, "", ""),
    ("Parents", "parents", True, False, "", ""),
    ("Partner", "partner", False, True, "For Partner", "gallery/07.jpg"),
]
# (name, slug, rule, max_price, menu, home, image, description)
COLLECTIONS = [
    ("Trending", "trending", "trending", None, True, True, "hero/slider-5.jpg", "The hampers everyone is loving right now."),
    ("Our Specials", "our-specials", "featured", None, True, True, "gallery/01.jpg", "Signature hampers, curated by our gifting team."),
    ("Best Deal", "best-deal", "best_deal", None, True, True, "about/02.jpg", "Beautiful hampers at our best prices."),
    ("Under ₹399", "under-399", "price", 399, True, False, "", "Little gestures that say a lot."),
    ("Under ₹499", "under-499", "price", 499, True, False, "", "Sweet surprises under ₹499."),
    ("Under ₹799", "under-799", "price", 799, True, False, "", "Thoughtful gifts under ₹799."),
    ("Under ₹999", "under-999", "price", 999, True, False, "", "Beautiful hampers under ₹999."),
    ("Under ₹1999", "under-1999", "price", 1999, True, False, "", "Premium hampers under ₹1,999."),
    ("Under ₹2999", "under-2999", "price", 2999, True, False, "", "Luxury hampers under ₹2,999."),
    ("Budget-Friendly Gifts", "budget-friendly-gifts", "price", 999, False, True, "hero/slider-6.jpg", "Big smiles, small budgets - hampers under ₹999."),
]
NAVIGATION = [
    ("HOME", "/", "custom", []),
    ("SHOP", "/shop", "custom", [("All Hampers", "/shop"), ("New Arrivals", "/shop?tab=new"), ("Featured Hampers", "/shop?tab=featured")]),
    ("OCCASION", "/occasion", "occasion", []),
    ("EVENT", "/event", "event", []),
    ("TYPES OF HAMPER", "/hamper-types", "hamper_type", []),
    ("FOR", "/for", "recipient", []),
    ("COLLECTIONS", "/collections", "collection", []),
    ("ABOUT US", "/about", "custom", [("Our Story", "/about#our-story"), ("Our Mission", "/about#our-mission")]),
    ("CONTACT US", "/contact", "custom", [("Contact Information", "/contact#contact-info"), ("Contact Form", "/contact#contact-form")]),
]

STANDARD_SPECS = "Packaging: Premium gift box with ribbon\nMessage card: Included\nShelf life: Mentioned on each product"
STANDARD_CUSTOM = "Personalised message card\nChoice of ribbon colour\nAdd-on greeting card on request"

# Demo hampers: name, image, original, selling, stock, types, occasions, events, recipients, flags, contents, short
DEMO_PRODUCTS = [
    ("Classic Chocolate Maze Hamper", "product/10.png", 1099, 899, 25, ["chocolate-maze"], ["birthday", "valentines-day", "christmas"], ["birthday-celebrations"], ["friends", "kids", "girlfriend"], "trending featured",
     "Assorted milk & dark chocolates\nChocolate wafer bars\nCaramel-filled truffles\nCocoa-dusted almonds\nGreeting card", "A generous assortment of chocolates for the sweetest celebrations."),
    ("Midnight Bloom Beauty Hamper", "product/16.png", 2299, 1899, 12, ["beauty-hamper", "luxury-hamper"], ["birthday", "anniversary", "mothers-day"], [], ["mother", "sister", "wife", "girlfriend"], "trending",
     "Eau de parfum (50 ml)\nScented body lotion\nVelvet pouch\nMini scented candle\nMessage card", "A signature fragrance and pampering essentials, elegantly boxed."),
    ("Teddy Hug Celebration Box", "product/18.png", 899, 749, 30, ["celebration-hamper"], ["valentines-day", "birthday"], ["birthday-celebrations"], ["girlfriend", "wife", "kids"], "trending new",
     "Plush teddy bear with heart\nHeart-shaped chocolates\nRose-scented candle\nLove notes card", "A cuddly teddy and sweet treats to send a warm hug."),
    ("Morning Brew Tea & Coffee Hamper", "product/21.png", 799, 649, 40, ["tea-and-coffee-hamper"], ["fathers-day", "birthday"], ["corporate-events"], ["father", "colleagues", "brother"], "new",
     "Printed ceramic mug\nPremium ground coffee\nAssam & green tea sachets\nButter cookies\nMessage card", "Everything for the perfect cup - a mug, fine brews and cookies."),
    ("Rose Romance Hamper", "product/25.png", 1599, 1299, 18, ["personalized-hamper", "celebration-hamper"], ["anniversary", "valentines-day", "engagement"], [], ["wife", "girlfriend", "partner"], "featured",
     "Bunch of preserved red roses\nBelgian chocolate box\nScented candle\nPersonalised love note", "Romantic red roses paired with chocolates and a personal note."),
    ("Birthday Cake & Treats Hamper", "product/20.png", 1199, 999, 15, ["sweet-treats", "celebration-hamper"], ["birthday"], ["birthday-celebrations"], ["kids", "friends", "sister"], "trending",
     "Chocolate truffle cake (500 g)\nBirthday candles\nCookies jar\nParty poppers\nBirthday card", "A party in a box with cake, cookies and birthday cheer."),
    ("Royal Navy Luxury Hamper", "product/06.png", 3299, 2799, 8, ["luxury-hamper", "gourmet-hamper"], ["wedding", "anniversary", "engagement"], ["wedding-events", "corporate-events"], ["husband", "parents", "father"], "featured",
     "Premium leather-finish keepsake boxes\nGourmet dry fruits\nArtisan chocolates\nScented candle\nCalligraphy message card", "Our most indulgent keepsake hamper for unforgettable moments."),
    ("Festive Delights Hamper", "banner/popup-banner.jpg", 1799, 1499, 35, ["dry-fruit-hamper", "sweet-treats"], ["diwali", "festivals", "raksha-bandhan"], ["festive-events", "corporate-events"], ["parents", "colleagues", "father", "mother"], "trending featured",
     "Roasted almonds & cashews\nAssorted mithai\nDecorative diya\nFestive greeting card", "Dry fruits, mithai and festive cheer in a decorative box."),
    ("Pastel Pink Self Care Hamper", "gallery/04.jpg", 1399, 1199, 20, ["self-care-hamper", "beauty-hamper"], ["mothers-day", "birthday"], ["personal-celebrations"], ["mother", "sister", "friends", "wife"], "new",
     "Bath salts\nShea butter body butter\nLavender soy candle\nSatin sleep mask\nHerbal tea", "A calming self-care ritual wrapped in soft pastel pink."),
    ("Kraft Snack Bite Box", "banner/shop-banner.jpg", 449, 379, 50, ["snack-bite"], ["birthday", "graduation"], ["birthday-celebrations", "corporate-events"], ["friends", "brother", "colleagues"], "new",
     "Masala peanuts\nNachos & dip\nCookies\nFlavoured makhana\nNote card", "A crunchy, munchy snack box that's perfect for sharing."),
    ("Corporate Thank You Hamper", "gallery/02.jpg", 1999, 1699, 60, ["gourmet-hamper", "tea-and-coffee-hamper"], [], ["corporate-events"], ["colleagues"], "",
     "Premium coffee\nDark chocolate bar\nBranded notebook\nRoasted almonds\nThank-you card", "An elegant thank-you for clients and colleagues. Bulk orders welcome."),
    ("Little Joy Baby Shower Hamper", "hero/slider-2.jpg", 1299, 1099, 14, ["celebration-hamper", "personalized-hamper"], ["baby-shower"], ["baby-shower-events"], ["parents"], "new",
     "Soft muslin swaddle\nBaby-safe massage oil\nPlush toy\nKeepsake card for parents", "A gentle hamper to welcome the newest little one."),
    ("Personalized Love Note Hamper", "gallery/05.jpg", 999, 899, 22, ["personalized-hamper"], ["valentines-day", "anniversary"], ["personal-celebrations"], ["partner", "husband", "wife", "boyfriend", "girlfriend"], "featured",
     "Personalised message scroll\nHeart chocolates\nPolaroid photo frame\nScented candle", "Add your own words to a hamper made for the one you love."),
    ("Stacked Surprise Gift Tower", "gallery/01.jpg", 2999, 2499, 10, ["luxury-hamper", "celebration-hamper"], ["wedding", "christmas", "anniversary"], ["wedding-events", "festive-events"], ["parents", "friends"], "featured",
     "Three-tier gift boxes\nGourmet cookies\nChocolates\nDry fruits\nCelebration card", "A tower of surprises - three beautifully wrapped boxes of treats."),
    ("Mini Sweet Treat Box", "about/01.jpg", 399, 349, 45, ["sweet-treats", "snack-bite"], ["raksha-bandhan", "birthday"], ["birthday-celebrations"], ["brother", "sister", "friends"], "",
     "Assorted cookies\nChocolate bites\nCandy jar\nMini greeting card", "A little box of sweetness for any small celebration."),
    ("Graduation Cheers Hamper", "about/02.jpg", 899, 799, 25, ["celebration-hamper", "snack-bite"], ["graduation"], ["personal-celebrations"], ["friends", "kids"], "",
     "Congratulations card\nSnacks & chocolates\nMotivational journal\nPen set", "Cheer on new graduates with snacks, a journal and good wishes."),
    ("Raksha Bandhan Sibling Hamper", "hero/slider-7.jpg", 699, 599, 0, ["sweet-treats"], ["raksha-bandhan"], ["festive-events"], ["brother", "sister"], "",
     "Designer rakhi\nRoli-chawal pack\nAssorted mithai\nChocolates", "Rakhi, roli-chawal and sweets for the sibling celebration."),
    ("Christmas Wonder Hamper", "newsletter/01.jpg", 1499, 1299, 16, ["gourmet-hamper", "celebration-hamper"], ["christmas"], ["festive-events"], ["friends", "parents", "colleagues"], "new",
     "Plum cake\nGingerbread cookies\nHot chocolate mix\nChristmas ornament", "Plum cake, cookies and cocoa for a cosy Christmas."),
]


# Extra demo photos per hamper (shown in the listing hover carousel and the product gallery).
# Replace these with real photos of each hamper from several angles in Admin > Products.
DEMO_GALLERY = {
    "Classic Chocolate Maze Hamper": ["banner/popup-banner.jpg", "instagram/07.jpg", "gallery/04.jpg"],
    "Midnight Bloom Beauty Hamper": ["instagram/05.jpg", "hero/slider-4.jpg", "product/25.png"],
    "Teddy Hug Celebration Box": ["blog/03.jpg", "hero/slider-1.jpg", "product/25.png"],
    "Morning Brew Tea & Coffee Hamper": ["gallery/02.jpg", "product/19.png", "instagram/03.jpg"],
    "Rose Romance Hamper": ["blog/03.jpg", "instagram/05.jpg", "gallery/05.jpg"],
    "Birthday Cake & Treats Hamper": ["blog/01.jpg", "instagram/06.jpg", "banner/mini-banner-2.jpg"],
    "Royal Navy Luxury Hamper": ["instagram/02.jpg", "instagram/03.jpg", "product/07.png"],
    "Festive Delights Hamper": ["banner/mega-menu-banner.jpg", "instagram/07.jpg", "blog/bs-3.jpg"],
    "Pastel Pink Self Care Hamper": ["hero/slider-4.jpg", "hero/slider-6.jpg", "banner/mini-banner-3.jpg"],
    "Kraft Snack Bite Box": ["product/10.png", "blog/bs-2.jpg"],
    "Corporate Thank You Hamper": ["gallery/03.jpg", "instagram/03.jpg", "product/19.png"],
    "Little Joy Baby Shower Hamper": ["hero/slider-3.jpg", "hero/slider-5.jpg", "banner/mini-banner-3.jpg"],
    "Personalized Love Note Hamper": ["blog/02.jpg", "hero/slider-7.jpg", "blog/03.jpg"],
    "Stacked Surprise Gift Tower": ["hero/slider-5.jpg", "blog/bs-1.jpg", "instagram/07.jpg"],
    "Mini Sweet Treat Box": ["gallery/04.jpg", "banner/mini-banner-1.jpg"],
    "Graduation Cheers Hamper": ["about/03.jpg", "instagram/06.jpg"],
    "Raksha Bandhan Sibling Hamper": ["hero/slider-6.jpg", "banner/mini-banner-3.jpg"],
    "Christmas Wonder Hamper": ["blog/bs-3.jpg", "instagram/02.jpg"],
}


def attach_image(instance, relative_path, field="image"):
    if not relative_path:
        return
    source = IMG / relative_path
    if not source.exists():
        return
    with source.open("rb") as fh:
        getattr(instance, field).save(Path(relative_path).name, File(fh), save=False)


class Command(BaseCommand):
    help = "Seeds navigation and taxonomy for Make My Hamper (use --demo to add demo hampers)."

    def add_arguments(self, parser):
        parser.add_argument("--demo", action="store_true", help="Also create demo hampers with photos.")

    @transaction.atomic
    def handle(self, *args, **options):
        for i, (name, slug, menu, home, image, desc) in enumerate(OCCASIONS):
            self._taxonomy(Occasion, slug, name=name, show_in_menu=menu, show_on_home=home, description=desc,
                           display_order=i, image_path=image)
        for i, (name, slug, desc) in enumerate(EVENTS):
            self._taxonomy(Event, slug, name=name, description=desc, display_order=i, image_path="")
        for i, (name, slug, home, image, desc) in enumerate(HAMPER_TYPES):
            self._taxonomy(HamperType, slug, name=name, show_on_home=home, description=desc, display_order=i,
                           image_path=image)
        for i, (name, slug, menu, home, label, image) in enumerate(RECIPIENTS):
            self._taxonomy(Recipient, slug, name=name, show_in_menu=menu, show_on_home=home, home_label=label,
                           description=f"Thoughtful hampers for your {name.lower()}." if name != "Friends" else
                           "Hampers to celebrate the friends who feel like family.",
                           display_order=i, image_path=image)
        for i, (name, slug, rule, max_price, menu, home, image, desc) in enumerate(COLLECTIONS):
            self._taxonomy(Collection, slug, name=name, rule=rule, show_in_menu=menu, show_on_home=home,
                           max_price=Decimal(max_price) if max_price else None, description=desc,
                           display_order=i, image_path=image)

        for i, (title, url, source, links) in enumerate(NAVIGATION):
            menu, created = NavMenu.objects.get_or_create(title=title, defaults={"url": url, "source": source,
                                                                                 "display_order": i})
            if created:
                for j, (link_title, link_url) in enumerate(links):
                    NavMenuLink.objects.create(menu=menu, title=link_title, url=link_url, display_order=j)
        self.stdout.write(self.style.SUCCESS("Navigation and gift categories are ready."))

        if options["demo"]:
            self._demo_products()

    def _taxonomy(self, model, slug, image_path, **fields):
        obj = model.objects.filter(slug=slug).first()
        if obj:
            return obj
        obj = model(slug=slug, **fields)
        attach_image(obj, image_path)
        obj.save()
        return obj

    def _demo_products(self):
        created = 0
        for (name, image, original, selling, stock, types, occasions, events, recipients, flags, contents,
             short) in DEMO_PRODUCTS:
            existing = Product.objects.filter(name=name).first()
            if existing:
                self._demo_gallery(existing)
                continue
            product = Product.objects.create(
                name=name, short_description=short,
                description=(f"{short} Every {name} is hand-packed by our gifting team in a premium gift box, "
                             "finished with a ribbon and a message card, so it is ready to delight the moment it arrives."),
                hamper_contents=contents,
                highlights="Hand-packed and gift-wrapped\nMessage card included\nCarefully curated, quality-checked products\nSafe, secure packaging for delivery",
                specifications=STANDARD_SPECS + f"\nItems inside: {len(contents.splitlines())}",
                customization_options=STANDARD_CUSTOM,
                is_personalizable=True,
                original_price=Decimal(original), selling_price=Decimal(selling), stock_quantity=stock,
                is_trending="trending" in flags, is_featured="featured" in flags, is_new_arrival="new" in flags,
            )
            product.hamper_types.set(HamperType.objects.filter(slug__in=types))
            product.occasions.set(Occasion.objects.filter(slug__in=occasions))
            product.events.set(Event.objects.filter(slug__in=events))
            product.recipients.set(Recipient.objects.filter(slug__in=recipients))
            img = ProductImage(product=product, alt_text=name, is_primary=True)
            attach_image(img, image)
            if img.image:
                img.save()
            self._demo_gallery(product)
            created += 1
        specials = Collection.objects.filter(slug="our-specials").first()
        if specials:
            specials.products.add(*Product.objects.filter(name__in=["Personalized Love Note Hamper",
                                                                    "Festive Delights Hamper"]))
        self.stdout.write(self.style.SUCCESS(f"Created {created} demo hampers."))

    def _demo_gallery(self, product):
        """Adds the extra demo photos once; hampers that already have several photos are left alone."""
        if product.images.count() > 1:
            return
        for order, path in enumerate(DEMO_GALLERY.get(product.name, []), start=1):
            img = ProductImage(product=product, alt_text=f"{product.name} - view {order + 1}",
                               is_primary=False, display_order=order)
            attach_image(img, path)
            if img.image:
                img.save()
