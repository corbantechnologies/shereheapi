"""
Ticket delivery: WhatsApp (approved template) -> SMS -> email, all through LJK
except email (Resend). Every booking gets one TicketDelivery outbox row.
"""

import logging
import threading
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from notifications import ljk
from notifications.models import TicketDelivery
from notifications.phone import normalize_phone_e164

logger = logging.getLogger(__name__)


def ticket_pass_url(booking):
    event = booking.ticket_type.event
    return f"{settings.SITE_URL}/events/{event.event_code}/{booking.reference}/tickets"


def queue_ticket_delivery(booking, send_now=True):
    """
    Create the outbox row (once per booking) and, after the current transaction
    commits, try to send straight away in a background thread. Anything that fails is
    retried by the worker (`python manage.py run_worker`).
    """
    delivery, _ = TicketDelivery.objects.get_or_create(
        booking=booking, defaults={"next_attempt_at": timezone.now()}
    )
    if send_now:
        delivery_id = delivery.pk
        transaction.on_commit(
            lambda: threading.Thread(
                target=_safe_process, args=(delivery_id,), daemon=True
            ).start()
        )
    return delivery


def _safe_process(delivery_id):
    from django.db import close_old_connections

    try:
        process_delivery(delivery_id)
    except Exception:  # never crash the thread silently
        logger.exception("[DELIVERY] Unexpected error for delivery %s", delivery_id)
    finally:
        close_old_connections()


def _backoff(attempts):
    # 1, 5, 15, 60, 180 minutes ...
    steps = [1, 5, 15, 60, 180, 360]
    return timedelta(minutes=steps[min(attempts - 1, len(steps) - 1)])


def process_delivery(delivery_id):
    """Send one booking's tickets. Safe to call repeatedly (locks the row)."""
    with transaction.atomic():
        delivery = (
            TicketDelivery.objects.select_for_update(skip_locked=True)
            .select_related("booking", "booking__ticket_type", "booking__ticket_type__event")
            .filter(pk=delivery_id, status="PENDING")
            .first()
        )
        if delivery is None:
            return None
        _attempt(delivery)
        delivery.save()
        return delivery


def _attempt(delivery):
    booking = delivery.booking
    event = booking.ticket_type.event
    delivery.attempts += 1
    attempt = delivery.attempts
    errors = []
    phone = normalize_phone_e164(booking.phone or booking.mpesa_phone_number)
    url = ticket_pass_url(booking)
    tier = booking.ticket_type.name
    date_str = event.start_date.strftime("%a %d %b %Y") if event.start_date else "See ticket"
    venue = event.venue or "See ticket"

    phone_sent = delivery.whatsapp_status == "SENT" or delivery.sms_status == "SENT"
    # Kept short: one SMS is 160 characters, and the link alone takes about 70.
    sms = f"{booking.name}, your {booking.quantity} x {tier} ticket(s) for {event.name}, {date_str}: {url}"
    retryable = False

    # 1. WhatsApp through an approved template. Meta rejects business-initiated
    #    free text, so without a template we go straight to SMS.
    template = getattr(settings, "LJK_TICKET_TEMPLATE_NAME", "")
    if phone and not phone_sent:
        if template:
            res = ljk.send_message(
                channel="WHATSAPP",
                recipient=phone,
                reference_id=f"TKT-WA-{booking.reference}",
                idempotency_key=f"sherehe-TKT-WA-{booking.reference}-{attempt}",
                template_name=template,
                language_code=getattr(settings, "LJK_TICKET_TEMPLATE_LANGUAGE", ""),
                # Template body: {{1}} name, {{2}} quantity x tier, {{3}} event,
                # {{4}} date, {{5}} venue, {{6}} ticket link
                template_variables=[
                    booking.name,
                    f"{booking.quantity} x {tier}",
                    event.name,
                    date_str,
                    venue,
                    url,
                ],
                # LJK sends this by SMS if the WhatsApp message fails, now or later.
                fallback_text=sms,
            )
            delivery.whatsapp_status = "SENT" if res.ok else "FAILED"
            if res.ok:
                phone_sent = True
            else:
                errors.append(f"WhatsApp: {res.error}")
                if res.sms_fallback_status and res.sms_fallback_status != "FAILED":
                    # LJK already sent the SMS; don't send a second one.
                    delivery.sms_status = "SENT"
                    phone_sent = True
                else:
                    retryable = retryable or res.retryable
        else:
            delivery.whatsapp_status = "SKIPPED"

    # 2. SMS fallback
    if phone and not phone_sent:
        res = ljk.send_message(
            channel="SMS",
            recipient=phone,
            reference_id=f"TKT-SMS-{booking.reference}",
            idempotency_key=f"sherehe-TKT-SMS-{booking.reference}-{attempt}",
            message=sms,
        )
        delivery.sms_status = "SENT" if res.ok else "FAILED"
        if res.ok:
            phone_sent = True
        else:
            errors.append(f"SMS: {res.error}")
            retryable = retryable or res.retryable

    # 3. Email (always when the buyer gave one; it carries the QR codes)
    email_sent = delivery.email_status == "SENT"
    if booking.email and not email_sent:
        from bookings.utils import send_booking_confirmation_email

        response = send_booking_confirmation_email(booking.email, booking)
        email_sent = bool(response)
        delivery.email_status = "SENT" if email_sent else "FAILED"
        if not email_sent:
            errors.append("Email: Resend did not accept the message")
            retryable = True
    elif not booking.email:
        delivery.email_status = "SKIPPED"

    delivery.last_error = "\n".join(errors)
    max_attempts = int(getattr(settings, "NOTIFICATION_MAX_ATTEMPTS", 5))
    if phone_sent or (not phone and email_sent):
        # The buyer has their tickets on their phone (or by email if no phone).
        # A failed complementary email is retried while attempts remain.
        if booking.email and not email_sent and attempt < max_attempts:
            delivery.next_attempt_at = timezone.now() + _backoff(attempt)
        else:
            delivery.status = "SENT"
            delivery.sent_at = timezone.now()
            delivery.next_attempt_at = None
    elif email_sent and not retryable:
        # Phone channels failed for good (e.g. template rejected); email got through.
        delivery.status = "SENT"
        delivery.sent_at = timezone.now()
        delivery.next_attempt_at = None
    elif attempt >= max_attempts:
        delivery.status = "FAILED"
        delivery.next_attempt_at = None
        logger.error(
            "[DELIVERY] Giving up on booking %s after %s attempts: %s",
            booking.booking_code,
            attempt,
            delivery.last_error,
        )
    else:
        delivery.next_attempt_at = timezone.now() + _backoff(attempt)
    logger.info(
        "[DELIVERY] booking=%s attempt=%s wa=%s sms=%s email=%s status=%s",
        booking.booking_code,
        attempt,
        delivery.whatsapp_status,
        delivery.sms_status,
        delivery.email_status,
        delivery.status,
    )


def process_due_deliveries(limit=50):
    ids = list(
        TicketDelivery.objects.filter(
            status="PENDING", next_attempt_at__lte=timezone.now()
        )
        .order_by("next_attempt_at")
        .values_list("pk", flat=True)[:limit]
    )
    for pk in ids:
        process_delivery(pk)
    return len(ids)


def send_otp_sms(phone, code, purpose_ref):
    """Send a one-time code by SMS through LJK. Returns SendResult."""
    return ljk.send_message(
        channel="SMS",
        recipient=normalize_phone_e164(phone),
        reference_id=f"OTP-{purpose_ref}",
        idempotency_key=f"sherehe-OTP-{purpose_ref}",
        message=f"Your Sherehe payout verification code is {code}. It expires in 10 minutes. "
        "Do not share it with anyone.",
    )
