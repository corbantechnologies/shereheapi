from django.db import models


class TicketDelivery(models.Model):
    """
    Outbox row for sending a booking's tickets to the buyer. One row per booking.
    Sent right after payment and retried by `python manage.py run_worker` until it
    succeeds or NOTIFICATION_MAX_ATTEMPTS is reached, so a restart never loses a delivery.
    """

    STATUS_CHOICES = (
        ("PENDING", "Pending"),
        ("SENT", "Sent"),
        ("FAILED", "Failed"),
    )
    CHANNEL_STATUS = (
        ("", "Not tried"),
        ("SENT", "Sent"),
        ("FAILED", "Failed"),
        ("SKIPPED", "Skipped"),
    )

    booking = models.OneToOneField(
        "bookings.Booking", on_delete=models.CASCADE, related_name="ticket_delivery"
    )
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="PENDING")
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    whatsapp_status = models.CharField(max_length=10, choices=CHANNEL_STATUS, blank=True, default="")
    sms_status = models.CharField(max_length=10, choices=CHANNEL_STATUS, blank=True, default="")
    email_status = models.CharField(max_length=10, choices=CHANNEL_STATUS, blank=True, default="")
    last_error = models.TextField(blank=True, default="")
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Ticket delivery"
        verbose_name_plural = "Ticket deliveries"
        indexes = [models.Index(fields=["status", "next_attempt_at"])]

    def __str__(self):
        return f"{self.booking.booking_code} ({self.status})"
