"""Sherehe admin: see how tickets reached buyers (WhatsApp and email) and resend them."""

from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from notifications import ljk
from notifications.models import TicketDelivery


def _is_admin(request):
    return bool(request.user and request.user.is_authenticated and (request.user.is_superuser or request.user.is_staff))


def _forbidden():
    return Response({"error": "Sherehe admins only."}, status=403)


def _row(d):
    b = d.booking
    event = b.ticket_type.event if b.ticket_type_id else None
    return {
        "booking_reference": b.reference,
        "booking_code": b.booking_code,
        "event_name": event.name if event else "",
        "event_code": event.event_code if event else "",
        "name": b.name,
        "phone": b.phone,
        "email": b.email,
        "status": d.status,
        "whatsapp_status": d.whatsapp_status,
        "email_status": d.email_status,
        "attempts": d.attempts,
        "last_error": d.last_error,
        "next_attempt_at": d.next_attempt_at,
        "sent_at": d.sent_at,
        "created_at": d.created_at,
    }


def _config():
    return {
        "ljk_configured": ljk.is_configured(),
        "ticket_template": getattr(settings, "LJK_TICKET_TEMPLATE_NAME", ""),
        "ticket_template_language": getattr(settings, "LJK_TICKET_TEMPLATE_LANGUAGE", ""),
        "email_configured": bool(getattr(settings, "RESEND_API_KEY", "")),
    }


class AdminDeliveriesView(APIView):
    """
    GET /api/v1/notifications/deliveries/?show=problems|failed|pending|sent|all&q=
    Most recent 200 ticket deliveries with WhatsApp/email status and the last error.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _is_admin(request):
            return _forbidden()
        qs = TicketDelivery.objects.select_related("booking", "booking__ticket_type__event")
        show = request.query_params.get("show", "problems")
        if show == "problems":
            qs = qs.filter(~Q(last_error="") | Q(status__in=["FAILED", "PENDING"]) | Q(whatsapp_status="FAILED"))
        elif show in ("failed", "pending", "sent"):
            qs = qs.filter(status=show.upper())
        q = (request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(booking__booking_code__icontains=q)
                | Q(booking__reference__icontains=q)
                | Q(booking__phone__icontains=q)
                | Q(booking__email__icontains=q)
                | Q(booking__name__icontains=q)
                | Q(booking__ticket_type__event__name__icontains=q)
            )
        counts = {
            "failed": TicketDelivery.objects.filter(status="FAILED").count(),
            "pending": TicketDelivery.objects.filter(status="PENDING").count(),
            "whatsapp_failed": TicketDelivery.objects.filter(whatsapp_status="FAILED").count(),
        }
        return Response({"config": _config(), "counts": counts, "results": [_row(d) for d in qs[:200]]})


class AdminDeliveryWhatsAppView(APIView):
    """GET /api/v1/notifications/deliveries/<booking_reference>/whatsapp/ : live status from LJK."""

    permission_classes = [IsAuthenticated]

    def get(self, request, reference):
        if not _is_admin(request):
            return _forbidden()
        return Response(ljk.message_status(f"TKT-WA-{reference}"))


class AdminDeliveryResendView(APIView):
    """
    POST /api/v1/notifications/deliveries/<booking_reference>/resend/ {channel: whatsapp|email|both}
    Sends the tickets again now and returns the new result.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, reference):
        if not _is_admin(request):
            return _forbidden()
        d = TicketDelivery.objects.filter(booking__reference=reference).first()
        if not d:
            return Response({"error": "No delivery for this booking. Is it paid?"}, status=404)
        channel = request.data.get("channel", "both")
        if channel in ("whatsapp", "both"):
            d.whatsapp_status = ""
        if channel in ("email", "both"):
            d.email_status = ""
        d.status = "PENDING"
        d.next_attempt_at = timezone.now()
        d.save(update_fields=["whatsapp_status", "email_status", "status", "next_attempt_at", "updated_at"])

        from notifications.service import process_delivery

        process_delivery(d.pk)
        d.refresh_from_db()
        return Response(_row(d))
