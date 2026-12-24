"""Background jobs for bookings: expiring unpaid holds and reconciling M-Pesa payments."""

import logging
from datetime import timedelta

from django.utils import timezone

from bookings.inventory import hold_cutoff
from bookings.models import Booking

logger = logging.getLogger(__name__)

# Keep asking Daraja about an STK push for this long before giving up.
RECONCILE_WINDOW = timedelta(hours=24)
# Wait this long after the STK push before the first query (the callback usually wins).
RECONCILE_GRACE = timedelta(minutes=2)


def expire_unpaid_bookings():
    """
    Mark unpaid PENDING bookings past their hold as EXPIRED (never delete them: an
    M-Pesa payment can still arrive later and must find its booking).
    Bookings with an STK push still inside the reconcile window are left for reconcile.
    """
    now = timezone.now()
    qs = Booking.objects.filter(
        status="PENDING",
        payment_status__in=["PENDING", "FAILED"],
        created_at__lt=hold_cutoff(),
    ).exclude(
        payment_status="PENDING",
        stk_requested_at__gte=now - RECONCILE_WINDOW,
    )
    return qs.update(status="EXPIRED", updated_at=now)


def reconcile_pending_payments(limit=50):
    """
    Ask Daraja (STK Query) about STK pushes that never got a usable callback, and
    confirm or fail them. This is what catches "paid but no ticket" cases.
    """
    from bookings.payments import confirm_payment, mark_payment_failed
    from mpesa import daraja

    if not daraja.credentials_configured():
        return {"checked": 0}

    now = timezone.now()
    candidates = Booking.objects.filter(
        payment_status="PENDING",
        checkout_request_id__isnull=False,
        stk_requested_at__lte=now - RECONCILE_GRACE,
        stk_requested_at__gte=now - RECONCILE_WINDOW,
    ).order_by("stk_requested_at")[:limit]

    stats = {"checked": 0, "paid": 0, "failed": 0, "pending": 0}
    for booking in candidates:
        stats["checked"] += 1
        result = daraja.stk_query(booking.checkout_request_id)
        if result.state == "PAID":
            confirm_payment(
                booking.pk,
                receipt=booking.confirmation_code or None,
                amount_paid=booking.amount_paid,
                payer_phone=booking.payment_account,
                description="Payment confirmed (STK Query)",
            )
            stats["paid"] += 1
        elif result.state == "FAILED":
            mark_payment_failed(booking.pk, result.description)
            stats["failed"] += 1
        else:
            stats["pending"] += 1
    if stats["checked"]:
        logger.info("[RECONCILE] %s", stats)
    return stats
