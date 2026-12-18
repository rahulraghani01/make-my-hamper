import hashlib
import hmac
import json
import re
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.contrib import admin
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, RequestFactory, TestCase, override_settings
from django.utils import timezone
from django.conf import settings

from .models import (Address, Cart, CartItem, Collection, ContactEnquiry, HamperType, NewsletterSubscriber, Occasion, Order,
                     Payment, Product, ProductReview, User, Wishlist)


TEST_MEDIA = tempfile.mkdtemp(prefix="mmh-test-media-")


@override_settings(MEDIA_ROOT=TEST_MEDIA)
class StoreTestCase(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEST_MEDIA, ignore_errors=True)

    @classmethod
    def setUpTestData(cls):
        call_command("seed_store", "--demo", verbosity=0)
        cls.user = User(full_name="Asha Rao", email="asha@example.com", phone="9876543210", city="Pune")
        cls.user.set_password("secret123")
        cls.user.save()

    def setUp(self):
        cache.clear()  # rate-limit counters must not leak between tests

    def signup_and_verify(self, data):
        """Sign-up now waits for the 6-digit email code: submit the form, then the code."""
        mail.outbox = []
        response = self.client.post("/registerUser", data)
        self.assertEqual(response["Location"], "/verify-email")
        code = re.search(r"\b(\d{6})\b", mail.outbox[-1].subject).group(1)
        return self.client.post("/verify-email", {"code": code})

    def login(self):
        response = self.client.post("/verifyuser", {"email": "asha@example.com", "password": "secret123"})
        self.assertEqual(response.status_code, 302)

    def product(self, **filters):
        return Product.active.filter(stock_quantity__gt=0, **filters).first()

    def add_address(self):
        return Address.objects.create(user=self.user, full_name="Meera Rao", phone="9123456780", line1="12 MG Road",
                                      city="Pune", state="Maharashtra", pincode="411001")

    def place_order(self, payment_method="cod", product=None, quantity=1):
        self.login()
        address = self.add_address()
        product = product or self.product()
        self.client.post(f"/cart/add/{product.id}", {"quantity": quantity})
        self.client.post("/checkout", {"address_id": address.id, "payment_method": payment_method})
        return Order.objects.latest("created_at")


class PageTests(StoreTestCase):
    def test_public_pages_render(self):
        pages = ["/", "/shop", "/shop?tab=new", "/shop?tab=featured", "/shop?q=chocolate", "/category", "/about",
                 "/contact", "/occasion", "/event", "/hamper-types", "/for", "/collections",
                 "/occasion/birthday", "/event/corporate-events", "/hamper-type/luxury-hamper", "/for/mother",
                 "/collection/trending", "/collection/under-999", "/login", "/signup", "/forgot-password",
                 "/privacy-policy", "/terms", "/return-policy"]
        for url in pages:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Make My")
                self.assertNotContains(response, "mbroider")
                self.assertNotContains(response, "gifoy", status_code=200)

    def test_navigation_is_database_driven_and_ordered(self):
        response = self.client.get("/")
        titles = [m["title"] for m in response.context["nav_menus"]]
        self.assertEqual(titles, ["HOME", "SHOP", "OCCASION", "EVENT", "TYPES OF HAMPER", "FOR", "COLLECTIONS",
                                  "ABOUT US", "CONTACT US"])
        occasion_menu = response.context["nav_menus"][2]
        self.assertEqual(len(occasion_menu["children"]), 12)
        self.assertContains(response, 'href="/occasion/raksha-bandhan"')

    def test_homepage_sections(self):
        response = self.client.get("/")
        for heading in ["Make Every Moment a Little More", "Find the Perfect Gift for Every", "Explore Our",
                        "Trending", "Who Are You", "Collections Made for", "Gifting That Fits Your",
                        "Add a Personal Touch to Every Gift", "Why Choose", "Love Shared by Our",
                        "A Little More Love in Your Inbox"]:
            self.assertContains(response, heading)
        self.assertEqual(len(response.context["home_occasions"]), 6)
        self.assertEqual(len(response.context["budget_collections"]), 6)

    def test_hero_carousel_marquee_and_video_band(self):
        response = self.client.get("/")
        html = response.content.decode()
        # carousel: 4 slides, only the first one is the page's h1 and starts active
        self.assertEqual(len(re.findall(r'class="mmh-hero-slide(?: is-active)?"', html)), 4)
        self.assertEqual(html.count("<h1"), 1)
        self.assertEqual(html.count("mmh-hero-slide is-active"), 1)
        self.assertEqual(html.count("data-hero-go="), 4)
        # marquee: every active hamper type / occasion linked; the duplicate copy is hidden and unfocusable
        for model in (HamperType, Occasion):
            for item in model.objects.filter(is_active=True):
                self.assertIn(f'href="{item.url}"', html)
        self.assertEqual(html.count('class="mmh-marquee-group"'), 4)  # 2 rows x (group + copy)
        self.assertEqual(html.count('class="mmh-marquee-group" aria-hidden="true"'), 2)
        self.assertGreaterEqual(len(response.context["marquee_occasions"]), 10)
        # video band: no video file shipped, so the still poster is used and no <video> is requested
        self.assertContains(response, "Every Hamper Is Wrapped With")
        self.assertNotContains(response, "<video")
        self.assertContains(response, "/static/assets/img/hampers/video-poster.jpg")

    @override_settings(HOME_VIDEO_URL="https://cdn.example.com/hamper-packing.mp4")
    def test_video_band_uses_configured_video(self):
        response = self.client.get("/")
        self.assertContains(response, '<source src="https://cdn.example.com/hamper-packing.mp4" type="video/mp4">')
        self.assertContains(response, "data-video-toggle")

    def test_product_detail_and_legacy_redirect(self):
        product = self.product()
        response = self.client.get(product.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, product.name)
        self.assertContains(response, "What's Inside")
        self.assertEqual(self.client.get(f"/shopsingle/{product.id}").status_code, 301)

    def test_cards_and_detail_page_show_every_photo(self):
        product = Product.active.filter(stock_quantity__gt=0).first()
        photos = [img.image.url for img in product.gallery]
        self.assertGreater(len(photos), 1)  # demo hampers come with several photos
        self.assertTrue(product.gallery[0].is_primary)
        # listing: first photo shown, the rest load on hover / swipe
        html = self.client.get("/shop?q=" + product.name).content.decode()
        self.assertIn("data-card-slides", html)
        self.assertIn(f'src="{photos[0]}"', html)
        for url in photos[1:5]:
            self.assertIn(f'data-src="{url}"', html)
        # detail: a thumbnail and a slide for every photo, plus the full-screen viewer
        response = self.client.get(product.url)
        self.assertEqual(response.context["images"], product.gallery)
        page = response.content.decode()
        self.assertEqual(page.count('role="tab" class='), len(photos))
        self.assertEqual(page.count('class="mmh-main-slide"'), len(photos))
        self.assertEqual(page.count('class="mmh-viewer-slide"'), len(photos))
        self.assertIn("data-viewer", page)

    def test_single_photo_product_has_no_carousel(self):
        product = self.product()
        product.images.exclude(is_primary=True).delete()
        html = self.client.get("/shop?q=" + product.name).content.decode()
        self.assertNotIn("data-card-slides", html)
        page = self.client.get(product.url).content.decode()
        self.assertIn("mmh-gallery single", page)
        self.assertNotIn("mmh-gallery-arrow", page)

    def test_recently_viewed(self):
        first, second = Product.active.all()[:2]
        self.client.get(first.url)
        response = self.client.get(second.url)
        self.assertIn(first, response.context["recently_viewed"])

    def test_missing_pages_return_404(self):
        self.assertEqual(self.client.get("/hamper/does-not-exist").status_code, 404)
        self.assertEqual(self.client.get("/occasion/nope").status_code, 404)

    def test_account_pages_require_login(self):
        # /wishlist and /checkout are open to guests (guest wishlist and guest checkout)
        for url in ["/orders", "/addresses", "/user-profile", "/addaddress"]:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertTrue(response["Location"].startswith("/login?next="))

    def test_account_pages_render_when_logged_in(self):
        self.login()
        for url in ["/wishlist", "/cart", "/orders", "/addresses", "/user-profile", "/addaddress"]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)


class FilterTests(StoreTestCase):
    def ids(self, url):
        return {p.id for p in self.client.get(url).context["page_obj"].paginator.object_list}

    def test_price_collection_uses_selling_price(self):
        ids = self.ids("/collection/under-499")
        self.assertTrue(ids)
        self.assertTrue(all(p.selling_price <= 499 for p in Product.objects.filter(id__in=ids)))
        expected = set(Product.active.filter(selling_price__lte=499).values_list("id", flat=True))
        self.assertEqual(ids, expected)

    def test_taxonomy_and_combined_filters(self):
        ids = self.ids("/shop?occasion=birthday&for=friends")
        expected = set(Product.active.filter(occasions__slug="birthday").filter(recipients__slug="friends")
                       .values_list("id", flat=True))
        self.assertEqual(ids, expected)

    def test_price_range_availability_and_search(self):
        ids = self.ids("/shop?min_price=800&max_price=1500&availability=in_stock")
        for p in Product.objects.filter(id__in=ids):
            self.assertTrue(800 <= p.selling_price <= 1500 and p.stock_quantity > 0)
        self.assertEqual(self.ids("/shop?q=Teddy"), set(Product.objects.filter(name__icontains="teddy").values_list("id", flat=True)))

    def test_sorting(self):
        products = list(self.client.get("/shop?sort=price_asc").context["page_obj"].paginator.object_list)
        prices = [p.selling_price for p in products]
        self.assertEqual(prices, sorted(prices))
        products = list(self.client.get("/shop?sort=price_desc").context["page_obj"].paginator.object_list)
        prices = [p.selling_price for p in products]
        self.assertEqual(prices, sorted(prices, reverse=True))
        self.assertEqual(self.client.get("/shop?sort=popular").status_code, 200)

    def test_best_deal_collection(self):
        collection = Collection.objects.get(slug="best-deal")
        for p in collection.filter_products(Product.active.all()):
            self.assertGreaterEqual(p.discount_percent, collection.min_discount)

    def test_search_covers_contents_and_gift_categories(self):
        def ids(url):
            return set(self.client.get(url).context["page_obj"].paginator.object_list.values_list("id", flat=True))
        with_chocolate = set(Product.active.filter(hamper_contents__icontains="chocolate").values_list("id", flat=True))
        self.assertTrue(with_chocolate)
        self.assertTrue(with_chocolate <= ids("/shop?q=chocolate"))
        for_mother = set(Product.active.filter(recipients__slug="mother").values_list("id", flat=True))
        self.assertTrue(for_mother <= ids("/shop?q=mother"))

    def test_category_page_cannot_be_widened_from_url(self):
        response = self.client.get("/occasion/birthday?occasion=diwali")
        ids = set(response.context["page_obj"].paginator.object_list.values_list("id", flat=True))
        self.assertEqual(ids, set(Product.active.filter(occasions__slug="birthday").values_list("id", flat=True)))

    def test_reversed_price_range_is_swapped(self):
        response = self.client.get("/shop?min_price=1000&max_price=500")
        self.assertEqual((response.context["applied"]["min_price"], response.context["applied"]["max_price"]),
                         ("500", "1000"))
        prices = [p.selling_price for p in response.context["page_obj"].paginator.object_list]
        self.assertTrue(prices and all(500 <= p <= 1000 for p in prices))

    def test_invalid_filter_values_are_ignored(self):
        self.assertEqual(self.client.get("/shop?min_price=abc&page=999&sort=drop").status_code, 200)


class WishlistCartTests(StoreTestCase):
    def test_wishlist_add_no_duplicates_remove_and_move(self):
        self.login()
        product = self.product()
        self.client.post(f"/wishlist/add/{product.id}")
        self.client.post(f"/wishlist/add/{product.id}")
        self.assertEqual(Wishlist.objects.filter(user=self.user, product=product).count(), 1)
        entry = Wishlist.objects.get(user=self.user, product=product)
        self.client.post(f"/wishlist/move-to-cart/{entry.id}")
        self.assertFalse(Wishlist.objects.filter(id=entry.id).exists())
        self.assertTrue(CartItem.objects.filter(cart__user=self.user, product=product).exists())
        self.client.post(f"/wishlist/toggle/{product.id}")
        self.client.post(f"/wishlist/toggle/{product.id}")
        self.assertFalse(Wishlist.objects.filter(user=self.user, product=product).exists())

    def test_wishlist_requires_post(self):
        self.login()
        self.assertEqual(self.client.get(f"/wishlist/add/{self.product().id}").status_code, 405)

    def test_cart_totals_are_server_side(self):
        self.login()
        a, b = Product.active.filter(stock_quantity__gte=5)[:2]
        self.client.post(f"/cart/add/{a.id}", {"quantity": 2, "price": "1"})
        self.client.post(f"/cart/add/{b.id}", {"quantity": 1})
        summary = self.client.get("/cart").context["cart"]
        self.assertEqual(summary["total"], a.selling_price * 2 + b.selling_price)
        self.assertEqual(summary["subtotal"], a.original_price * 2 + b.original_price)
        self.assertEqual(summary["discount"], summary["subtotal"] - summary["total"])

    def test_quantity_controls_and_stock_limit(self):
        self.login()
        product = Product.active.filter(stock_quantity__gt=0).order_by("stock_quantity").first()
        product.stock_quantity = 2
        product.save()
        self.client.post(f"/cart/add/{product.id}", {"quantity": 5})
        item = CartItem.objects.get(cart__user=self.user, product=product)
        self.assertEqual(item.quantity, 2)
        self.client.post(f"/cart/update/{item.id}", {"action": "increase"})
        item.refresh_from_db()
        self.assertEqual(item.quantity, 2)
        self.client.post(f"/cart/update/{item.id}", {"action": "decrease"})
        item.refresh_from_db()
        self.assertEqual(item.quantity, 1)
        self.client.post(f"/cart/update/{item.id}", {"action": "decrease"})
        self.assertFalse(CartItem.objects.filter(id=item.id).exists())

    def test_out_of_stock_cannot_be_added(self):
        self.login()
        product = Product.active.filter(stock_quantity=0).first()
        self.client.post(f"/cart/add/{product.id}")
        self.assertFalse(CartItem.objects.filter(product=product).exists())

    def test_remove_and_clear(self):
        self.login()
        a, b = Product.active.filter(stock_quantity__gt=0)[:2]
        self.client.post(f"/cart/add/{a.id}")
        self.client.post(f"/cart/add/{b.id}")
        item = CartItem.objects.get(product=a)
        self.client.post(f"/cart/remove/{item.id}")
        self.assertEqual(CartItem.objects.filter(cart__user=self.user).count(), 1)
        self.client.post("/cart/clear")
        self.assertEqual(CartItem.objects.filter(cart__user=self.user).count(), 0)

    def test_cannot_touch_other_users_cart(self):
        other = User(full_name="Other", email="o@example.com", phone="9000000001")
        other.set_password("secret123")
        other.save()
        from .utils import get_cart
        item = CartItem.objects.create(cart=get_cart(other), product=self.product(), quantity=1)
        self.login()
        self.client.post(f"/cart/remove/{item.id}")
        self.assertTrue(CartItem.objects.filter(id=item.id).exists())


class CheckoutTests(StoreTestCase):
    def test_cod_order_snapshots_prices_and_decrements_stock(self):
        self.login()
        address = self.add_address()
        product = Product.active.filter(stock_quantity__gte=3, selling_price__lt=900).first()
        stock_before = product.stock_quantity
        self.client.post(f"/cart/add/{product.id}", {"quantity": 2, "gift_message": "Happy birthday!"})
        response = self.client.post("/checkout", {"address_id": address.id, "payment_method": "cod"})
        order = Order.objects.get(user=self.user)
        self.assertRedirects(response, f"/order-success/{order.order_number}", fetch_redirect_response=False)
        self.assertEqual(order.status, "confirmed")
        self.assertEqual(order.payment_status, "pending")
        item = order.items.get()
        self.assertEqual(item.unit_price, product.selling_price)
        self.assertEqual(item.gift_message, "Happy birthday!")
        expected_total = product.selling_price * 2
        shipping = Decimal("0") if expected_total >= 999 else Decimal("79")
        self.assertEqual(order.grand_total, expected_total + shipping)
        product.refresh_from_db()
        self.assertEqual(product.stock_quantity, stock_before - 2)
        self.assertFalse(CartItem.objects.filter(cart__user=self.user).exists())
        self.assertEqual(Payment.objects.filter(order=order, method="cod").count(), 1)
        for url in ["/orders", f"/orders/{order.order_number}", f"/order-success/{order.order_number}"]:
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_checkout_with_new_address_validation(self):
        self.login()
        self.client.post(f"/cart/add/{self.product().id}")
        response = self.client.post("/checkout", {"address_id": "new", "payment_method": "cod", "full_name": "M",
                                                  "phone": "123", "line1": "x", "city": "", "state": "",
                                                  "pincode": "12"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("phone", response.context["errors"])
        self.assertFalse(Order.objects.exists())
        response = self.client.post("/checkout", {"address_id": "new", "payment_method": "cod",
                                                  "full_name": "Meera", "phone": "9123456780",
                                                  "line1": "12 MG Road", "city": "Pune", "state": "MH",
                                                  "pincode": "411001"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(Address.objects.filter(user=self.user).count(), 1)

    @override_settings(RAZORPAY_KEY_ID="", RAZORPAY_KEY_SECRET="")
    def test_online_payment_unavailable_without_keys(self):
        self.login()
        address = self.add_address()
        self.client.post(f"/cart/add/{self.product().id}")
        response = self.client.post("/checkout", {"address_id": address.id, "payment_method": "online"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Order.objects.exists())

    def test_stock_rechecked_at_order_time(self):
        self.login()
        address = self.add_address()
        product = self.product()
        self.client.post(f"/cart/add/{product.id}", {"quantity": 2})
        Product.objects.filter(id=product.id).update(stock_quantity=1)
        response = self.client.post("/checkout", {"address_id": address.id, "payment_method": "cod"})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Order.objects.exists())

    def test_cancel_restores_stock(self):
        self.login()
        address = self.add_address()
        product = self.product()
        before = product.stock_quantity
        self.client.post(f"/cart/add/{product.id}")
        self.client.post("/checkout", {"address_id": address.id, "payment_method": "cod"})
        order = Order.objects.get()
        self.client.post(f"/orders/{order.order_number}/cancel")
        order.refresh_from_db()
        product.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        self.assertEqual(product.stock_quantity, before)

    def test_other_users_cannot_view_order(self):
        self.login()
        address = self.add_address()
        self.client.post(f"/cart/add/{self.product().id}")
        self.client.post("/checkout", {"address_id": address.id, "payment_method": "cod"})
        order = Order.objects.get()
        self.client.get("/logout")
        other = User(full_name="Other", email="o@example.com", phone="9000000001")
        other.set_password("secret123")
        other.save()
        self.client.post("/verifyuser", {"email": "o@example.com", "password": "secret123"})
        self.assertEqual(self.client.get(f"/orders/{order.order_number}").status_code, 404)

    @override_settings(RAZORPAY_KEY_ID="rzp_test_x", RAZORPAY_KEY_SECRET="test_secret")
    def test_online_payment_signature_verification(self):
        self.login()
        address = self.add_address()
        self.client.post(f"/cart/add/{self.product().id}")
        self.client.post("/checkout", {"address_id": address.id, "payment_method": "online"})
        order = Order.objects.get()
        self.assertEqual(order.status, "pending")
        payment = order.payments.get()
        payment.gateway_order_id = "order_ABC"
        payment.save()
        url = f"/payment/{order.order_number}/verify"
        # forged signature is rejected
        self.client.post(url, {"razorpay_order_id": "order_ABC", "razorpay_payment_id": "pay_1",
                               "razorpay_signature": "forged"})
        order.refresh_from_db()
        self.assertEqual(order.payment_status, "failed")
        # valid signature confirms the order
        payment = order.payments.filter(status="created").first() or order.payments.first()
        payment.gateway_order_id = "order_DEF"
        payment.status = "created"
        payment.save()
        signature = hmac.new(b"test_secret", b"order_DEF|pay_2", hashlib.sha256).hexdigest()
        self.client.post(url, {"razorpay_order_id": "order_DEF", "razorpay_payment_id": "pay_2",
                               "razorpay_signature": signature})
        order.refresh_from_db()
        self.assertEqual((order.payment_status, order.status), ("paid", "confirmed"))
        self.assertFalse(order.can_cancel)

    def test_review_only_after_purchase(self):
        self.login()
        product = self.product()
        self.client.post(f"/review/{product.id}", {"rating": 5, "comment": "Absolutely lovely hamper!"})
        self.assertFalse(ProductReview.objects.exists())
        address = self.add_address()
        self.client.post(f"/cart/add/{product.id}")
        self.client.post("/checkout", {"address_id": address.id, "payment_method": "cod"})
        # a COD order that hasn't been delivered (or paid) isn't a verified purchase yet
        self.client.post(f"/review/{product.id}", {"rating": 5, "comment": "Absolutely lovely hamper!"})
        self.assertFalse(ProductReview.objects.exists())
        Order.objects.filter(user=self.user).update(status="delivered")
        self.client.post(f"/review/{product.id}", {"rating": 5, "comment": "Absolutely lovely hamper!"})
        self.assertEqual(ProductReview.objects.count(), 1)
        self.client.post(f"/review/{product.id}", {"rating": 1, "comment": "Second review should be refused"})
        self.assertEqual(ProductReview.objects.count(), 1)
        self.assertContains(self.client.get("/"), "Absolutely lovely hamper!")


class AuthAndFormsTests(StoreTestCase):
    def test_register_hashes_password_and_logs_in(self):
        data = {"full_name": "Ravi Kumar", "email": "Ravi@Example.com", "phone": "+91 98111 11111",
                "password": "longpassword", "confirm_password": "longpassword"}
        self.client.post("/registerUser", data)
        self.assertFalse(User.objects.filter(email="ravi@example.com").exists())  # not until verified
        response = self.signup_and_verify(data)
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(email="ravi@example.com")
        self.assertEqual(user.phone, "9811111111")
        self.assertIsNotNone(user.email_verified_at)
        self.assertNotEqual(user.password, "longpassword")
        self.assertTrue(user.check_password("longpassword"))
        self.assertEqual(self.client.session["login_id"], user.id)

    def test_register_validation(self):
        response = self.client.post("/registerUser", {"full_name": "R", "email": "asha@example.com",
                                                      "phone": "12", "password": "short", "confirm_password": "x"})
        self.assertEqual(set(response.context["errors"]), {"full_name", "email", "phone", "password"})

    def test_legacy_plaintext_password_is_upgraded(self):
        legacy = User.objects.create(full_name="Old", email="old@example.com", phone="9222222222", password="plain")
        self.client.post("/verifyuser", {"email": "old@example.com", "password": "plain"})
        legacy.refresh_from_db()
        self.assertTrue(legacy.password.startswith("pbkdf2_"))
        self.assertEqual(self.client.session["login_id"], legacy.id)

    def test_bad_login_and_open_redirect_blocked(self):
        self.client.post("/verifyuser", {"email": "asha@example.com", "password": "wrong"})
        self.assertNotIn("login_id", self.client.session)
        response = self.client.post("/verifyuser", {"email": "asha@example.com", "password": "secret123",
                                                    "next": "https://evil.example.com"})
        self.assertEqual(response["Location"], "/")

    def test_contact_and_newsletter(self):
        self.client.post("/contact", {"name": "Neha", "email": "neha@example.com", "subject": "Corporate order",
                                      "message": "We need 50 hampers for Diwali."})
        self.assertEqual(ContactEnquiry.objects.count(), 1)
        response = self.client.post("/contact", {"name": "", "email": "bad", "subject": "", "message": ""})
        self.assertEqual(len(response.context["errors"]), 4)
        self.client.post("/newsletter/subscribe", {"email": "neha@example.com"})
        self.client.post("/newsletter/subscribe", {"email": "neha@example.com"})
        self.assertEqual(NewsletterSubscriber.objects.count(), 1)

    def test_profile_and_password_update(self):
        self.login()
        self.client.post("/update_profile", {"full_name": "Asha R", "phone": "9876500000", "city": "Mumbai"})
        self.user.refresh_from_db()
        self.assertEqual((self.user.full_name, self.user.city), ("Asha R", "Mumbai"))
        self.client.post("/update_password", {"old_password": "secret123", "new_password": "newsecret1",
                                              "confirm_password": "newsecret1"})
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("newsecret1"))

    def test_address_management(self):
        self.login()
        self.client.post("/addaddress", {"full_name": "Meera", "phone": "9123456780", "line1": "12 MG Road",
                                         "city": "Pune", "state": "MH", "pincode": "411001"})
        self.client.post("/addaddress", {"full_name": "Kiran", "phone": "9123456781", "line1": "4 Park Street",
                                         "city": "Kolkata", "state": "WB", "pincode": "700016"})
        first, second = Address.objects.order_by("id")
        self.assertTrue(first.is_default)
        self.client.post(f"/address/default/{second.id}")
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertTrue(second.is_default and not first.is_default)
        self.client.post(f"/address/delete/{second.id}")
        first.refresh_from_db()
        self.assertTrue(first.is_default)


class GuestCartTests(StoreTestCase):
    def test_guest_can_build_a_cart(self):
        a, b = Product.active.filter(stock_quantity__gte=3)[:2]
        self.client.post(f"/cart/add/{a.id}", {"quantity": 2, "price": "1"})
        self.client.post(f"/cart/add/{b.id}")
        response = self.client.get("/cart")
        self.assertEqual(response.status_code, 200)
        summary = response.context["cart"]
        self.assertEqual(summary["count"], 3)
        self.assertEqual(summary["total"], a.selling_price * 2 + b.selling_price)
        self.assertEqual(response.context["cart_count"], 3)
        self.assertContains(response, "No account needed - check out as a guest")
        # quantity controls, remove and clear use the product id for guests
        self.client.post(f"/cart/update/{a.id}", {"action": "decrease"})
        self.assertEqual(self.client.session["guest_cart"][str(a.id)]["q"], 1)
        self.client.post(f"/cart/remove/{b.id}")
        self.assertNotIn(str(b.id), self.client.session["guest_cart"])
        self.client.post("/cart/clear")
        self.assertNotIn("guest_cart", self.client.session)
        self.assertFalse(CartItem.objects.exists())

    def test_guest_cart_respects_stock(self):
        product = self.product()
        Product.objects.filter(id=product.id).update(stock_quantity=2)
        self.client.post(f"/cart/add/{product.id}", {"quantity": 5})
        self.assertEqual(self.client.session["guest_cart"][str(product.id)]["q"], 2)

    def test_tampered_session_cart_is_ignored(self):
        session = self.client.session
        session["guest_cart"] = {"abc": {"q": 1}, "999999": {"q": 2}, str(self.product().id): {"q": 500}}
        session.save()
        response = self.client.get("/cart")
        self.assertEqual(response.context["cart"]["items"], [])

    def test_guest_can_sign_in_at_checkout_and_cart_merges(self):
        a, b = Product.active.filter(stock_quantity__gte=5)[:2]
        cart = Cart.objects.create(user=self.user)
        CartItem.objects.create(cart=cart, product=a, quantity=1)
        self.client.post(f"/cart/add/{a.id}", {"quantity": 2})
        self.client.post(f"/cart/add/{b.id}")
        response = self.client.get("/checkout")
        self.assertEqual(response.status_code, 200)  # guest checkout form
        self.assertTrue(response.context["guest"])
        response = self.client.post("/verifyuser", {"email": "asha@example.com", "password": "secret123",
                                                    "next": "/checkout"})
        self.assertEqual(response["Location"], "/checkout")
        quantities = dict(CartItem.objects.filter(cart__user=self.user).values_list("product_id", "quantity"))
        self.assertEqual(quantities, {a.id: 3, b.id: 1})
        self.assertNotIn("guest_cart", self.client.session)

    def test_signup_keeps_guest_cart(self):
        product = self.product()
        self.client.post(f"/cart/add/{product.id}")
        self.signup_and_verify({"full_name": "New Buyer", "email": "new@example.com", "phone": "9811111112",
                                "password": "longpassword", "confirm_password": "longpassword"})
        self.assertTrue(CartItem.objects.filter(cart__user__email="new@example.com", product=product).exists())


class PasswordResetTests(StoreTestCase):
    def setUp(self):
        cache.clear()

    def request_link(self, email="asha@example.com"):
        response = self.client.post("/forgot-password", {"email": email})
        self.assertEqual(response["Location"], "/forgot-password?sent=1")
        return response

    def reset_link(self):
        return re.search(r"http://testserver(/reset-password/\S+)", mail.outbox[-1].body).group(1)

    def test_full_reset_flow(self):
        self.request_link()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["asha@example.com"])
        link = self.reset_link()
        response = self.client.get(link)
        self.assertTrue(response["Location"].endswith("/set-password"))  # token removed from the URL
        form_url = response["Location"]
        self.assertContains(self.client.get(form_url), "Set a new password")
        response = self.client.post(form_url, {"password": "short", "confirm_password": "short"})
        self.assertIn("password", response.context["errors"])
        response = self.client.post(form_url, {"password": "brandnew123", "confirm_password": "brandnew123"})
        self.assertEqual(response["Location"], "/login")
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("brandnew123"))
        # the link is single use
        self.assertContains(self.client.get(link), "This link has expired")

    def test_unknown_email_gets_same_reply_and_no_mail(self):
        self.request_link("nobody@example.com")
        self.assertEqual(len(mail.outbox), 0)
        self.assertContains(self.client.get("/forgot-password?sent=1"), "If an account exists")

    def test_requests_are_throttled(self):
        self.request_link()
        self.request_link()
        self.assertEqual(len(mail.outbox), 1)

    def test_invalid_links(self):
        for url in ["/reset-password/xx/bad-token", "/reset-password/MQ/set-password", "/reset-password/MQ/abc-def"]:
            with self.subTest(url=url):
                self.assertContains(self.client.get(url), "This link has expired")

    def test_password_change_signs_out_other_sessions(self):
        self.login()
        other_device = Client()
        other_device.post("/verifyuser", {"email": "asha@example.com", "password": "secret123"})
        self.assertEqual(other_device.get("/user-profile").status_code, 200)
        self.client.post("/update_password", {"old_password": "secret123", "new_password": "newsecret1",
                                              "confirm_password": "newsecret1"})
        self.assertEqual(self.client.get("/user-profile").status_code, 200)  # this device stays in
        self.assertEqual(other_device.get("/user-profile").status_code, 302)


class OrderEmailTests(StoreTestCase):
    @override_settings(ORDER_NOTIFICATION_EMAIL="orders@store.example")
    def test_cod_order_sends_confirmation_and_store_alert(self):
        order = self.place_order()
        recipients = [m.to for m in mail.outbox]
        self.assertIn(["asha@example.com"], recipients)
        self.assertIn(["orders@store.example"], recipients)
        self.assertIn(order.order_number, mail.outbox[0].subject)
        self.assertIn(f"http://testserver/orders/{order.order_number}", mail.outbox[0].body)

    def test_emails_have_branded_html_part_that_escapes_customer_text(self):
        self.login()
        address = self.add_address()
        product = Product.active.filter(stock_quantity__gt=0, is_personalizable=True).first()
        self.client.post(f"/cart/add/{product.id}", {"gift_message": "<script>alert(1)</script> Love you"})
        self.client.post("/checkout", {"address_id": address.id, "payment_method": "cod"})
        order = Order.objects.get()
        message = mail.outbox[0]
        self.assertEqual(len(message.alternatives), 1)
        html, mimetype = message.alternatives[0]
        self.assertEqual(mimetype, "text/html")
        for text in ["Make My", ">Hamper<", order.order_number, product.name, "Meera Rao",
                     f"http://testserver/orders/{order.order_number}", "&lt;script&gt;"]:
            self.assertIn(text, html)
        self.assertNotIn("<script>", html)
        self.assertIn("<script>alert(1)</script>", message.body)  # plain-text part is not HTML

    def test_password_reset_email_is_html_too(self):
        cache.clear()
        self.client.post("/forgot-password", {"email": "asha@example.com"})
        html = mail.outbox[0].alternatives[0][0]
        self.assertIn("Set a New Password", html)
        self.assertIn("http://testserver/reset-password/", html)

    def test_cancellation_email(self):
        order = self.place_order()
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(f"/orders/{order.order_number}/cancel")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Cancelled", mail.outbox[0].subject)

    def test_email_failure_does_not_break_checkout(self):
        with mock.patch("myapp.emails.EmailMultiAlternatives.send", side_effect=OSError("SMTP down")):
            order = self.place_order()
        self.assertEqual(order.status, "confirmed")

    def test_admin_status_change_notifies_and_cancel_restocks(self):
        product = self.product()
        before = product.stock_quantity
        order = self.place_order(product=product)
        mail.outbox.clear()
        model_admin = admin.site._registry[Order]
        request = RequestFactory().post("/admin/")
        with mock.patch.object(type(model_admin), "message_user"):
            order.status = "shipped"
            with self.captureOnCommitCallbacks(execute=True):
                model_admin.save_model(request, order, None, True)
            self.assertIn("Shipped", mail.outbox[-1].subject)
            order.status = "cancelled"
            with self.captureOnCommitCallbacks(execute=True):
                model_admin.save_model(request, order, None, True)
        product.refresh_from_db()
        self.assertEqual(product.stock_quantity, before)
        self.assertIn("Cancelled", mail.outbox[-1].subject)


@override_settings(RAZORPAY_KEY_ID="rzp_test_x", RAZORPAY_KEY_SECRET="test_secret",
                   RAZORPAY_WEBHOOK_SECRET="hook_secret", ORDER_NOTIFICATION_EMAIL="orders@store.example")
class WebhookTests(StoreTestCase):
    def online_order(self):
        order = self.place_order("online")
        payment = order.payments.get()
        payment.gateway_order_id = "order_W1"
        payment.save()
        mail.outbox.clear()
        return order

    def send(self, event, order=None, amount=None, secret=b"hook_secret", signature=None):
        entity = {"id": "pay_W1", "order_id": "order_W1", "error_description": "Card declined",
                  "amount": amount if amount is not None else int(order.grand_total * 100)}
        body = json.dumps({"event": event, "payload": {"payment": {"entity": entity}}}).encode()
        signature = signature or hmac.new(secret, body, hashlib.sha256).hexdigest()
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post("/payment/webhook", body, content_type="application/json",
                                    headers={"X-Razorpay-Signature": signature})

    def test_captured_payment_confirms_order_once(self):
        order = self.online_order()
        self.assertEqual(self.send("payment.captured", order).status_code, 200)
        self.assertEqual(self.send("order.paid", order).status_code, 200)  # retried / duplicate delivery
        order.refresh_from_db()
        self.assertEqual((order.payment_status, order.status), ("paid", "confirmed"))
        self.assertEqual(order.payments.get().gateway_payment_id, "pay_W1")
        self.assertEqual(sum(1 for m in mail.outbox if m.to == ["asha@example.com"]), 1)

    def test_bad_signature_and_unconfigured(self):
        order = self.online_order()
        self.assertEqual(self.send("payment.captured", order, secret=b"wrong").status_code, 400)
        with override_settings(RAZORPAY_WEBHOOK_SECRET=""):
            self.assertEqual(self.send("payment.captured", order).status_code, 503)
        order.refresh_from_db()
        self.assertEqual(order.payment_status, "pending")

    def test_amount_mismatch_is_not_accepted(self):
        order = self.online_order()
        self.send("payment.captured", order, amount=100)
        order.refresh_from_db()
        self.assertEqual(order.payment_status, "pending")

    def test_failed_payment(self):
        order = self.online_order()
        self.send("payment.failed", order)
        order.refresh_from_db()
        self.assertEqual(order.payment_status, "failed")
        self.assertEqual(order.payments.get().failure_reason, "Card declined")

    def test_payment_after_cancellation_alerts_store(self):
        order = self.online_order()
        self.client.post(f"/orders/{order.order_number}/cancel")
        self.send("payment.captured", order)
        order.refresh_from_db()
        self.assertEqual((order.payment_status, order.status), ("paid", "cancelled"))
        self.assertTrue(any("Refund needed" in m.subject for m in mail.outbox))


@override_settings(RAZORPAY_KEY_ID="rzp_test_x", RAZORPAY_KEY_SECRET="test_secret")
class UnpaidOrderReleaseTests(StoreTestCase):
    def test_stale_unpaid_orders_are_released(self):
        product = self.product()
        before = product.stock_quantity
        stale = self.place_order("online", product=product)
        Order.objects.filter(pk=stale.pk).update(created_at=timezone.now() - timedelta(minutes=45))
        fresh_cod = self.place_order("cod", product=product)
        with self.captureOnCommitCallbacks(execute=True):
            call_command("release_unpaid_orders", stdout=StringIO())
        stale.refresh_from_db()
        fresh_cod.refresh_from_db()
        product.refresh_from_db()
        self.assertEqual(stale.status, "cancelled")
        self.assertEqual(fresh_cod.status, "confirmed")
        self.assertEqual(product.stock_quantity, before - 1)


class CouponTests(StoreTestCase):
    """Coupons created in the admin and applied in the cart / at checkout."""

    GUEST = {"contact_name": "Guest Buyer", "contact_email": "guest@example.com", "contact_phone": "9812345678",
             "full_name": "Receiver", "phone": "9812345679", "line1": "45 Ring Road", "city": "Surat",
             "state": "Gujarat", "pincode": "395001", "payment_method": "cod"}

    def coupon(self, code="SAVE10", **kw):
        from .models import Coupon
        data = {"title": "10% off", "discount_type": "percent", "value": Decimal("10")}
        data.update(kw)
        return Coupon.objects.create(code=code, **data)

    def pricey(self):
        product = Product.active.filter(stock_quantity__gte=5).order_by("-selling_price").first()
        Product.objects.filter(pk=product.pk).update(stock_quantity=50)
        return product

    def apply(self, code, page="cart"):
        return self.client.post("/coupon/apply", {"code": code, "action": "apply", "page": page},
                                HTTP_X_REQUESTED_WITH="XMLHttpRequest")

    def cart_total(self):
        return self.client.get("/cart").context["cart"]

    def checkout_as_user(self, payment="cod"):
        address = self.add_address()
        return self.client.post("/checkout", {"address_id": address.id, "payment_method": payment})

    def test_percent_coupon_with_cap_applies_and_is_recorded(self):
        from .models import CouponRedemption
        self.coupon(max_discount=Decimal("50"))
        self.login()
        product = self.pricey()
        self.client.post(f"/cart/add/{product.id}", {"quantity": 2})
        r = self.apply(" save10 ")  # spaces and lower case are fine
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIn("SAVE10", r.json()["totals"])
        cart = self.cart_total()
        expected = min((cart["total"] * Decimal("0.10")).quantize(Decimal("1")), Decimal("50"))
        self.assertEqual(cart["coupon_discount"], expected)
        self.assertEqual(cart["grand_total"], cart["total"] + cart["shipping"] - expected)
        self.checkout_as_user()
        order = Order.objects.latest("created_at")
        self.assertEqual(order.coupon_code, "SAVE10")
        self.assertEqual(order.coupon_discount, expected)
        self.assertEqual(order.grand_total, order.subtotal - order.discount_total + order.shipping_charge - expected)
        self.assertEqual(order.payments.first().amount, order.grand_total)
        self.assertTrue(CouponRedemption.objects.filter(order=order, user=self.user).exists())
        self.assertNotIn("coupon_code", self.client.session)
        self.assertContains(self.client.get(f"/orders/{order.order_number}"), "SAVE10")

    def test_rejections(self):
        from datetime import timedelta as td
        now = timezone.now()
        self.coupon("OFF", is_active=False)
        self.coupon("OLD", valid_until=now - td(days=1), valid_from=now - td(days=5))
        self.coupon("SOON", valid_from=now + td(days=2))
        self.coupon("BIG", min_order_amount=Decimal("999999"))
        self.client.post(f"/cart/add/{self.pricey().id}")
        for code, text in (("NOPE", "isn't valid"), ("OFF", "isn't valid"), ("OLD", "expired"),
                           ("SOON", "isn't active yet"), ("BIG", "more to use this coupon")):
            with self.subTest(code=code):
                r = self.apply(code)
                self.assertEqual(r.status_code, 400)
                self.assertIn(text, r.json()["message"])
        self.assertNotIn("coupon_code", self.client.session)

    def test_fixed_coupon_never_makes_total_negative(self):
        self.coupon("HUGE", discount_type="fixed", value=Decimal("999999"))
        self.client.post(f"/cart/add/{self.pricey().id}")
        self.assertEqual(self.apply("HUGE").status_code, 200)
        cart = self.cart_total()
        self.assertEqual(cart["coupon_discount"], cart["total"])
        self.assertEqual(cart["grand_total"], cart["shipping"])

    def test_personal_coupon_only_for_chosen_customer(self):
        c = self.coupon("ASHA50", discount_type="fixed", value=Decimal("50"), is_public=False)
        other = User.objects.create(full_name="Other", email="other@example.com", phone="9800000001")
        c.customers.add(other)
        product = self.pricey()
        self.client.post(f"/cart/add/{product.id}")
        self.assertIn("sign in", self.apply("ASHA50").json()["message"])  # guest
        self.login()
        self.assertIn("isn't available for your account", self.apply("ASHA50").json()["message"])
        c.customers.add(self.user)
        self.assertEqual(self.apply("ASHA50").status_code, 200)
        # personal coupons are suggested in the customer's cart
        self.client.post("/coupon/apply", {"action": "remove"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertContains(self.client.get("/cart"), "Just for you")

    def test_per_customer_and_total_limits_and_cancel_gives_use_back(self):
        self.coupon("ONCE", discount_type="fixed", value=Decimal("100"), usage_limit=5)
        self.login()
        product = self.pricey()
        self.client.post(f"/cart/add/{product.id}")
        self.apply("ONCE")
        self.checkout_as_user()
        order = Order.objects.latest("created_at")
        self.assertEqual(order.coupon_code, "ONCE")
        self.client.post(f"/cart/add/{product.id}")
        self.assertIn("already used", self.apply("ONCE").json()["message"])
        self.client.post(f"/orders/{order.order_number}/cancel")
        self.assertEqual(self.apply("ONCE").status_code, 200)  # cancelling gave the use back

    def test_total_usage_limit(self):
        self.coupon("FIRST1", discount_type="fixed", value=Decimal("100"), usage_limit=1)
        product = self.pricey()
        guest = Client()
        guest.post(f"/cart/add/{product.id}")
        guest.post("/coupon/apply", {"code": "FIRST1", "action": "apply"})
        guest.post("/checkout", self.GUEST)
        self.assertEqual(Order.objects.latest("created_at").coupon_code, "FIRST1")
        self.login()
        self.client.post(f"/cart/add/{product.id}")
        self.assertIn("fully used", self.apply("FIRST1").json()["message"])

    def test_guest_email_checked_at_checkout(self):
        self.coupon("NEWBIE", discount_type="fixed", value=Decimal("100"), first_order_only=True)
        product = self.pricey()
        Order.objects.create(order_number="MMHOLD1", customer_name="X", customer_email="guest@example.com",
                             customer_phone="9812345678", shipping_name="X", shipping_phone="9812345678",
                             shipping_line1="a", shipping_city="b", shipping_state="c", shipping_pincode="395001",
                             subtotal=100, grand_total=100, payment_method="cod", status="delivered")
        guest = Client()
        guest.post(f"/cart/add/{product.id}")
        guest.post("/coupon/apply", {"code": "NEWBIE", "action": "apply"})  # email unknown yet -> accepted
        before = Order.objects.count()
        r = guest.post("/checkout", self.GUEST)
        self.assertEqual(Order.objects.count(), before)  # refused once the email shows a previous order
        self.assertContains(r, "only for your first order", status_code=200)
        r = guest.post("/checkout", {**self.GUEST, "contact_email": "fresh@example.com"})
        self.assertEqual(Order.objects.latest("created_at").coupon_code, "NEWBIE")

    def test_coupon_switched_off_after_applying_is_refused_at_order_time(self):
        c = self.coupon("FLASH", discount_type="fixed", value=Decimal("100"))
        self.login()
        self.client.post(f"/cart/add/{self.pricey().id}")
        self.apply("FLASH")
        c.is_active = False
        c.save()
        before = Order.objects.count()
        r = self.checkout_as_user()
        self.assertEqual(Order.objects.count(), before)
        self.assertContains(r, "FLASH", status_code=200)

    def test_free_delivery_coupon(self):
        self.coupon("SHIPFREE", discount_type="free_shipping", value=0)
        cheap = Product.active.filter(stock_quantity__gt=0, selling_price__lt=settings.FREE_SHIPPING_THRESHOLD).first()
        self.client.post(f"/cart/add/{cheap.id}")
        self.assertEqual(self.apply("SHIPFREE").status_code, 200)
        cart = self.cart_total()
        self.assertEqual(cart["coupon_discount"], cart["shipping"])
        self.assertEqual(cart["grand_total"], cart["total"])

    def test_guessing_codes_is_rate_limited(self):
        self.client.post(f"/cart/add/{self.pricey().id}")
        for i in range(15):
            self.apply(f"GUESS{i}")
        self.coupon("REAL10")
        self.assertIn("Too many attempts", self.apply("REAL10").json()["message"])

    def test_admin_coupon_pages(self):
        from django.contrib.auth.models import User as Staff
        Staff.objects.create_superuser("boss", "boss@example.com", "Boss-pass-123")
        self.client.post(f"/{settings.ADMIN_URL}/login/", {"username": "boss", "password": "Boss-pass-123"})
        self.coupon("ADMINTEST")
        self.assertContains(self.client.get(f"/{settings.ADMIN_URL}/myapp/coupon/"), "ADMINTEST")
        self.assertEqual(self.client.get(f"/{settings.ADMIN_URL}/myapp/coupon/add/").status_code, 200)


class DeploymentTests(StoreTestCase):
    def test_cloudinary_storage_names_and_urls(self):
        import os as _os
        from unittest import mock as _mock
        with _mock.patch.dict(_os.environ, {"CLOUDINARY_URL": "cloudinary://key:secret@demo-cloud"}):
            from .storage import CloudinaryStorage
            storage = CloudinaryStorage()
            url = storage.url("products/abc.webp")
            self.assertTrue(url.startswith("https://res.cloudinary.com/demo-cloud/image/upload/"), url)
            self.assertTrue(url.endswith("makemyhamper/products/abc.webp"), url)
            with _mock.patch("cloudinary.uploader.upload") as up:
                from django.core.files.base import ContentFile
                saved = storage._save("profile/me.png", ContentFile(b"x"))
            self.assertEqual(saved, "profile/me.png")
            self.assertEqual(up.call_args.kwargs["public_id"], "makemyhamper/profile/me")

    @override_settings(CRON_SECRET="s3cret")
    def test_cron_endpoint_needs_secret(self):
        self.assertEqual(self.client.get("/cron/release-unpaid").status_code, 401)
        self.assertEqual(self.client.get("/cron/release-unpaid", HTTP_AUTHORIZATION="Bearer wrong").status_code, 401)
        r = self.client.get("/cron/release-unpaid", HTTP_AUTHORIZATION="Bearer s3cret")
        self.assertEqual(r.status_code, 200)
        self.assertIn("released", r.json())

    @override_settings(CRON_SECRET="")
    def test_cron_endpoint_off_without_secret(self):
        self.assertEqual(self.client.get("/cron/release-unpaid", HTTP_AUTHORIZATION="Bearer ").status_code, 401)
