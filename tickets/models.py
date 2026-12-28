import hashlib
import hmac
from io import BytesIO

import qrcode
from django.db import models
from cloudinary.models import CloudinaryField
from django.conf import settings

from accounts.abstracts import UniversalIdModel, TimeStampedModel, ReferenceModel
from bookings.models import Booking
from tickettypes.models import TicketType
from tickets.utils import generate_ticket_code


class Ticket(UniversalIdModel, TimeStampedModel, ReferenceModel):
    booking = models.ForeignKey(
        Booking, on_delete=models.CASCADE, related_name="tickets"
    )
    ticket_type = models.ForeignKey(
        TicketType,
        on_delete=models.CASCADE,
        related_name="ticket_types",
        blank=True,
        null=True,
    )
    ticket_code = models.CharField(
        max_length=100, unique=True, default=generate_ticket_code, editable=False
    )
    # Legacy: QR images used to be uploaded to Cloudinary (and were all broken, see
    # qr_payload). QR codes are now generated on request at qr_code_url.
    qr_code = CloudinaryField("tickets_qr_code", blank=True, null=True)
    is_used = models.BooleanField(default=False)
    used_at = models.DateTimeField(null=True, blank=True)
    scanned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="scanned_tickets",
    )
    gate_station = models.CharField(max_length=100, default="Main Gate", blank=True)
    checked_in_by_staff = models.ForeignKey(
        "events.GateStaff",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="checked_in_tickets",
    )
    # Who holds the ticket now. Empty means the buyer on the booking.
    holder_name = models.CharField(max_length=255, blank=True, default="")
    holder_phone = models.CharField(max_length=25, blank=True, default="")
    holder_email = models.EmailField(blank=True, default="")
    transferred_at = models.DateTimeField(null=True, blank=True)
    # Cancelled tickets (approved refunds) can't be scanned in.
    is_void = models.BooleanField(default=False)

    class Meta:
        verbose_name = "Ticket"
        verbose_name_plural = "Tickets"
        ordering = ["-created_at"]

    def __str__(self):
        return (
            f"Ticket {self.ticket_code} for {self.booking.name} type {self.ticket_type}"
        )

    # ---- QR codes -------------------------------------------------------------
    # The QR code holds "SHT1.<ticket_code>.<signature>". The signature is an HMAC of
    # the ticket code with SECRET_KEY, so a QR code can't be forged from a ticket code
    # or reference someone has seen. Gate staff can still type the ticket code by hand.

    QR_PREFIX = "SHT1"

    @staticmethod
    def sign_code(ticket_code):
        key = (settings.SECRET_KEY + ":sherehe-ticket-qr").encode()
        return hmac.new(key, ticket_code.encode(), hashlib.sha256).hexdigest()[:16].upper()

    @property
    def qr_payload(self):
        return f"{self.QR_PREFIX}.{self.ticket_code}.{self.sign_code(self.ticket_code)}"

    @classmethod
    def parse_qr_payload(cls, raw):
        """
        Return (ticket_code, signed) for a scanned value. Signed QR payloads are verified;
        a bad signature returns (None, True). Plain values are returned as-is (manual entry).
        """
        value = str(raw or "").strip()
        if value.upper().startswith(cls.QR_PREFIX + "."):
            parts = value.split(".")
            if len(parts) != 3:
                return None, True
            code, sig = parts[1].upper(), parts[2].upper()
            if not hmac.compare_digest(cls.sign_code(code), sig):
                return None, True
            return code, True
        return value, False

    @property
    def qr_code_url(self):
        return f"{settings.BASE_URL.rstrip('/')}/api/v1/tickets/{self.reference}/qr.png"

    def render_qr_png(self):
        qr = qrcode.QRCode(version=None, box_size=10, border=4)
        qr.add_data(self.qr_payload)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        buffer = BytesIO()
        img.save(buffer, "PNG")
        return buffer.getvalue()


class TicketScanLog(UniversalIdModel, TimeStampedModel):
    STATUS_CHOICES = (
        ("VALID", "Valid Entry"),
        ("ALREADY_USED", "Already Used"),
        ("INVALID_EVENT", "Invalid Event"),
        ("NOT_FOUND", "Ticket Not Found"),
        ("UNPAID", "Unpaid Booking"),
        ("VOID", "Cancelled ticket"),
    )
    ticket = models.ForeignKey(
        Ticket,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="scan_logs",
    )
    event_code = models.CharField(max_length=255, blank=True, null=True)
    scanned_code = models.CharField(max_length=500)
    status = models.CharField(max_length=50, choices=STATUS_CHOICES)
    gate_station = models.CharField(max_length=100, default="Main Gate")
    scanned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ticket_scan_logs",
    )
    notes = models.TextField(blank=True, null=True)
    gate_staff = models.ForeignKey(
        "events.GateStaff",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="scan_logs",
    )

    class Meta:
        verbose_name = "Ticket Scan Log"
        verbose_name_plural = "Ticket Scan Logs"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.status} - {self.scanned_code} ({self.created_at})"


class TicketTransfer(UniversalIdModel, TimeStampedModel):
    """History of a ticket changing hands. The old QR code stops working at each transfer."""

    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="transfers")
    from_name = models.CharField(max_length=255)
    from_phone = models.CharField(max_length=25, blank=True, default="")
    to_name = models.CharField(max_length=255)
    to_phone = models.CharField(max_length=25)
    to_email = models.EmailField(blank=True, default="")
    old_ticket_code = models.CharField(max_length=100)

    class Meta:
        ordering = ["-created_at"]
