"""
One place that loads events for lists with a fixed number of queries, however many
bookings and tickets there are. Serializers read the annotated numbers (_sold, _taken,
_tickets_sold) and the prefetched rows instead of querying once per row.
"""

from django.db.models import Count, IntegerField, OuterRef, Prefetch, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce


def _sum_bookings(filter_q):
    from bookings.models import Booking

    return Coalesce(
        Subquery(
            Booking.objects.filter(filter_q, ticket_type=OuterRef("pk"))
            .order_by()
            .values("ticket_type")
            .annotate(t=Sum("quantity"))
            .values("t")[:1],
            output_field=IntegerField(),
        ),
        Value(0),
    )


def ticket_types_queryset():
    from bookings.inventory import taken_filter
    from tickettypes.models import TicketType

    return TicketType.objects.annotate(
        _sold=_sum_bookings(Q(payment_status="COMPLETED")),
        _taken=_sum_bookings(taken_filter()),
    )


def bookings_queryset():
    from bookings.models import Booking
    from tickets.models import Ticket

    return (
        Booking.objects.select_related("ticket_type__event", "coupon")
        .prefetch_related(
            Prefetch("tickets", queryset=Ticket.objects.select_related("ticket_type")),
            "refund_requests",
        )
        .order_by("-created_at")
    )


def prefetch_events(qs, with_bookings=False):
    """Events with their ticket types (and, for organizers, bookings and tickets)."""
    tt = ticket_types_queryset()
    lookups = [Prefetch("ticket_types", queryset=tt), "coupons"]
    if with_bookings:
        lookups = [
            Prefetch(
                "ticket_types",
                queryset=tt.prefetch_related(Prefetch("bookings", queryset=bookings_queryset())),
            ),
            "coupons",
        ]
    from tickets.models import Ticket

    tickets_sold = Coalesce(
        Subquery(
            Ticket.objects.filter(ticket_type__event=OuterRef("pk"))
            .order_by()
            .values("ticket_type__event")
            .annotate(n=Count("pk"))
            .values("n")[:1],
            output_field=IntegerField(),
        ),
        Value(0),
    )
    return qs.select_related("company", "manager").annotate(_tickets_sold=tickets_sold).prefetch_related(*lookups)


def sees_private(request):
    """Organizers and Sherehe admins get bookings and private fields; buyers don't."""
    user = getattr(request, "user", None)
    return bool(
        user
        and user.is_authenticated
        and (user.is_superuser or getattr(user, "is_event_manager", False))
    )
