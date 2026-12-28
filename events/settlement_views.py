import logging
from decimal import Decimal
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import DecimalField, ExpressionWrapper, F, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import IsAuthenticated

from events.models import Event, PayoutRequest
from events.fees import fee_percent_for
from bookings.models import Booking

logger = logging.getLogger(__name__)


def calculate_event_settlement(event):
    """
    Calculates gross sales, platform fee, disbursed payouts, and net withdrawable balance.
    """
    # Approved refunds are owed back to the buyer, so they leave the organizer's balance
    # straight away (refunded bookings are REVERSED and drop out on their own).
    completed_bookings = Booking.objects.filter(
        ticket_type__event=event, payment_status="COMPLETED", requires_review=False
    ).exclude(refund_requests__status="APPROVED")

    totals = completed_bookings.aggregate(tickets=Sum("quantity"), gross=Sum("amount"))
    total_tickets_sold = totals["tickets"] or 0
    gross_sales = totals["gross"] or Decimal("0.00")

    platform_fee_percent = (
        Decimal(str(event.platform_fee_percent))
        if event.platform_fee_percent is not None
        else fee_percent_for(event.manager)
    )
    platform_fee_amount = (gross_sales * platform_fee_percent) / Decimal("100.00")
    net_event_revenue = gross_sales - platform_fee_amount

    all_payouts = PayoutRequest.objects.filter(event=event).order_by("-created_at")

    disbursed_amount = all_payouts.filter(status__in=["APPROVED", "DISBURSED"]).aggregate(
        t=Sum("amount_requested")
    )["t"] or Decimal("0.00")
    pending_amount = all_payouts.filter(status="PENDING").aggregate(
        t=Sum("amount_requested")
    )["t"] or Decimal("0.00")

    withdrawable_balance = max(
        Decimal("0.00"), net_event_revenue - disbursed_amount - pending_amount
    )

    # 14-day sales velocity timeline for charts
    today = timezone.localdate()
    start = today - timedelta(days=13)
    per_day = {
        row["day"]: row
        for row in completed_bookings.filter(created_at__date__gte=start)
        .annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(revenue=Sum("amount"), tickets=Sum("quantity"))
    }
    sales_velocity = []
    for i in range(13, -1, -1):
        day = today - timedelta(days=i)
        row = per_day.get(day) or {}
        sales_velocity.append(
            {
                "date": day.strftime("%b %d"),
                "revenue": float(row.get("revenue") or 0),
                "tickets": row.get("tickets") or 0,
            }
        )

    payouts_serialized = [
        {
            "reference": p.reference,
            "amount_requested": float(p.amount_requested),
            "platform_fee_deducted": float(p.platform_fee_deducted),
            "net_payout_amount": float(p.net_payout_amount),
            "payout_phone": p.payout_phone,
            "status": p.status,
            "mpesa_transaction_id": p.mpesa_transaction_id,
            "notes": p.notes,
            "is_automatic": p.is_automatic,
            "created_at": p.created_at.isoformat(),
            "disbursed_at": p.disbursed_at.isoformat() if p.disbursed_at else None,
        }
        for p in all_payouts[:10]
    ]

    return {
        "event_code": event.event_code,
        "event_name": event.name,
        "gate_passcode": event.gate_passcode,
        "total_tickets_sold": total_tickets_sold,
        "gross_sales": float(gross_sales),
        "platform_fee_percent": float(platform_fee_percent),
        "platform_fee_amount": float(platform_fee_amount),
        "net_event_revenue": float(net_event_revenue),
        "disbursed_amount": float(disbursed_amount),
        "pending_amount": float(pending_amount),
        "withdrawable_balance": float(withdrawable_balance),
        "sales_velocity": sales_velocity,
        "recent_payouts": payouts_serialized,
    }


class EventSettlementView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, event_code, *args, **kwargs):
        try:
            event = Event.objects.get(event_code=event_code)
        except Event.DoesNotExist:
            return Response(
                {"error": "Event not found"}, status=status.HTTP_404_NOT_FOUND
            )

        if not (request.user.is_superuser or event.manager == request.user):
            return Response(
                {"error": "You do not have permission to view settlement details."},
                status=status.HTTP_403_FORBIDDEN,
            )

        data = calculate_event_settlement(event)
        organizer = event.manager
        data["payout_phone"] = (
            organizer.payout_phone if organizer.payout_phone_verified_at else None
        )
        data["organizer_verified"] = bool(
            organizer.is_verified_organizer
            or not getattr(settings, "REQUIRE_ORGANIZER_APPROVAL", True)
        )
        return Response(data, status=status.HTTP_200_OK)


class EventPayoutRequestView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, event_code, *args, **kwargs):
        try:
            event = Event.objects.get(event_code=event_code)
        except Event.DoesNotExist:
            return Response(
                {"error": "Event not found"}, status=status.HTTP_404_NOT_FOUND
            )

        if not (request.user.is_superuser or event.manager == request.user):
            return Response(
                {"error": "You do not have permission to request payouts."},
                status=status.HTTP_403_FORBIDDEN,
            )

        organizer = event.manager
        if (
            getattr(settings, "REQUIRE_ORGANIZER_APPROVAL", True)
            and not organizer.is_verified_organizer
            and not request.user.is_superuser
        ):
            return Response(
                {"error": "Your organizer account must be approved by Sherehe before you can request payouts."},
                status=status.HTTP_403_FORBIDDEN,
            )
        # Payouts only go to the organizer's payout number, confirmed by a WhatsApp code.
        payout_phone = organizer.payout_phone
        if not payout_phone or not organizer.payout_phone_verified_at:
            return Response(
                {
                    "error": "Add and confirm your M-Pesa payout number first.",
                    "code": "payout_phone_unverified",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        amount_raw = request.data.get("amount")
        if not amount_raw:
            return Response(
                {"error": "Amount is required."}, status=status.HTTP_400_BAD_REQUEST
            )

        try:
            requested_amount = Decimal(str(amount_raw))
        except Exception:
            return Response(
                {"error": "Invalid amount format."}, status=status.HTTP_400_BAD_REQUEST
            )

        if requested_amount <= 0:
            return Response(
                {"error": "Requested amount must be greater than zero."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            # Lock the event so two payout requests can't both spend the same balance.
            Event.objects.select_for_update().filter(pk=event.pk).first()
            settlement = calculate_event_settlement(event)
            withdrawable = Decimal(str(settlement["withdrawable_balance"]))

            if requested_amount > withdrawable:
                return Response(
                    {
                        "error": f"Requested amount (KES {requested_amount:,.2f}) exceeds available withdrawable balance (KES {withdrawable:,.2f})."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            payout = PayoutRequest.objects.create(
                event=event,
                company=event.company,
                requested_by=request.user,
                amount_requested=requested_amount,
                platform_fee_deducted=Decimal("0.00"),
                net_payout_amount=requested_amount,
                payout_phone=payout_phone,
                status="PENDING",
                notes=str(request.data.get("notes", ""))[:1000],
            )

        logger.info(
            f"[PAYOUT REQUEST] Organizer {request.user.email} requested KES {requested_amount} for event {event.name} ({event.event_code})"
        )

        return Response(
            {
                "success": True,
                "message": f"Payout request of KES {requested_amount:,.2f} submitted for review.",
                "payout": {
                    "reference": payout.reference,
                    "amount_requested": float(payout.amount_requested),
                    "status": payout.status,
                    "payout_phone": payout.payout_phone,
                    "created_at": payout.created_at.isoformat(),
                },
                "updated_balance": float(withdrawable - requested_amount),
            },
            status=status.HTTP_201_CREATED,
        )


class PlatformAdminStatsView(APIView):
    """
    Platform-wide telemetry and overview for system superadmins.
    Endpoint: GET /api/v1/events/platform-stats/
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        if not (request.user.is_superuser or request.user.is_staff):
            return Response(
                {"error": "Admin credentials required."},
                status=status.HTTP_403_FORBIDDEN,
            )

        total_events = Event.objects.count()
        published_events = Event.objects.filter(is_published=True).count()
        closed_events = Event.objects.filter(is_closed=True).count()

        completed_bookings = Booking.objects.filter(
            payment_status="COMPLETED", requires_review=False
        )
        totals = completed_bookings.aggregate(
            tickets=Sum("quantity"),
            gross=Sum("amount"),
            # Each event's own fee rate (10%, or 5% for premium organizers).
            fees=Sum(
                ExpressionWrapper(
                    F("amount") * F("ticket_type__event__platform_fee_percent") / 100,
                    output_field=DecimalField(max_digits=14, decimal_places=4),
                )
            ),
        )
        total_tickets_sold = totals["tickets"] or 0
        total_gross_revenue = totals["gross"] or Decimal("0.00")
        platform_fee_earned = totals["fees"] or Decimal("0.00")

        all_payouts = PayoutRequest.objects.select_related(
            "event", "company", "requested_by"
        ).order_by("-created_at")
        disbursed_payouts = all_payouts.filter(status__in=["DISBURSED", "APPROVED"]).aggregate(
            t=Sum("amount_requested")
        )["t"] or Decimal("0.00")
        pending_payouts = all_payouts.filter(status="PENDING").aggregate(
            t=Sum("amount_requested")
        )["t"] or Decimal("0.00")
        needs_review = Booking.objects.filter(requires_review=True).count()

        recent_payouts_data = [
            {
                "reference": p.reference,
                "event_name": p.event.name,
                "company_name": p.company.name if p.company else "N/A",
                "requested_by": p.requested_by.email if p.requested_by else "N/A",
                "amount_requested": float(p.amount_requested),
                "net_payout_amount": float(p.net_payout_amount),
                "payout_phone": p.payout_phone,
                "status": p.status,
                "mpesa_transaction_id": p.mpesa_transaction_id,
                "notes": p.notes,
                "is_automatic": p.is_automatic,
                "created_at": p.created_at.isoformat(),
                "disbursed_at": p.disbursed_at.isoformat() if p.disbursed_at else None,
            }
            for p in all_payouts[:20]
        ]

        return Response(
            {
                "total_events": total_events,
                "published_events": published_events,
                "closed_events": closed_events,
                "total_tickets_sold": total_tickets_sold,
                "total_gross_revenue": float(total_gross_revenue),
                "platform_fee_earned": float(platform_fee_earned),
                "disbursed_payouts": float(disbursed_payouts),
                "pending_payouts": float(pending_payouts),
                "pending_payouts_count": all_payouts.filter(status="PENDING").count(),
                "bookings_needing_review": needs_review,
                "recent_payouts": recent_payouts_data,
                "setup_warnings": _setup_warnings(),
            },
            status=status.HTTP_200_OK,
        )


class AdminPayoutActionView(APIView):
    """
    Endpoint for admins to approve, disburse, or reject organizer payout requests.
    Endpoint: PATCH /api/v1/events/payouts/<str:reference>/
    """
    permission_classes = [IsAuthenticated]

    def patch(self, request, reference, *args, **kwargs):
        if not (request.user.is_superuser or request.user.is_staff):
            return Response(
                {"error": "Admin credentials required."},
                status=status.HTTP_403_FORBIDDEN,
            )

        try:
            payout = PayoutRequest.objects.get(reference=reference)
        except PayoutRequest.DoesNotExist:
            return Response(
                {"error": "Payout request not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        action = (request.data.get("action") or "").upper().strip()
        mpesa_code = (request.data.get("mpesa_transaction_id") or "").strip()
        admin_notes = (request.data.get("notes") or "").strip()

        if action not in ["APPROVE", "DISBURSE", "REJECT"]:
            return Response(
                {"error": "Invalid action. Choose APPROVE, DISBURSE, or REJECT."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        new_status = {"APPROVE": "APPROVED", "DISBURSE": "DISBURSED", "REJECT": "REJECTED"}[action]
        if not payout.can_transition_to(new_status):
            return Response(
                {"error": f"A {payout.status} payout can't be changed to {new_status}."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if action == "DISBURSE" and not mpesa_code:
            return Response(
                {"error": "Enter the M-Pesa transaction code of the disbursement."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if action == "DISBURSE":
            payout.status = "DISBURSED"
            payout.disbursed_at = timezone.now()
            if mpesa_code:
                payout.mpesa_transaction_id = mpesa_code
        elif action == "APPROVE":
            payout.status = "APPROVED"
        elif action == "REJECT":
            payout.status = "REJECTED"

        if admin_notes:
            payout.notes = f"{payout.notes or ''}\nAdmin: {admin_notes}".strip()

        payout.save()

        return Response(
            {
                "success": True,
                "message": f"Payout request marked as {payout.status}.",
                "payout": {
                    "reference": payout.reference,
                    "status": payout.status,
                    "mpesa_transaction_id": payout.mpesa_transaction_id,
                    "disbursed_at": payout.disbursed_at.isoformat() if payout.disbursed_at else None,
                },
            },
            status=status.HTTP_200_OK,
        )


def _setup_warnings():
    """Server settings that are missing, in plain words, for the admin overview."""
    from django.conf import settings as conf

    from mpesa import daraja

    warnings = []
    missing = daraja.missing_settings()
    if missing:
        warnings.append(
            "M-Pesa payments are off: buyers see \"Payments are temporarily unavailable\". "
            f"Set {', '.join(missing)} on the API service in Railway."
        )
    if not conf.BUCKET and conf.CLOUDINARY_NAME:
        warnings.append(
            "Old Cloudinary images are waiting for a storage bucket: they keep showing from Cloudinary and are "
            "copied over once the bucket variables are set. Keep CLOUDINARY_NAME until then."
        )
    if not conf.BUCKET:
        warnings.append(
            "No storage bucket: uploaded images are kept on the server's disk and are lost on each deploy. "
            "Add a Railway bucket and its BUCKET, ENDPOINT, REGION, ACCESS_KEY_ID and SECRET_ACCESS_KEY variables."
        )
    if not conf.REDIS_URL:
        warnings.append("No Redis: add a Railway Redis service and set REDIS_URL on web and worker for shared limits and faster pages.")
    return warnings

