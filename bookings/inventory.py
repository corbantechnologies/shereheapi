"""
Seat accounting.

`TicketType.quantity_available` and `Event.capacity` are fixed capacities. A seat is
"taken" when it is paid for (payment_status=COMPLETED) or held by a PENDING booking that
is younger than PAYMENT_TIMEOUT_MINUTES. Holds stop a ticket type from being oversold
while several buyers are paying for the last seats at the same time.
"""

from datetime import timedelta

from django.conf import settings
from django.db.models import Q, Sum
from django.utils import timezone


def hold_cutoff():
    minutes = int(getattr(settings, "PAYMENT_TIMEOUT_MINUTES", 15))
    return timezone.now() - timedelta(minutes=minutes)


def taken_filter():
    return Q(payment_status="COMPLETED") | Q(
        status="PENDING",
        payment_status__in=["PENDING", "FAILED"],
        created_at__gte=hold_cutoff(),
    )


def _sum(qs):
    return qs.aggregate(total=Sum("quantity"))["total"] or 0


def seats_taken_for_ticket_type(ticket_type, exclude_booking=None):
    from bookings.models import Booking

    qs = Booking.objects.filter(taken_filter(), ticket_type=ticket_type)
    if exclude_booking is not None:
        qs = qs.exclude(pk=exclude_booking.pk)
    return _sum(qs)


def seats_taken_for_event(event, exclude_booking=None):
    from bookings.models import Booking

    qs = Booking.objects.filter(taken_filter(), ticket_type__event=event)
    if exclude_booking is not None:
        qs = qs.exclude(pk=exclude_booking.pk)
    return _sum(qs)


def seats_left(ticket_type, exclude_booking=None):
    """
    Seats still available for ticket_type, considering both the ticket type's own limit
    and the event capacity. None = unlimited.
    """
    limits = []
    if ticket_type.is_limited and ticket_type.quantity_available is not None:
        limits.append(
            ticket_type.quantity_available
            - seats_taken_for_ticket_type(ticket_type, exclude_booking)
        )
    capacity = ticket_type.event.capacity
    if capacity is not None:
        limits.append(capacity - seats_taken_for_event(ticket_type.event, exclude_booking))
    if not limits:
        return None
    return max(0, min(limits))


def lock_inventory(ticket_type):
    """
    Lock the ticket type and its event rows for the rest of the transaction, so two
    buyers can't both take the last seat. Must be called inside transaction.atomic().
    """
    from events.models import Event
    from tickettypes.models import TicketType

    Event.objects.select_for_update().filter(pk=ticket_type.event_id).first()
    return TicketType.objects.select_for_update().get(pk=ticket_type.pk)
