from rest_framework import generics
from rest_framework.permissions import AllowAny

from bookings.serializers import BookingSerializer
from bookings.models import Booking
from company.permissions import IsEventManagerOwner


class BookingCreateView(generics.CreateAPIView):
    queryset = Booking.objects.all()
    serializer_class = BookingSerializer
    permission_classes = [AllowAny]
    throttle_scope = "booking"


class BookingListView(generics.ListAPIView):
    """An organizer's bookings across their events (expired, unpaid holds hidden)."""

    serializer_class = BookingSerializer
    permission_classes = [IsEventManagerOwner]

    def get_queryset(self):
        user = self.request.user
        queryset = Booking.objects.select_related(
            "ticket_type", "ticket_type__event", "coupon"
        ).prefetch_related("tickets")
        if not user.is_superuser:
            queryset = queryset.filter(ticket_type__event__manager=user)
        return queryset.exclude(status="EXPIRED")


class BookingDetailView(generics.RetrieveAPIView):
    """
    Public read by booking reference (the buyer's payment and ticket pages use it).
    The reference is a long random value; payment details are hidden from non-organizers.
    """

    queryset = Booking.objects.select_related("ticket_type", "ticket_type__event")
    serializer_class = BookingSerializer
    permission_classes = [AllowAny]
    lookup_field = "reference"
