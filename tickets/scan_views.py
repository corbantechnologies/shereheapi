import hmac
import logging

from django.core.cache import cache
from django.utils import timezone
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import AllowAny

from events.models import Event
from tickets.models import Ticket, TicketScanLog
from tickettypes.models import TicketType

logger = logging.getLogger(__name__)


GATE_MAX_FAILURES = 10  # wrong PINs per event per IP ...
GATE_LOCKOUT_SECONDS = 15 * 60  # ... before that IP is locked out for 15 minutes


def _client_ip(request):
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    return (forwarded.split(",")[0].strip() if forwarded else "") or request.META.get(
        "REMOTE_ADDR", ""
    )


def is_organizer(request, event):
    user = request.user
    return bool(
        user and user.is_authenticated and (user.is_superuser or event.manager_id == user.pk)
    )


def check_gate_authorization(request, event):
    """
    Gate operations are allowed for:
    1. the event's organizer (or a superuser), logged in; or
    2. gate staff sending the event's gate PIN in the X-Gate-Passcode header
       (or "gate_passcode" in a POST body). PINs in the URL are not accepted, because
       URLs end up in logs and browser history.
    Wrong PINs are counted per event and IP and lock the IP out for 15 minutes.
    """
    request.gate_staff = None
    if is_organizer(request, event):
        return True, "Authenticated Organizer"

    fail_key = f"gate-fail:{event.pk}:{_client_ip(request)}"
    if (cache.get(fail_key) or 0) >= GATE_MAX_FAILURES:
        return False, "Too many wrong PINs. Try again in 15 minutes."

    passcode = request.headers.get("X-Gate-Passcode") or (
        request.data.get("gate_passcode") if request.method == "POST" else None
    )
    if passcode and event.gate_passcode:
        if hmac.compare_digest(
            str(passcode).strip().upper(), event.gate_passcode.strip().upper()
        ):
            return True, "Authorized via Passcode"
    if passcode:
        # Each gate staff member's own PIN, so check-ins show who let people in.
        from events.models import GateStaff

        wanted = str(passcode).strip().upper()
        for staff in GateStaff.objects.filter(event=event, is_active=True):
            if hmac.compare_digest(wanted, staff.pin.upper()):
                request.gate_staff = staff
                return True, f"Gate staff: {staff.name}"

    if passcode:
        try:
            cache.incr(fail_key)
        except ValueError:
            cache.set(fail_key, 1, GATE_LOCKOUT_SECONDS)
    return False, "Invalid gate authorization"


def _admit(ticket, gate_station, user, staff=None):
    """
    Mark the ticket used only if it is still unused, in one UPDATE, so two gates
    scanning the same ticket at the same moment can't both admit it.
    """
    now = timezone.now()
    updated = Ticket.objects.filter(pk=ticket.pk, is_used=False).update(
        is_used=True,
        used_at=now,
        gate_station=gate_station,
        scanned_by=user if user.is_authenticated else None,
        checked_in_by_staff=staff,
        updated_at=now,
    )
    if updated:
        ticket.is_used, ticket.used_at, ticket.gate_station = True, now, gate_station
    return bool(updated), now


class TicketScanView(APIView):
    permission_classes = [AllowAny]
    # Busy gates share one venue IP, so the general rate limits are off here.
    # Wrong PINs are limited per event and IP in check_gate_authorization().
    throttle_classes = []

    def post(self, request, event_code, *args, **kwargs):
        try:
            event = Event.objects.get(event_code=event_code)
        except Event.DoesNotExist:
            return Response(
                {"status": "INVALID_EVENT", "error": "Event not found"},
                status=status.HTTP_404_NOT_FOUND,
            )

        is_auth, auth_msg = check_gate_authorization(request, event)
        if not is_auth:
            return Response(
                {"status": "UNAUTHORIZED", "error": auth_msg},
                status=status.HTTP_403_FORBIDDEN,
            )

        raw_code = request.data.get("ticket_code") or request.data.get("qr_data")
        gate_station = request.data.get("gate_station", "Main Gate")

        if not raw_code:
            return Response(
                {"status": "BAD_REQUEST", "error": "ticket_code or qr_data is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # QR codes hold a signed ticket code ("SHT1.<code>.<sig>"). Staff may also type
        # the ticket code, or scan an older link-style QR (".../tickets/<reference>/").
        clean_code = str(raw_code).strip()
        code, signed = Ticket.parse_qr_payload(clean_code)
        ticket = None
        if signed and code is None:
            clean_code = clean_code[:120]
        elif signed:
            ticket = (
                Ticket.objects.select_related("booking", "ticket_type", "ticket_type__event")
                .filter(ticket_code=code)
                .first()
            )
        else:
            if "/tickets/" in clean_code:
                clean_code = clean_code.split("/tickets/")[-1].strip("/").strip()
            ticket = (
                Ticket.objects.select_related("booking", "ticket_type", "ticket_type__event")
                .filter(reference=clean_code)
                .first()
                or Ticket.objects.select_related(
                    "booking", "ticket_type", "ticket_type__event"
                )
                .filter(ticket_code=clean_code.upper())
                .first()
            )

        if not ticket:
            TicketScanLog.objects.create(
                event_code=event_code,
                scanned_code=clean_code,
                status="NOT_FOUND",
                gate_station=gate_station,
                scanned_by=request.user if request.user.is_authenticated else None,
                gate_staff=getattr(request, "gate_staff", None),
                notes="Ticket not found in system",
            )
            return Response(
                {
                    "status": "NOT_FOUND",
                    "error": "Ticket not found. Invalid barcode or QR code.",
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        # Validate ticket belongs to this event
        ticket_event = getattr(ticket.ticket_type, "event", None)
        if not ticket_event or ticket_event.event_code != event_code:
            TicketScanLog.objects.create(
                ticket=ticket,
                event_code=event_code,
                scanned_code=clean_code,
                status="INVALID_EVENT",
                gate_station=gate_station,
                scanned_by=request.user if request.user.is_authenticated else None,
                gate_staff=getattr(request, "gate_staff", None),
                notes=f"Ticket belongs to different event ({ticket_event.name if ticket_event else 'Unknown'})",
            )
            return Response(
                {
                    "status": "INVALID_EVENT",
                    "error": f"Ticket belongs to a different event: {ticket_event.name if ticket_event else 'Unknown'}",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Check booking payment status
        if ticket.booking.payment_status != "COMPLETED":
            TicketScanLog.objects.create(
                ticket=ticket,
                event_code=event_code,
                scanned_code=clean_code,
                status="UNPAID",
                gate_station=gate_station,
                scanned_by=request.user if request.user.is_authenticated else None,
                gate_staff=getattr(request, "gate_staff", None),
                notes=f"Booking payment status is {ticket.booking.payment_status}",
            )
            return Response(
                {
                    "status": "UNPAID",
                    "error": f"Ticket is unpaid. Payment status: {ticket.booking.payment_status}",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Cancelled tickets (approved refunds) can't get in.
        if ticket.is_void:
            TicketScanLog.objects.create(
                ticket=ticket,
                event_code=event_code,
                scanned_code=clean_code,
                status="VOID",
                gate_station=gate_station,
                scanned_by=request.user if request.user.is_authenticated else None,
                gate_staff=getattr(request, "gate_staff", None),
                notes="Ticket was cancelled (refund)",
            )
            return Response(
                {"status": "VOID", "error": "This ticket was cancelled and can't be used."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Check duplicate scan
        if ticket.is_used:
            TicketScanLog.objects.create(
                ticket=ticket,
                event_code=event_code,
                scanned_code=clean_code,
                status="ALREADY_USED",
                gate_station=gate_station,
                scanned_by=request.user if request.user.is_authenticated else None,
                gate_staff=getattr(request, "gate_staff", None),
                notes=f"Duplicate entry attempt. First scanned at {ticket.used_at} at {ticket.gate_station}",
            )
            return Response(
                {
                    "status": "ALREADY_USED",
                    "error": "⚠️ TICKET ALREADY SCANNED!",
                    "attendee_name": ticket.holder_name or ticket.booking.name,
                    "ticket_type": ticket.ticket_type.name if ticket.ticket_type else "General",
                    "first_used_at": ticket.used_at,
                    "first_gate_station": ticket.gate_station,
                    "ticket_code": ticket.ticket_code,
                    "reference": ticket.reference,
                },
                status=status.HTTP_409_CONFLICT,
            )

        # Valid scan - mark used (atomically)
        admitted, now = _admit(ticket, gate_station, request.user, getattr(request, "gate_staff", None))
        if not admitted:
            ticket.refresh_from_db()
            TicketScanLog.objects.create(
                ticket=ticket,
                event_code=event_code,
                scanned_code=clean_code,
                status="ALREADY_USED",
                gate_station=gate_station,
                scanned_by=request.user if request.user.is_authenticated else None,
                gate_staff=getattr(request, "gate_staff", None),
                notes="Scanned at another gate at the same moment",
            )
            return Response(
                {
                    "status": "ALREADY_USED",
                    "error": "⚠️ TICKET ALREADY SCANNED!",
                    "attendee_name": ticket.holder_name or ticket.booking.name,
                    "first_used_at": ticket.used_at,
                    "first_gate_station": ticket.gate_station,
                    "ticket_code": ticket.ticket_code,
                    "reference": ticket.reference,
                },
                status=status.HTTP_409_CONFLICT,
            )

        TicketScanLog.objects.create(
            ticket=ticket,
            event_code=event_code,
            scanned_code=clean_code,
            status="VALID",
            gate_station=gate_station,
            scanned_by=request.user if request.user.is_authenticated else None,
            gate_staff=getattr(request, "gate_staff", None),
            notes="Successful check-in",
        )

        return Response(
            {
                "status": "VALID",
                "message": "Entry Approved",
                "attendee_name": ticket.holder_name or ticket.booking.name,
                "phone": ticket.booking.phone,
                "email": ticket.booking.email,
                "ticket_type": ticket.ticket_type.name if ticket.ticket_type else "General",
                "price": str(ticket.ticket_type.price) if ticket.ticket_type else "0.00",
                "booking_code": ticket.booking.booking_code,
                "ticket_code": ticket.ticket_code,
                "reference": ticket.reference,
                "checked_in_at": now,
                "gate_station": gate_station,
            },
            status=status.HTTP_200_OK,
        )


class GateStatsView(APIView):
    permission_classes = [AllowAny]
    # Busy gates share one venue IP, so the general rate limits are off here.
    # Wrong PINs are limited per event and IP in check_gate_authorization().
    throttle_classes = []

    def get(self, request, event_code, *args, **kwargs):
        try:
            event = Event.objects.get(event_code=event_code)
        except Event.DoesNotExist:
            return Response({"error": "Event not found"}, status=status.HTTP_404_NOT_FOUND)

        is_auth, _ = check_gate_authorization(request, event)
        if not is_auth:
            return Response({"error": "Unauthorized"}, status=status.HTTP_403_FORBIDDEN)

        # Tickets stats
        all_tickets = Ticket.objects.filter(
            booking__ticket_type__event=event,
            booking__payment_status="COMPLETED",
            is_void=False,
        )
        total_sold = all_tickets.count()
        total_checked_in = all_tickets.filter(is_used=True).count()
        remaining = total_sold - total_checked_in
        check_in_rate = round((total_checked_in / total_sold * 100), 1) if total_sold > 0 else 0.0

        # Breakdown by ticket tier
        tier_breakdown = []
        for tt in event.ticket_types.all():
            tt_tickets = all_tickets.filter(ticket_type=tt)
            tt_sold = tt_tickets.count()
            tt_checked = tt_tickets.filter(is_used=True).count()
            tier_breakdown.append(
                {
                    "ticket_type_code": tt.ticket_type_code,
                    "name": tt.name,
                    "price": str(tt.price),
                    "sold": tt_sold,
                    "checked_in": tt_checked,
                    "remaining": tt_sold - tt_checked,
                }
            )

        # Last 10 scan logs
        recent_logs = []
        for log in TicketScanLog.objects.filter(event_code=event_code).order_by("-created_at")[:10]:
            recent_logs.append(
                {
                    "status": log.status,
                    "scanned_code": log.scanned_code,
                    "gate_station": log.gate_station,
                    "gate_staff": log.gate_staff.name if log.gate_staff_id else None,
                    "created_at": log.created_at,
                    "attendee_name": log.ticket.booking.name if log.ticket and log.ticket.booking else None,
                    "ticket_type": log.ticket.ticket_type.name if log.ticket and log.ticket.ticket_type else None,
                }
            )

        organizer = is_organizer(request, event)
        return Response(
            {
                "event_name": event.name,
                "event_code": event.event_code,
                # Only the organizer sees the PIN; gate staff already know it.
                **({"gate_passcode": event.gate_passcode} if organizer else {}),
                "total_sold": total_sold,
                "total_checked_in": total_checked_in,
                "remaining": remaining,
                "check_in_rate_percent": check_in_rate,
                "tier_breakdown": tier_breakdown,
                "recent_logs": recent_logs,
                "signed_in_as": getattr(request.gate_staff, "name", None),
                "staff_breakdown": [
                    {"name": s.name, "checked_in": s.checked_in_tickets.count()}
                    for s in event.gate_staff.all()
                ]
                if organizer
                else [],
            },
            status=status.HTTP_200_OK,
        )


class GateAttendeeSearchView(APIView):
    permission_classes = [AllowAny]
    # Busy gates share one venue IP, so the general rate limits are off here.
    # Wrong PINs are limited per event and IP in check_gate_authorization().
    throttle_classes = []

    def get(self, request, event_code, *args, **kwargs):
        try:
            event = Event.objects.get(event_code=event_code)
        except Event.DoesNotExist:
            return Response({"error": "Event not found"}, status=status.HTTP_404_NOT_FOUND)

        is_auth, _ = check_gate_authorization(request, event)
        if not is_auth:
            return Response({"error": "Unauthorized"}, status=status.HTTP_403_FORBIDDEN)

        q = request.query_params.get("q", "").strip()
        tickets = Ticket.objects.filter(
            booking__ticket_type__event=event,
            booking__payment_status="COMPLETED",
        ).select_related("booking", "ticket_type")

        if q:
            from django.db.models import Q
            tickets = tickets.filter(
                Q(booking__name__icontains=q)
                | Q(booking__phone__icontains=q)
                | Q(booking__email__icontains=q)
                | Q(booking__booking_code__icontains=q)
                | Q(holder_name__icontains=q)
                | Q(holder_phone__icontains=q)
                | Q(ticket_code__icontains=q)
                | Q(reference__icontains=q)
            )

        organizer = is_organizer(request, event)
        results = []
        for t in tickets[:50]:
            results.append(
                {
                    "reference": t.reference,
                    "ticket_code": t.ticket_code,
                    "is_used": t.is_used,
                    "used_at": t.used_at,
                    "gate_station": t.gate_station,
                    "attendee_name": t.holder_name or t.booking.name,
                    "phone": t.holder_phone or t.booking.phone,
                    "email": t.holder_email or t.booking.email,
                    "is_void": t.is_void,
                    "transferred": bool(t.transferred_at),
                    "ticket_type": t.ticket_type.name if t.ticket_type else "General",
                    "booking_code": t.booking.booking_code,
                    # M-Pesa receipts are for the organizer only, not gate staff.
                    "mpesa_receipt": (
                        t.booking.mpesa_receipt_number if organizer else None
                    ),
                }
            )

        return Response({"results": results, "count": len(results)}, status=status.HTTP_200_OK)


class GateManualCheckInView(APIView):
    permission_classes = [AllowAny]
    # Busy gates share one venue IP, so the general rate limits are off here.
    # Wrong PINs are limited per event and IP in check_gate_authorization().
    throttle_classes = []

    def post(self, request, event_code, *args, **kwargs):
        try:
            event = Event.objects.get(event_code=event_code)
        except Event.DoesNotExist:
            return Response({"error": "Event not found"}, status=status.HTTP_404_NOT_FOUND)

        is_auth, _ = check_gate_authorization(request, event)
        if not is_auth:
            return Response({"error": "Unauthorized"}, status=status.HTTP_403_FORBIDDEN)

        ticket_reference = request.data.get("ticket_reference")
        gate_station = request.data.get("gate_station", "Manual Desk")

        if not ticket_reference:
            return Response(
                {"error": "ticket_reference is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        ticket = Ticket.objects.select_related("booking", "ticket_type").filter(
            reference=ticket_reference,
            booking__ticket_type__event=event,
        ).first()

        if not ticket:
            return Response({"error": "Ticket not found"}, status=status.HTTP_404_NOT_FOUND)

        if ticket.is_used:
            return Response(
                {
                    "status": "ALREADY_USED",
                    "error": f"Ticket already used at {ticket.used_at} by {ticket.gate_station}",
                    "attendee_name": ticket.holder_name or ticket.booking.name,
                },
                status=status.HTTP_409_CONFLICT,
            )

        if ticket.booking.payment_status != "COMPLETED":
            return Response(
                {"status": "UNPAID", "error": "Ticket is unpaid."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if ticket.is_void:
            return Response(
                {"status": "VOID", "error": "This ticket was cancelled and can't be used."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        admitted, now = _admit(ticket, gate_station, request.user, getattr(request, "gate_staff", None))
        if not admitted:
            return Response(
                {"status": "ALREADY_USED", "error": "Ticket already used."},
                status=status.HTTP_409_CONFLICT,
            )

        TicketScanLog.objects.create(
            ticket=ticket,
            event_code=event_code,
            scanned_code=ticket.ticket_code,
            status="VALID",
            gate_station=gate_station,
            scanned_by=request.user if request.user.is_authenticated else None,
            gate_staff=getattr(request, "gate_staff", None),
            notes="Manual check-in by operator",
        )

        return Response(
            {
                "status": "VALID",
                "message": "Manual check-in successful",
                "attendee_name": ticket.holder_name or ticket.booking.name,
                "ticket_type": ticket.ticket_type.name if ticket.ticket_type else "General",
                "checked_in_at": now,
            },
            status=status.HTTP_200_OK,
        )
