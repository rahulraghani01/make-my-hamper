"""Small cache-based rate limits shared by the login, admin, contact, newsletter and
track-order forms.

Each limit is a counter in the Django cache that expires after ``window`` seconds.
Counters are never reset by a success, so a valid look-up can't be used to clear a
run of guesses.
"""
from django.core.cache import cache


def client_ip(request):
    return request.META.get("REMOTE_ADDR", "") or "unknown"


def _key(scope, ident):
    return f"throttle:{scope}:{str(ident).lower()[:200]}"


def count(scope, ident):
    return cache.get(_key(scope, ident)) or 0


def hit(scope, ident, window):
    """Add one to the counter and return the new value."""
    key = _key(scope, ident)
    cache.add(key, 0, window)
    try:
        return cache.incr(key)
    except ValueError:  # expired between add() and incr()
        cache.set(key, 1, window)
        return 1


def clear(scope, ident):
    cache.delete(_key(scope, ident))


def blocked(checks):
    """``checks`` is a list of (scope, ident, limit). True when any counter is at its limit."""
    return any(ident and count(scope, ident) >= limit for scope, ident, limit in checks)


def allow(checks, window):
    """For simple 'N actions per window' limits: False when over a limit, otherwise counts
    the action against every counter and returns True."""
    if blocked(checks):
        return False
    for scope, ident, _limit in checks:
        if ident:
            hit(scope, ident, window)
    return True


# --- password sign-in (customers and admin) -------------------------------- #
LOGIN_EMAIL_LIMIT = 5        # wrong passwords per account ...
LOGIN_IP_LIMIT = 20          # ... or per visitor IP ...
LOGIN_WINDOW = 15 * 60       # ... in 15 minutes, then sign-in is paused


def login_checks(scope, request, email):
    return [(f"{scope}-email", email, LOGIN_EMAIL_LIMIT), (f"{scope}-ip", client_ip(request), LOGIN_IP_LIMIT)]


def login_blocked(scope, request, email):
    return blocked(login_checks(scope, request, email))


def login_failed(scope, request, email):
    for s, ident, _limit in login_checks(scope, request, email):
        if ident:
            hit(s, ident, LOGIN_WINDOW)


def login_succeeded(scope, request, email):
    # A correct password clears that account's counter (the IP counter keeps running).
    clear(f"{scope}-email", email)
