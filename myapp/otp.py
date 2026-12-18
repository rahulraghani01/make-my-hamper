"""Six-digit email one-time codes (OTP).

Used for:
  * "signup" - the account is only created once the customer proves they own the email address;
  * "login"  - password-free sign-in with a code sent to the customer's email.

The flow lives in the server-side session. Only a keyed hash of the code is stored, never the
code itself. Limits:
  * a code expires after OTP_VALID_SECONDS and is single-use;
  * OTP_MAX_ATTEMPTS wrong guesses burn the code (a new one must be requested);
  * a new code can be requested after OTP_RESEND_AFTER seconds, at most OTP_MAX_SENDS times an hour
    per email address and OTP_MAX_SENDS_PER_IP times an hour per IP address.
"""
import hashlib
import hmac
import secrets
import time

from django.conf import settings
from django.core.cache import cache

CODE_LENGTH = 6
OTP_VALID_SECONDS = 10 * 60
OTP_RESEND_AFTER = 45
OTP_MAX_ATTEMPTS = 5
OTP_MAX_SENDS = 5
OTP_MAX_SENDS_PER_IP = 20
SEND_WINDOW = 60 * 60
SESSION_KEY = "_email_otp"
PURPOSES = ("signup", "login")


def generate_code():
    return f"{secrets.randbelow(10 ** CODE_LENGTH):0{CODE_LENGTH}d}"


def _digest(code, salt):
    return hmac.new(settings.SECRET_KEY.encode(), f"{salt}:{code}".encode(), hashlib.sha256).hexdigest()


def mask_email(email):
    """ra••••@gmail.com - enough to recognise, not enough to read over a shoulder."""
    local, _, domain = (email or "").partition("@")
    keep = local[:2] if len(local) > 3 else local[:1]
    return f"{keep}{'•' * min(6, max(3, len(local) - len(keep)))}@{domain}"


def get_flow(request, purpose=None):
    flow = request.session.get(SESSION_KEY)
    if not flow or (purpose and flow.get("purpose") != purpose):
        return None
    return flow


def clear(request):
    request.session.pop(SESSION_KEY, None)


def start(request, purpose, email, *, name="", data=None, next_url="", deliver=True):
    """Begins a new flow (replacing any earlier one) and emails the first code.

    `deliver=False` starts the flow without emailing anything - used for password-free sign-in
    when no account matches, so the page looks the same and cannot reveal who is registered.
    Returns (ok, error_message).
    """
    assert purpose in PURPOSES
    request.session[SESSION_KEY] = {
        "purpose": purpose, "email": email, "name": name, "data": data or {},
        "next": next_url, "deliver": deliver,
        "hash": "", "salt": "", "expires": 0, "attempts": 0, "sent_at": 0,
    }
    return send_code(request, force=True)


def seconds_until_resend(flow):
    return max(0, int(flow.get("sent_at", 0) + OTP_RESEND_AFTER - time.time()))


def seconds_until_expiry(flow):
    return max(0, int(flow.get("expires", 0) - time.time()))


def _within_send_limits(email, ip):
    for key, limit in ((f"otp-send:{email.lower()}", OTP_MAX_SENDS), (f"otp-send-ip:{ip}", OTP_MAX_SENDS_PER_IP)):
        cache.add(key, 0, SEND_WINDOW)
        try:
            count = cache.incr(key)
        except ValueError:
            cache.set(key, 1, SEND_WINDOW)
            count = 1
        if count > limit:
            return False
    return True


def send_code(request, force=False):
    """(Re)sends a fresh code for the current flow. Returns (ok, error_message)."""
    from .emails import send_otp_email

    flow = get_flow(request)
    if flow is None:
        return False, "Your verification session has expired. Please start again."
    if not force and seconds_until_resend(flow):
        return False, f"Please wait {seconds_until_resend(flow)} seconds before asking for a new code."
    if not _within_send_limits(flow["email"], request.META.get("REMOTE_ADDR", "")):
        return False, "Too many codes requested. Please try again in an hour."

    code = generate_code()
    salt = secrets.token_hex(8)
    now = time.time()
    flow.update(hash=_digest(code, salt), salt=salt, expires=now + OTP_VALID_SECONDS, attempts=0, sent_at=now)
    request.session[SESSION_KEY] = flow
    if flow.get("deliver", True):
        if not send_otp_email(flow["email"], flow.get("name", ""), code, flow["purpose"], OTP_VALID_SECONDS // 60, request):
            flow["sent_at"] = 0  # let them retry straight away
            request.session[SESSION_KEY] = flow
            return False, "We couldn't send the email just now. Please try again in a moment."
    return True, ""


def verify(request, code):
    """Checks a code. Returns (flow, "") on success - the flow is removed so the code can't be reused -
    or (None, error_message)."""
    flow = get_flow(request)
    if flow is None:
        return None, "Your verification session has expired. Please start again."
    code = "".join(ch for ch in (code or "") if ch.isdigit())
    if len(code) != CODE_LENGTH:
        return None, f"Enter the {CODE_LENGTH}-digit code from the email."
    if not flow.get("hash") or time.time() > flow.get("expires", 0):
        return None, "This code has expired. Tap “Resend code” to get a new one."
    if flow.get("attempts", 0) >= OTP_MAX_ATTEMPTS:
        return None, "Too many incorrect attempts. Tap “Resend code” to get a new one."

    ok = flow.get("deliver", True) and hmac.compare_digest(flow["hash"], _digest(code, flow["salt"]))
    if not ok:
        flow["attempts"] = flow.get("attempts", 0) + 1
        request.session[SESSION_KEY] = flow
        left = OTP_MAX_ATTEMPTS - flow["attempts"]
        if left <= 0:
            return None, "Too many incorrect attempts. Tap “Resend code” to get a new one."
        return None, f"That code isn't right. {left} attempt{'s' if left != 1 else ''} left."
    clear(request)
    return flow, ""
