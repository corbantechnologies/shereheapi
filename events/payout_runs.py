"""
Automatic payouts (organizer terms): every Friday from noon, and whenever an event's
balance reaches AUTO_PAYOUT_THRESHOLD, the worker creates a payout request for the
event's balance. Organizers can still request a payout any time themselves.
Automatic requests go to Sherehe admins for approval like any other.
"""

import logging
from datetime import datetime, time
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)


def _organizer_ready(organizer):
    approved = organizer.is_verified_organizer or not getattr(settings, "REQUIRE_ORGANIZER_APPROVAL", True)
    return bool(approved and organizer.payout_phone and organizer.payout_phone_verified_at)


def create_automatic_payouts(now=None):
    from events.models import Event, PayoutRequest
    from events.settlement_views import calculate_event_settlement

    if not getattr(settings, "AUTO_PAYOUTS_ENABLED", False):
        return 0
    now = timezone.localtime(now or timezone.now())
    threshold = Decimal(str(getattr(settings, "AUTO_PAYOUT_THRESHOLD", 100000)))
    is_friday_run = now.weekday() == 4 and now.hour >= 12
    friday_start = timezone.make_aware(datetime.combine(now.date(), time.min), now.tzinfo)

    event_ids = (
        Event.objects.filter(
            ticket_types__bookings__payment_status="COMPLETED",
        )
        .values_list("pk", flat=True)
        .distinct()
    )
    created = 0
    for event_id in event_ids:
        with transaction.atomic():
            event = (
                Event.objects.select_for_update()
                .select_related("manager", "company")
                .filter(pk=event_id)
                .first()
            )
            if not event or not _organizer_ready(event.manager):
                continue
            balance = Decimal(str(calculate_event_settlement(event)["withdrawable_balance"]))
            if balance <= 0:
                continue
            reason = None
            if balance >= threshold:
                reason = f"Automatic payout: balance reached KES {threshold:,.0f}"
            elif is_friday_run and not PayoutRequest.objects.filter(
                event=event, is_automatic=True, created_at__gte=friday_start
            ).exists():
                reason = "Automatic weekly payout (Friday)"
            if not reason:
                continue
            PayoutRequest.objects.create(
                event=event,
                company=event.company,
                requested_by=None,
                amount_requested=balance,
                platform_fee_deducted=Decimal("0.00"),
                net_payout_amount=balance,
                payout_phone=event.manager.payout_phone,
                status="PENDING",
                notes=reason,
                is_automatic=True,
            )
            created += 1
            logger.info("[PAYOUT] %s for %s: KES %s", reason, event.event_code, balance)
    return created
