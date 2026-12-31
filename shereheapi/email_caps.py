"""
Caps on emails that anyone can trigger without signing in (password reset).

Per address: at most EMAIL_CAP_PER_ADDRESS an hour, so one inbox can't be
flooded. Overall: at most EMAIL_CAP_PER_HOUR an hour across everyone, so a
flood of different addresses can't run up the email bill. When a cap is hit
the email is skipped and the caller gets the same answer as always, so the
cap tells nobody whether an account exists.
"""

import hashlib
import logging

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)
HOUR = 3600


def _bump(key):
    if cache.add(key, 1, HOUR):
        return 1
    try:
        return cache.incr(key)
    except ValueError:  # expired between add and incr
        cache.set(key, 1, HOUR)
        return 1


def allow_email(kind, address):
    """Counts one email of this kind to this address; False when it must be skipped."""
    digest = hashlib.sha256((address or "").strip().lower().encode()).hexdigest()[:32]
    if _bump(f"emailcap:{kind}:addr:{digest}") > settings.EMAIL_CAP_PER_ADDRESS:
        logger.warning("Skipped %s email: per-address cap reached", kind)
        return False
    if _bump(f"emailcap:{kind}:all") > settings.EMAIL_CAP_PER_HOUR:
        logger.warning("Skipped %s email: hourly cap of %s reached", kind, settings.EMAIL_CAP_PER_HOUR)
        return False
    return True
