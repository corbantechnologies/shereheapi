"""
The tickets PDF: one A5 page per ticket, drawn with ReportLab so it looks the same
everywhere (the old download was a screenshot of the web page). Used by the
download link on the tickets page and attached to the confirmation email.
"""

from io import BytesIO

from django.conf import settings
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A5
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfgen import canvas

from notifications.emails import event_when, money

INK = HexColor("#1c1917")
SOFT = HexColor("#78716c")
FAINT = HexColor("#a8a29e")
LINE = HexColor("#e7e5e4")
PAGE = HexColor("#f5f5f4")
CORAL = HexColor("#e8553d")
GREEN = HexColor("#047857")
GREEN_BG = HexColor("#ecfdf5")


def printable_tickets(booking):
    """Tickets the buyer still holds: not cancelled and not sent to someone else."""
    return [t for t in booking.tickets.select_related("ticket_type").order_by("created_at") if not t.is_void and not t.transferred_at]


def _label(c, x, y, text):
    c.setFont("Helvetica", 7.5)
    c.setFillColor(SOFT)
    c.drawString(x, y, text.upper())


def _value(c, x, y, text, width, size=11, max_lines=2):
    c.setFont("Helvetica-Bold", size)
    c.setFillColor(INK)
    lines = simpleSplit(text or "-", "Helvetica-Bold", size, width)[:max_lines]
    for i, line in enumerate(lines):
        c.drawString(x, y - i * (size + 3), line)
    return len(lines)


def _spaced(c, x, y, text, font, size, spacing, centre=False):
    width = sum(c.stringWidth(ch, font, size) for ch in text) + spacing * (len(text) - 1)
    if centre:
        x -= width / 2
    c.setFont(font, size)
    for ch in text:
        c.drawString(x, y, ch)
        x += c.stringWidth(ch, font, size) + spacing


def _page(c, booking, ticket, index, total):
    event = booking.ticket_type.event
    w, h = A5
    m = 22
    left, right, top, bottom = m, w - m, h - m, m
    pad = 24
    inner = right - left - 2 * pad
    x0 = left + pad

    c.setFillColor(PAGE)
    c.rect(0, 0, w, h, stroke=0, fill=1)
    c.setFillColor(HexColor("#ffffff"))
    c.setStrokeColor(LINE)
    c.setLineWidth(0.8)
    c.roundRect(left, bottom, right - left, top - bottom, 14, stroke=1, fill=1)

    # Header: wordmark and status
    y = top - 38
    c.setFillColor(INK)
    c.setFont("Helvetica-Bold", 19)
    c.drawString(x0, y, "sherehe")
    c.setFillColor(CORAL)
    c.drawString(x0 + c.stringWidth("sherehe", "Helvetica-Bold", 19), y, ".")
    status = "USED" if ticket.is_used else "VALID"
    c.setFont("Helvetica-Bold", 7.5)
    sw = c.stringWidth(status, "Helvetica-Bold", 7.5) + 16
    c.setFillColor(HexColor("#fef2f2") if ticket.is_used else GREEN_BG)
    c.roundRect(right - pad - sw, y - 4, sw, 16, 8, stroke=0, fill=1)
    c.setFillColor(HexColor("#b91c1c") if ticket.is_used else GREEN)
    c.drawCentredString(right - pad - sw / 2, y + 1, status)

    # Event name
    y -= 40
    c.setFillColor(SOFT)
    c.setFont("Helvetica", 9)
    c.drawString(x0, y, f"{ticket.ticket_type.name}  ·  Ticket {index} of {total}")
    y -= 24
    c.setFillColor(INK)
    lines = simpleSplit(event.name, "Helvetica-Bold", 21, inner)[:3]
    c.setFont("Helvetica-Bold", 21)
    for line in lines:
        c.drawString(x0, y, line)
        y -= 25

    # Details
    y -= 8
    half = inner / 2
    _label(c, x0, y, "When")
    y -= 15
    used = _value(c, x0, y, event_when(event), inner)
    y -= used * 14 + 12
    _label(c, x0, y, "Where")
    y -= 15
    used = _value(c, x0, y, event.venue or "To be announced", inner)
    y -= used * 14 + 12
    _label(c, x0, y, "Name")
    _label(c, x0 + half, y, "Organiser")
    y -= 15
    _value(c, x0, y, ticket.holder_name or booking.name, half - 10, max_lines=1)
    _value(c, x0 + half, y, getattr(event.company, "name", "") or "-", half, max_lines=1)

    # Perforation with notches
    perf = y - 26
    c.setStrokeColor(HexColor("#d6d3d1"))
    c.setDash(4, 4)
    c.line(left + 16, perf, right - 16, perf)
    c.setDash()
    c.setFillColor(PAGE)
    c.setStrokeColor(LINE)
    for cx in (left, right):
        c.circle(cx, perf, 10, stroke=1, fill=1)
    c.setFillColor(PAGE)
    c.rect(left - 11, perf - 11, 10.6, 22, stroke=0, fill=1)
    c.rect(right + 0.4, perf - 11, 11, 22, stroke=0, fill=1)

    # QR code, fitted to the space left above the footer
    footer_top = bottom + 54
    space = perf - 18 - (footer_top + 46)
    size = max(120, min(200, space))
    qr_top = perf - 18
    c.drawImage(ImageReader(BytesIO(ticket.render_qr_png())), w / 2 - size / 2, qr_top - size, size, size)
    c.setFillColor(INK)
    _spaced(c, w / 2, qr_top - size - 16, ticket.ticket_code, "Courier-Bold", 13, 1.5, centre=True)
    c.setFillColor(SOFT)
    c.setFont("Helvetica", 8.5)
    c.drawCentredString(w / 2, qr_top - size - 31, "Show this code at the gate. It lets one person in, once.")

    # Footer
    c.setStrokeColor(LINE)
    c.line(left, footer_top, right, footer_top)
    c.setFillColor(SOFT)
    c.setFont("Helvetica", 7.5)
    c.drawString(x0, footer_top - 16, "BOOKING")
    c.setFillColor(INK)
    c.setFont("Courier", 8.5)
    c.drawString(x0, footer_top - 28, booking.reference)
    paid = "Free" if not booking.amount else money(booking.amount, booking.currency)
    if booking.mpesa_receipt_number:
        paid += f"  ·  M-Pesa {booking.mpesa_receipt_number}"
    c.setFillColor(SOFT)
    c.setFont("Helvetica", 7.5)
    c.drawRightString(right - pad, footer_top - 16, "PAID")
    c.setFillColor(INK)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawRightString(right - pad, footer_top - 28, paid)
    c.setFillColor(FAINT)
    c.setFont("Helvetica", 7)
    c.drawCentredString(w / 2, bottom + 10, f"sherehe.co.ke  ·  {settings.SUPPORT_EMAIL}")


def booking_tickets_pdf(booking, tickets=None):
    tickets = printable_tickets(booking) if tickets is None else tickets
    buffer = BytesIO()
    c = canvas.Canvas(buffer, pagesize=A5)
    event = booking.ticket_type.event
    c.setTitle(f"Tickets: {event.name}")
    c.setAuthor("Sherehe Tickets Kenya")
    for i, ticket in enumerate(tickets, 1):
        _page(c, booking, ticket, i, len(tickets))
        c.showPage()
    c.save()
    return buffer.getvalue()


def pdf_filename(booking):
    return f"sherehe-tickets-{booking.reference}.pdf"
