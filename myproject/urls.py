"""
URL configuration for Make My Hamper.

All routes live here (no app-level urls.py) and templates link to these
direct paths.
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path

from myapp.views import *

urlpatterns = [
    path(f'{settings.ADMIN_URL}/', admin.site.urls),

    # home & information pages
    path("", index),
    path("about", about),
    path("contact", contact),
    path("coupon/apply", coupon_apply),
    path("cron/release-unpaid", cron_release_unpaid),
    path("newsletter/subscribe", newsletter_subscribe),
    path("newsletter/confirm/<str:token>", newsletter_confirm),
    path("privacy-policy", privacy_policy),
    path("terms", terms),
    path("return-policy", return_policy),

    # catalogue
    path("shop", shop),
    path("category", category),
    path("occasion", occasion_list),
    path("occasion/<slug:slug>", occasion_shop),
    path("event", event_list),
    path("event/<slug:slug>", event_shop),
    path("hamper-types", hamper_type_list),
    path("hamper-type/<slug:slug>", hamper_type_shop),
    path("for", recipient_list),
    path("for/<slug:slug>", recipient_shop),
    path("collections", collection_list),
    path("collection/<slug:slug>", collection_shop),
    path("hamper/<slug:slug>", product_detail),
    path("shopsingle/<int:id>", shopsingle),
    path("review/<int:id>", submit_review),

    # wishlist
    path("wishlist", wishlist),
    path("wishlist/add/<int:id>", wishlist_add),
    path("wishlist/toggle/<int:id>", wishlist_toggle),
    path("wishlist/remove/<int:id>", wishlist_remove),
    path("wishlist/move-to-cart/<int:id>", wishlist_move_to_cart),

    # cart
    path("cart", cart),
    path("cart/add/<int:id>", cart_add),
    path("cart/update/<int:item_id>", cart_update),
    path("cart/remove/<int:item_id>", cart_remove),
    path("cart/clear", cart_clear),

    # checkout, payment & orders
    path("checkout", checkout),
    path("payment/webhook", razorpay_webhook),
    path("payment/<str:order_number>", payment_page),
    path("payment/<str:order_number>/verify", payment_verify),
    path("payment/<str:order_number>/cod", payment_switch_to_cod),
    path("order-success/<str:order_number>", order_success),
    path("track-order", track_order),

    # Build Your Hamper
    path("build-hamper", build_hamper),
    path("build-hamper/api/items", build_hamper_items),
    path("build-hamper/add", build_hamper_add),
    path("build-hamper/remove/<int:pk>", build_hamper_remove),

    # Siya - AI gift assistant
    path("chat/api", chat_api),
    path("chat/reset", chat_reset),

    path("orders", order_list),
    path("orders/<str:order_number>", order_detail),
    path("orders/<str:order_number>/cancel", order_cancel),
    path("orders/<str:order_number>/report-problem", refund_request),

    # addresses
    path("addresses", address_list),
    path("addaddress", addaddress),
    path("address/edit/<int:id>", addaddress),
    path("address/delete/<int:id>", address_delete),
    path("address/default/<int:id>", address_make_default),

    # account
    path("user-profile", userprofile),
    path("update_profile", update_profile),
    path("update_password", update_password),
    path("update-profile-image", update_profile_image),
    path("login", login),
    path("signup", signup),
    path("forgot-password", forgotpassword),
    path("reset-password/<str:uidb64>/<str:token>", reset_password),
    path("registerUser", registerUser),
    path("verifyuser", verifyuser),
    path("login/code", login_code),
    path("verify-email", verify_email),
    path("verify-email/resend", verify_email_resend),
    path("verify-email/change", verify_email_change),
    path("logout", logout),

] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

handler404 = "myapp.views.not_found"
