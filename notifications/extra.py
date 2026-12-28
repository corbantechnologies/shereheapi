"""
Messages added in Dec 2026: waitlist alerts, day-before reminders, ticket transfers
and refund updates. WhatsApp goes through LJK when the template is set; email (Resend)
is always tried when there is an address. Sherehe sends no SMS.
"""

import html
import logging
from datetime import timedelta

import resend
from django.conf import settings
from django.utils import timezone

from notifications import ljk
from notifications.phone import normalize_phone_e164

logger = logging.getLogger(__name__)

FROM = "Sherehe Tickets Kenya <noreply@sherehe.co.ke>"


def send_email(to, subject, heading, paragraphs, button_text="", button_url=""):
    """A plain, branded email. Returns True if Resend accepted it."""
    if not to:
        return False
    body = "".join(f'<p style="margin:0 0 12px;color:#57534e;line-height:1.5">{html.escape(p)}</p>' for p in paragraphs)
    button = (
        f'<p style="margin:20px 0"><a href="{html.escape(button_url)}" '
        'style="background:#1c1917;color:#fff;padding:12px 18px;border-radius:6px;'
        f'text-decoration:none;font-weight:600">{html.escape(button_text)}</a></p>'
        if button_url
        else ""
    )
    page = (
        '<div style="font-family:Inter,Arial,sans-serif;max-width:520px;margin:0 auto;padding:24px">'
        '<p style="font-size:22px;font-weight:700;color:#1c1917;margin:0 0 24px">sherehe<span style="color:#e8553d">.</span></p>'
        f'<h1 style="font-size:20px;color:#1c1917;margin:0 0 12px">{html.escape(heading)}</h1>'
        f"{body}{button}"
        f'<p style="margin-top:32px;font-size:12px;color:#a8a29e">Questions? {html.escape(settings.SUPPORT_EMAIL)}</p>'
        "</div>"
    )
    try:
        resend.api_key = getattr(settings, "RESEND_API_KEY", "")
        return bool(resend.Emails.send({"from": FROM, "to": [to], "subject": subject, "html": page}))
    except Exception:
        logger.exception("[EMAIL] %s to %s failed", subject, to)
        return False


def _whatsapp(template_setting, phone, ref, variables):
    template = getattr(settings, template_setting, "")
    phone = normalize_phone_e164(phone or "")
    if not (template and phone):
        return "SKIPPED"
    res = ljk.send_whatsapp_template(
        recipient=phone,
        reference_id=ref,
        idempotency_key=f"sherehe-{ref}",
        template_name=template,
        language_code=getattr(settings, "LJK_EXTRA_TEMPLATE_LANGUAGE", "en"),
        template_variables=variables,
    )
    return "SENT" if res.ok else "FAILED"


def _when(event):
    text = event.start_date.strftime("%a %d %b %Y") if event.start_date else "See ticket"
    if event.start_time:
        text += " " + event.start_time.strftime("%H:%M")
    return text


# ---- Waitlist -----------------------------------------------------------------------


def notify_waitlist_entry(entry):
    event = entry.event
    url = f"{settings.SITE_URL}/events/{event.event_code}"
    wa = _whatsapp(
        "LJK_WAITLIST_TEMPLATE_NAME",
        entry.phone,
        f"WAIT-{entry.reference}",
        [entry.name, event.name, url],
    )
    mail = send_email(
        entry.email,
        f"Tickets are back for {event.name}",
        "Tickets are available again",
        [
            f"Hi {entry.name}, you asked us to tell you when tickets for {event.name} came back.",
            "They're on sale now. They may go quickly.",
        ],
        "Get tickets",
        url,
    )
    entry.notified_at = timezone.now()
    entry.notify_status = "SENT" if (wa == "SENT" or mail) else ("FAILED" if wa == "FAILED" else "NO_CHANNEL")
    entry.save(update_fields=["notified_at", "notify_status", "updated_at"])
    return entry.notify_status


def notify_waitlists():
    """Worker job: tell people waiting when their ticket type (or any type) is on sale again."""
    from events.models import WaitlistEntry

    sent = 0
    waiting = WaitlistEntry.objects.filter(
        notified_at__isnull=True, event__is_published=True, event__is_closed=False
    ).select_related("event", "ticket_type")[:200]
    for entry in waiting:
        if entry.ticket_type_id:
            on_sale = entry.ticket_type.status == "ON_SALE"
        else:
            on_sale = any(t.status == "ON_SALE" for t in entry.event.ticket_types.all())
        if on_sale:
            notify_waitlist_entry(entry)
            sent += 1
    return sent


# ---- Day-before reminders ----------------------------------------------------------------


def send_day_before_reminders():
    """
    Worker job: from 9 AM (Nairobi) the day before an event, send each paid booking one
    reminder with the venue, time and ticket link. Each booking gets at most one.
    """
    from bookings.models import Booking
    from events.models import EventReminder
    from notifications.service import ticket_pass_url

    now = timezone.localtime()
    if now.hour < 9:
        return 0
    tomorrow = now.date() + timedelta(days=1)
    bookings = (
        Booking.objects.filter(
            payment_status="COMPLETED",
            requires_review=False,
            ticket_type__event__start_date=tomorrow,
            ticket_type__event__is_closed=False,
            reminder__isnull=True,
        )
        .select_related("ticket_type", "ticket_type__event")[:200]
    )
    sent = 0
    for booking in bookings:
        reminder, created = EventReminder.objects.get_or_create(booking=booking)
        if not created:
            continue
        event = booking.ticket_type.event
        url = ticket_pass_url(booking)
        reminder.whatsapp_status = _whatsapp(
            "LJK_REMINDER_TEMPLATE_NAME",
            booking.phone,
            f"REM-{booking.reference}",
            [booking.name, event.name, _when(event), event.venue or "See ticket", url],
        )
        mailed = send_email(
            booking.email,
            f"Tomorrow: {event.name}",
            f"See you tomorrow at {event.name}",
            [
                f"Hi {booking.name}, this is a reminder that {event.name} is tomorrow, {_when(event)}.",
                f"Venue: {event.venue or 'see your ticket'}.",
                "Have your QR code ready at the gate. Each code lets one person in.",
            ],
            "Open my tickets",
            url,
        )
        reminder.email_status = "SENT" if mailed else ("SKIPPED" if not booking.email else "FAILED")
        reminder.save()
        sent += 1
    return sent


# ---- Ticket transfer ---------------------------------------------------------------------


def notify_ticket_transfer(ticket):
    """Send the new holder their ticket: same WhatsApp template as a purchase, plus email."""
    booking = ticket.booking
    event = booking.ticket_type.event
    url = f"{settings.SITE_URL}/tickets/{ticket.reference}"
    wa = _whatsapp(
        "LJK_TICKET_TEMPLATE_NAME",
        ticket.holder_phone,
        f"TRF-{ticket.reference}",
        [
            ticket.holder_name,
            f"1 x {booking.ticket_type.name}",
            event.name,
            event.start_date.strftime("%a %d %b %Y") if event.start_date else "See ticket",
            event.venue or "See ticket",
            url,
        ],
    )
    send_email(
        ticket.holder_email,
        f"Your ticket for {event.name}",
        f"{booking.name} sent you a ticket",
        [
            f"Hi {ticket.holder_name}, you have a ticket for {event.name}, {_when(event)}.",
            f"Venue: {event.venue or 'see your ticket'}.",
            "Show the QR code on your ticket page at the gate.",
        ],
        "Open my ticket",
        url,
    )
    return wa


# ---- Refunds ---------------------------------------------------------------------------


def notify_refund_update(refund):
    booking = refund.booking
    event = booking.ticket_type.event
    messages = {
        "PENDING": (
            "We've sent your refund request to the organizer",
            [f"Your request for a refund on {event.name} is with the organizer. We'll email you their answer."],
        ),
        "APPROVED": (
            "Your refund was approved",
            [
                f"The organizer of {event.name} approved your refund of KES {refund.amount:,.0f}.",
                "Your tickets for this booking no longer work. The money will be sent back to your M-Pesa number.",
            ],
        ),
        "DECLINED": (
            "Your refund request was declined",
            [f"The organizer of {event.name} declined your refund request. Your tickets still work."]
            + ([f"Their note: {refund.organizer_note}"] if refund.organizer_note else []),
        ),
        "REFUNDED": (
            "Your refund has been sent",
            [f"KES {refund.amount:,.0f} for {event.name} has been sent back to you by M-Pesa."]
            + ([f"M-Pesa reference: {refund.mpesa_reference}"] if refund.mpesa_reference else []),
        ),
    }
    heading, lines = messages[refund.status]
    return send_email(booking.email, heading, heading, lines)


def notify_organizer_refund_request(refund):
    booking = refund.booking
    event = booking.ticket_type.event
    company_email = event.company.email or event.manager.email
    return send_email(
        company_email,
        f"Refund request for {event.name}",
        "A buyer asked for a refund",
        [
            f"{booking.name} asked for a refund of KES {refund.amount:,.0f} on {event.name}.",
            f"Their reason: {refund.reason}",
            "Approve or decline it from Refunds in your Sherehe portal.",
        ],
        "Open refunds",
        f"{settings.SITE_URL}/organizer/refunds",
    )
