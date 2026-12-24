from django.http import HttpResponse, Http404
from rest_framework import generics
from rest_framework.permissions import AllowAny

from tickets.models import Ticket
from tickets.serializers import TicketSerializer
from company.permissions import IsEventManagerOwner


class TicketListView(generics.ListAPIView):
    """An organizer's issued tickets across their events."""

    serializer_class = TicketSerializer
    permission_classes = [IsEventManagerOwner]

    def get_queryset(self):
        qs = Ticket.objects.select_related(
            "booking", "ticket_type", "ticket_type__event"
        )
        user = self.request.user
        if not user.is_superuser:
            qs = qs.filter(ticket_type__event__manager=user)
        return qs


class TicketDetailView(generics.RetrieveAPIView):
    """Public read by ticket reference (the link in the buyer's ticket message)."""

    queryset = Ticket.objects.select_related("booking", "ticket_type", "ticket_type__event")
    serializer_class = TicketSerializer
    permission_classes = [AllowAny]
    lookup_field = "reference"


def ticket_qr_png(request, reference):
    """The ticket's QR code as a PNG, generated on request (no Cloudinary upload)."""
    ticket = (
        Ticket.objects.select_related("booking")
        .filter(reference=reference, booking__payment_status="COMPLETED")
        .first()
    )
    if not ticket:
        raise Http404("Ticket not found")
    response = HttpResponse(ticket.render_qr_png(), content_type="image/png")
    response["Cache-Control"] = "private, max-age=86400"
    return response
