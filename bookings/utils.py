import logging
import secrets
from datetime import datetime

logger = logging.getLogger(__name__)

current_year = datetime.now().year


def generate_booking_code():
    year = current_year % 100
    return f"SPB{year}{secrets.token_hex(6).upper()}"


def send_booking_confirmation_email(email, booking):
    """The tickets email: QR codes in the message and the tickets PDF attached."""
    from notifications.emails import deliver, event_when, money, render
    from notifications.service import ticket_pass_url
    from tickets.pdf import booking_tickets_pdf, pdf_filename, printable_tickets

    try:
        event = booking.ticket_type.event
        tickets = printable_tickets(booking)
        tier = booking.ticket_type.name
        rows = [
            ("When", event_when(event)),
            ("Where", event.venue or "To be announced"),
            ("Tickets", f"{booking.quantity} x {tier}"),
            ("Paid", "Free" if not booking.amount else money(booking.amount, booking.currency)),
        ]
        attachments = []
        if tickets:
            try:
                attachments.append((pdf_filename(booking), booking_tickets_pdf(booking, tickets)))
            except Exception:
                logger.exception("Tickets PDF failed for %s; sending the email without it", booking.reference)
        subject = f"Your tickets for {event.name}"
        page = render(
            "email/booking_confirmation.html",
            subject,
            preheader=f"{event_when(event)} at {event.venue}. Show the QR code at the gate.",
            booking=booking,
            event=event,
            first_name=(booking.name or "there").split()[0],
            is_free=not booking.amount,
            rows=rows,
            tickets=[
                {
                    "type": t.ticket_type.name,
                    "holder": t.holder_name or booking.name,
                    "code": t.ticket_code,
                    "qr_url": t.qr_code_url,
                }
                for t in tickets
            ],
            tickets_url=ticket_pass_url(booking),
            has_pdf=bool(attachments),
        )
        response = deliver(email, subject, page, attachments)
        logger.info("Tickets email to %s: %s", email, response)
        return response
    except Exception as e:
        logger.error(f"Failed to send booking confirmation email: {str(e)}")
        return None
