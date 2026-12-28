"""
Refund requests. The buyer asks from their ticket page; the organizer approves or
declines in the portal; Sherehe sends the money back by M-Pesa and marks it refunded.
"""

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from bookings.models import Booking, RefundRequest
from company.permissions import is_owner_or_admin


def refund_row(r):
    b = r.booking
    event = b.ticket_type.event
    return {
        "reference": r.reference,
        "status": r.status,
        "status_label": r.get_status_display(),
        "amount": float(r.amount),
        "reason": r.reason,
        "organizer_note": r.organizer_note,
        "mpesa_reference": r.mpesa_reference,
        "created_at": r.created_at,
        "decided_at": r.decided_at,
        "refunded_at": r.refunded_at,
        "booking": {
            "reference": b.reference,
            "booking_code": b.booking_code,
            "name": b.name,
            "phone": b.phone,
            "email": b.email,
            "quantity": b.quantity,
            "ticket_type": b.ticket_type.name,
            "mpesa_receipt_number": b.mpesa_receipt_number,
        },
        "event": {"event_code": event.event_code, "name": event.name, "start_date": event.start_date},
    }


class RefundRequestCreateView(APIView):
    """POST /api/v1/bookings/<reference>/refund-request/ {reason} (the buyer, from their ticket page)."""

    permission_classes = [AllowAny]
    throttle_scope = "booking"

    def post(self, request, reference):
        from notifications.extra import notify_organizer_refund_request, notify_refund_update

        reason = str(request.data.get("reason", "")).strip()[:2000]
        if len(reason) < 3:
            return Response({"reason": "Tell the organizer why you need a refund."}, status=400)
        with transaction.atomic():
            booking = (
                Booking.objects.select_for_update()
                .select_related("ticket_type", "ticket_type__event", "ticket_type__event__company")
                .filter(reference=reference)
                .first()
            )
            if not booking or booking.payment_status != "COMPLETED":
                return Response({"error": "Booking not found."}, status=404)
            if booking.amount <= 0:
                return Response({"error": "Free tickets have nothing to refund."}, status=400)
            event = booking.ticket_type.event
            if event.start_date < timezone.localdate():
                return Response({"error": "Refunds can only be asked for before the event."}, status=400)
            if booking.refund_requests.filter(status__in=["PENDING", "APPROVED", "REFUNDED"]).exists():
                return Response({"error": "This booking already has a refund request."}, status=400)
            if booking.tickets.filter(is_used=True).exists():
                return Response({"error": "A ticket on this booking has been used at the gate."}, status=400)
            if booking.tickets.filter(transferred_at__isnull=False).exists():
                return Response(
                    {"error": "A ticket on this booking was sent to someone else, so it can't be refunded here."},
                    status=400,
                )
            refund = RefundRequest.objects.create(booking=booking, reason=reason, amount=booking.amount)
            transaction.on_commit(lambda: (notify_refund_update(refund), notify_organizer_refund_request(refund)))
        return Response(refund_row(refund), status=201)


class RefundListView(APIView):
    """GET /api/v1/bookings/refunds/?status=PENDING&event=<code> (organizer: own events; admins: all)."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        qs = RefundRequest.objects.select_related(
            "booking", "booking__ticket_type", "booking__ticket_type__event"
        )
        if not request.user.is_superuser:
            qs = qs.filter(booking__ticket_type__event__manager=request.user)
        if request.query_params.get("status"):
            qs = qs.filter(status=request.query_params["status"])
        if request.query_params.get("event"):
            qs = qs.filter(booking__ticket_type__event__event_code=request.query_params["event"])
        return Response([refund_row(r) for r in qs[:500]])


class RefundDecisionView(APIView):
    """
    POST /api/v1/bookings/refunds/<reference>/decide/ {decision: approve|decline, note?} (organizer).
    POST /api/v1/bookings/refunds/<reference>/refunded/ {mpesa_reference} (Sherehe admins, after
    sending the money back).
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, reference, action):
        from notifications.extra import notify_refund_update

        with transaction.atomic():
            refund = get_object_or_404(
                RefundRequest.objects.select_for_update().select_related(
                    "booking", "booking__ticket_type", "booking__ticket_type__event"
                ),
                reference=reference,
            )
            booking = refund.booking
            event = booking.ticket_type.event
            if action == "decide":
                if not is_owner_or_admin(request.user, event):
                    return Response({"error": "Refund not found."}, status=404)
                if refund.status != "PENDING":
                    return Response({"error": "This request was already answered."}, status=400)
                decision = str(request.data.get("decision", "")).lower()
                if decision not in ("approve", "decline"):
                    return Response({"decision": "Choose approve or decline."}, status=400)
                refund.organizer_note = str(request.data.get("note", ""))[:2000]
                refund.decided_at = timezone.now()
                if decision == "approve":
                    if booking.tickets.filter(is_used=True).exists():
                        return Response({"error": "A ticket on this booking was used at the gate."}, status=400)
                    refund.status = "APPROVED"
                    booking.tickets.update(is_void=True)
                else:
                    refund.status = "DECLINED"
                refund.save()
            elif action == "refunded":
                if not request.user.is_superuser:
                    return Response({"error": "Only Sherehe admins mark refunds as sent."}, status=403)
                if refund.status != "APPROVED":
                    return Response({"error": "Only approved refunds can be marked as sent."}, status=400)
                refund.status = "REFUNDED"
                refund.refunded_at = timezone.now()
                refund.mpesa_reference = str(request.data.get("mpesa_reference", ""))[:100]
                refund.save()
                booking.payment_status = "REVERSED"
                booking.status = "CANCELLED"
                booking.save(update_fields=["payment_status", "status", "updated_at"])
            else:
                return Response(status=404)
            transaction.on_commit(lambda: notify_refund_update(refund))
        return Response(refund_row(refund))
