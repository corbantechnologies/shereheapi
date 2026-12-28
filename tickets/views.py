from django.db import transaction
from django.http import HttpResponse, Http404
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.views import APIView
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
        .filter(reference=reference, booking__payment_status="COMPLETED", is_void=False)
        .first()
    )
    if not ticket:
        raise Http404("Ticket not found")
    response = HttpResponse(ticket.render_qr_png(), content_type="image/png")
    response["Cache-Control"] = "private, max-age=86400"
    return response


def booking_tickets_pdf_view(request, reference):
    """All of a paid booking's tickets as a PDF, one page each (public by booking reference)."""
    from bookings.models import Booking
    from tickets.pdf import booking_tickets_pdf, pdf_filename, printable_tickets

    booking = (
        Booking.objects.select_related("ticket_type__event__company")
        .filter(reference=reference, payment_status="COMPLETED")
        .first()
    )
    tickets = printable_tickets(booking) if booking else []
    if not tickets:
        raise Http404("No tickets for this booking")
    response = HttpResponse(booking_tickets_pdf(booking, tickets), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{pdf_filename(booking)}"'
    response["Cache-Control"] = "private, no-store"
    return response


class TicketTransferView(APIView):
    """
    POST /api/v1/tickets/<reference>/transfer/ {name, phone, email?}
    Gives the ticket to someone else. The ticket gets a new code and link, so the old
    QR code and link stop working, and the new holder gets it by WhatsApp and email.
    Whoever has the ticket link can transfer it (the link is the proof of holding it).
    """

    permission_classes = [AllowAny]
    throttle_scope = "booking"

    def post(self, request, reference):
        from accounts.utils import generate_reference
        from notifications.extra import notify_ticket_transfer
        from notifications.phone import normalize_phone_e164
        from tickets.models import TicketTransfer
        from tickets.utils import generate_ticket_code

        name = str(request.data.get("name", "")).strip()[:255]
        phone = normalize_phone_e164(request.data.get("phone") or "")
        email = str(request.data.get("email") or "").strip()[:254]
        if not name or not (len(phone) == 12 and phone.startswith(("2547", "2541"))):
            return Response(
                {"error": "Enter the person's name and a Kenyan mobile number, e.g. 0712345678."},
                status=400,
            )

        with transaction.atomic():
            ticket = (
                Ticket.objects.select_for_update()
                .select_related("booking", "ticket_type", "ticket_type__event")
                .filter(reference=reference)
                .first()
            )
            if not ticket or ticket.booking.payment_status != "COMPLETED":
                return Response({"error": "Ticket not found."}, status=404)
            event = ticket.ticket_type.event if ticket.ticket_type else None
            if ticket.is_used:
                return Response({"error": "This ticket has already been used at the gate."}, status=400)
            if ticket.is_void:
                return Response({"error": "This ticket was cancelled."}, status=400)
            if event and (event.is_closed or (event.end_date or event.start_date) < timezone.localdate()):
                return Response({"error": "This event has ended."}, status=400)
            if ticket.booking.refund_requests.filter(status__in=["PENDING", "APPROVED"]).exists():
                return Response(
                    {"error": "This booking has a refund request open, so its tickets can't be sent on."},
                    status=400,
                )
            TicketTransfer.objects.create(
                ticket=ticket,
                from_name=ticket.holder_name or ticket.booking.name,
                from_phone=ticket.holder_phone or ticket.booking.phone,
                to_name=name,
                to_phone=phone,
                to_email=email,
                old_ticket_code=ticket.ticket_code,
            )
            ticket.ticket_code = generate_ticket_code()
            ticket.reference = generate_reference()
            ticket.holder_name, ticket.holder_phone, ticket.holder_email = name, phone, email
            ticket.transferred_at = timezone.now()
            ticket.save()
            transaction.on_commit(lambda: notify_ticket_transfer(ticket))

        return Response({"message": f"Ticket sent to {name}.", "holder_name": name}, status=200)
