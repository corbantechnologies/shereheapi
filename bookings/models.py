from django.db import models
from django.core.validators import MinValueValidator


from bookings.utils import generate_booking_code
from accounts.abstracts import UniversalIdModel, TimeStampedModel, ReferenceModel
from tickettypes.models import TicketType
from coupons.models import Coupon


class Booking(UniversalIdModel, TimeStampedModel, ReferenceModel):
    STATUS_CHOICES = (
        ("PENDING", "Pending"),
        ("CONFIRMED", "Confirmed"),
        ("CANCELLED", "Cancelled"),
        ("EXPIRED", "Expired"),
    )
    PAYMENT_STATUS_CHOICES = (
        ("PENDING", "Pending"),
        ("COMPLETED", "Completed"),
        ("FAILED", "Failed"),
        ("REVERSED", "Reversed"),
    )

    ticket_type = models.ForeignKey(
        TicketType, on_delete=models.CASCADE, related_name="bookings"
    )
    coupon = models.ForeignKey(
        Coupon,
        on_delete=models.SET_NULL,
        related_name="bookings",
        blank=True,
        null=True,
    )
    promo_link = models.ForeignKey(
        "events.PromoLink",
        on_delete=models.SET_NULL,
        related_name="bookings",
        blank=True,
        null=True,
    )
    name = models.CharField(max_length=255)
    email = models.EmailField(blank=True, null=True)
    phone = models.CharField(max_length=25)
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)], default=1)
    amount = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="PENDING")
    booking_code = models.CharField(
        max_length=100, unique=True, default=generate_booking_code, editable=False
    )
    # event
    event = models.CharField(max_length=2550, blank=True, null=True)
    # payment
    checkout_request_id = models.CharField(max_length=2550, blank=True, null=True)
    callback_url = models.CharField(max_length=255, blank=True, null=True)
    payment_status = models.CharField(
        max_length=20, choices=PAYMENT_STATUS_CHOICES, default="PENDING"
    )
    payment_status_description = models.CharField(max_length=100, blank=True, null=True)
    payment_method = models.CharField(max_length=50, blank=True, null=True)
    confirmation_code = models.CharField(max_length=100, blank=True, null=True)
    payment_account = models.CharField(max_length=100, blank=True, null=True)
    currency = models.CharField(max_length=10, default="KES")
    payment_date = models.DateTimeField(blank=True, null=True)
    # Unique, so one M-Pesa receipt can never confirm two bookings.
    mpesa_receipt_number = models.CharField(
        max_length=100, blank=True, null=True, unique=True
    )
    # Whole-shilling amount sent in the STK push; the callback must match it.
    amount_charged = models.PositiveIntegerField(blank=True, null=True)
    # Amount M-Pesa reported as paid.
    amount_paid = models.DecimalField(
        max_digits=10, decimal_places=2, blank=True, null=True
    )
    stk_requested_at = models.DateTimeField(blank=True, null=True)
    # Set when a payment arrived but tickets could not be issued automatically
    # (amount mismatch, sold out after the hold expired, ...). Shown in Django admin.
    requires_review = models.BooleanField(default=False)
    review_reason = models.CharField(max_length=255, blank=True, null=True)
    # Buyer ticked "send me news about events" (Kenya Data Protection Act consent).
    marketing_opt_in = models.BooleanField(default=False)
    mpesa_phone_number = models.CharField(max_length=255, blank=True, null=True)
    # Redirect URL
    redirect_url = models.CharField(max_length=255, blank=True, null=True)

    class Meta:
        verbose_name = "Booking"
        verbose_name_plural = "Bookings"
        ordering = ["-created_at"]

    def calculate_amount(self):
        """Total for this booking at today's ticket price and coupon. Never below zero."""
        if self.coupon:
            unit_price = self.coupon.apply_discount(self.ticket_type)
        else:
            unit_price = self.ticket_type.price
        return max(0, unit_price * self.quantity)

    @property
    def is_hold_expired(self):
        from bookings.inventory import hold_cutoff

        return self.status == "PENDING" and self.created_at < hold_cutoff()

    def save(self, *args, **kwargs):
        # The price is fixed when the booking is created. Later saves (payment callbacks,
        # admin edits) never re-price a booking, even if the organizer changes the price.
        if self._state.adding:
            self.amount = self.calculate_amount()
            self.event = self.ticket_type.event.name
        super().save(*args, **kwargs)


class RefundRequest(UniversalIdModel, TimeStampedModel, ReferenceModel):
    """
    A buyer asks for their money back from the ticket page. The organizer approves or
    declines. Approving cancels the tickets; Sherehe then sends the money back by M-Pesa
    and marks the request refunded, which takes it out of the organizer's balance.
    """

    STATUS_CHOICES = (
        ("PENDING", "Waiting for the organizer"),
        ("APPROVED", "Approved, refund to be sent"),
        ("DECLINED", "Declined"),
        ("REFUNDED", "Refunded"),
    )

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="refund_requests")
    reason = models.TextField()
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="PENDING")
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    organizer_note = models.TextField(blank=True, default="")
    decided_at = models.DateTimeField(null=True, blank=True)
    refunded_at = models.DateTimeField(null=True, blank=True)
    mpesa_reference = models.CharField(max_length=100, blank=True, default="")

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Refund {self.booking.booking_code} ({self.status})"
