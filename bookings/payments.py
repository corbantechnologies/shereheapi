"""
Payment outcomes for bookings. Used by the M-Pesa callback, the zero-amount
(free ticket) path, and the reconciliation job, so all three behave the same way.
"""

import logging
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from bookings.inventory import lock_inventory, seats_left
from bookings.models import Booking

logger = logging.getLogger(__name__)


def amount_to_charge(booking) -> int:
    """M-Pesa takes whole shillings."""
    return int(Decimal(booking.amount).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _issue_tickets(booking):
    from tickets.models import Ticket

    # Group tickets ("Table of 10") admit several people, each with their own QR code.
    people = booking.quantity * max(1, booking.ticket_type.group_size or 1)
    existing = booking.tickets.count()
    for _ in range(max(0, people - existing)):
        Ticket.objects.create(booking=booking, ticket_type=booking.ticket_type)


def _count_coupon(booking):
    if not booking.coupon_id:
        return
    from coupons.models import Coupon

    Coupon.objects.filter(pk=booking.coupon_id).update(
        tickets_sold=F("tickets_sold") + booking.quantity,
        usage_count=F("usage_count") + 1,
    )
    coupon = Coupon.objects.get(pk=booking.coupon_id)
    if coupon.usage_limit > 0 and coupon.usage_count >= coupon.usage_limit and coupon.is_active:
        coupon.is_active = False
        coupon.save(update_fields=["is_active", "updated_at"])


def confirm_payment(
    booking_id,
    *,
    receipt=None,
    amount_paid=None,
    payer_phone=None,
    method="M-Pesa STK Push",
    description="Payment confirmed",
):
    """
    Mark a booking paid and issue its tickets, exactly once.
    Returns (booking, issued: bool). If the payment can't be honoured automatically
    (wrong amount, or the hold expired and the event sold out meanwhile) the booking
    is flagged requires_review for a refund or manual decision, and no tickets are issued.
    """
    with transaction.atomic():
        booking = (
            Booking.objects.select_for_update()
            .select_related("ticket_type", "ticket_type__event")
            .get(pk=booking_id)
        )
        if booking.payment_status == "COMPLETED":
            return booking, False  # duplicate callback / already reconciled

        if receipt and Booking.objects.filter(mpesa_receipt_number=receipt).exclude(
            pk=booking.pk
        ).exists():
            booking.requires_review = True
            booking.review_reason = f"M-Pesa receipt {receipt} was already used by another booking"
            booking.save(update_fields=["requires_review", "review_reason", "updated_at"])
            logger.error("[PAYMENT] Reused receipt %s on booking %s", receipt, booking.booking_code)
            return booking, False

        booking.payment_status = "COMPLETED"
        booking.payment_date = timezone.now()
        booking.payment_method = method
        booking.payment_status_description = description[:100]
        if receipt:
            booking.mpesa_receipt_number = receipt
            booking.confirmation_code = receipt
        if amount_paid is not None:
            booking.amount_paid = Decimal(str(amount_paid))
        if payer_phone:
            booking.payment_account = str(payer_phone)

        expected = booking.amount_charged if booking.amount_charged is not None else amount_to_charge(booking)
        if amount_paid is not None and Decimal(str(amount_paid)) < Decimal(expected):
            booking.requires_review = True
            booking.review_reason = (
                f"Paid KES {amount_paid}, expected KES {expected}. No tickets issued."
            )
            booking.save()
            logger.error("[PAYMENT] Underpayment on booking %s", booking.booking_code)
            return booking, False

        # A payment that lands after the seat hold expired is honoured only if seats
        # are still free; otherwise it needs a refund.
        if booking.status != "PENDING" or booking.is_hold_expired:
            lock_inventory(booking.ticket_type)
            left = seats_left(booking.ticket_type, exclude_booking=booking)
            if left is not None and booking.quantity > left:
                booking.requires_review = True
                booking.review_reason = (
                    "Paid after the seat hold expired and the tickets sold out meanwhile. Refund the buyer."
                )
                booking.save()
                logger.error("[PAYMENT] Late payment, sold out: %s", booking.booking_code)
                return booking, False

        booking.status = "CONFIRMED"
        booking.redirect_url = f"{settings.SITE_URL}/payment/{booking.reference}/success"
        booking.save()
        _issue_tickets(booking)
        _count_coupon(booking)

        from notifications.service import queue_ticket_delivery

        queue_ticket_delivery(booking)

    logger.info("[PAYMENT] Booking %s confirmed (%s)", booking.booking_code, receipt or method)
    return booking, True


def mark_payment_failed(booking_id, description="Payment failed"):
    """
    A failed or cancelled STK push. The booking stays PENDING (and keeps its seat hold
    until it expires) so the buyer can retry from the same page.
    """
    with transaction.atomic():
        booking = Booking.objects.select_for_update().get(pk=booking_id)
        if booking.payment_status == "COMPLETED":
            return booking
        booking.payment_status = "FAILED"
        booking.payment_status_description = (description or "Payment failed")[:100]
        booking.redirect_url = f"{settings.SITE_URL}/payment/{booking.reference}/failure"
        booking.save(
            update_fields=[
                "payment_status",
                "payment_status_description",
                "redirect_url",
                "updated_at",
            ]
        )
        return booking
