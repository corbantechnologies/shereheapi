from django.db import models
from django.contrib.auth import get_user_model
from cloudinary.models import CloudinaryField
from django.core.validators import MinValueValidator, MaxValueValidator
from django.utils.text import slugify

from accounts.abstracts import UniversalIdModel, TimeStampedModel, ReferenceModel
from company.models import Company
from events.utils import generate_event_code

User = get_user_model()

# Unambiguous characters (no 0/O, 1/I/L) so gate staff can type the PIN.
GATE_PIN_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def generate_gate_passcode():
    import secrets

    return "SH-" + "".join(secrets.choice(GATE_PIN_ALPHABET) for _ in range(8))



class Event(UniversalIdModel, TimeStampedModel, ReferenceModel):
    manager = models.ForeignKey(User, on_delete=models.CASCADE, related_name="events")
    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, related_name="company_events"
    )
    name = models.CharField(max_length=255)
    description = models.TextField(
        blank=True, null=True, help_text="Short description of the event"
    )
    content = models.JSONField(
        blank=True, null=True, help_text="Long description of the event"
    )
    start_date = models.DateField()
    start_time = models.TimeField(blank=True, null=True)
    end_date = models.DateField(blank=True, null=True)
    end_time = models.TimeField(blank=True, null=True)
    venue = models.CharField(max_length=2000)
    capacity = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        help_text="Leave blank for unlimited capacity",
    )
    image = CloudinaryField(
        "event_image", help_text="Image of the event", blank=True, null=True
    )
    is_published = models.BooleanField(
        default=False, help_text="Is the event published?"
    )
    is_closed = models.BooleanField(default=False, help_text="Is the event closed?")
    identity = models.CharField(max_length=2000, unique=True, blank=True)
    event_code = models.CharField(
        max_length=2000, unique=True, default=generate_event_code, editable=False
    )
    refund_policy = models.JSONField(
        blank=True, null=True, help_text="Refund policy of the event"
    )
    category = models.CharField(
        max_length=100,
        default="Other",
        blank=True,
        db_index=True,
        help_text="One of events.catalog.CATEGORIES",
    )
    town = models.CharField(
        max_length=60,
        blank=True,
        default="",
        db_index=True,
        help_text="One of events.catalog.TOWNS (where the event happens)",
    )
    is_featured = models.BooleanField(
        default=False, help_text="Shown at the top of the home page. Set by Sherehe admins."
    )
    featured_rank = models.PositiveSmallIntegerField(
        default=0, help_text="Lower numbers show first among featured events."
    )
    gate_passcode = models.CharField(
        max_length=20,
        blank=True,
        null=True,
        help_text="PIN for gate staff to scan tickets without login",
    )
    platform_fee_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=10.00,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="Platform commission percentage: 10%, or 5% if the organizer is premium when the event is created. Set by Sherehe admins only.",
    )

    class Meta:
        verbose_name = "Event"
        verbose_name_plural = "Events"
        ordering = ["-created_at"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.identity:
            base_identity = slugify(self.name)
            identity = base_identity
            counter = 1
            while Event.objects.filter(identity=identity).exists():
                identity = f"{base_identity}-{counter}"
                counter += 1
            self.identity = identity

        if not self.gate_passcode:
            self.gate_passcode = generate_gate_passcode()

        super().save(*args, **kwargs)


class PayoutRequest(UniversalIdModel, TimeStampedModel, ReferenceModel):
    STATUS_CHOICES = (
        ("PENDING", "Pending"),
        ("APPROVED", "Approved"),
        ("DISBURSED", "Disbursed"),
        ("REJECTED", "Rejected"),
    )

    event = models.ForeignKey(
        Event, on_delete=models.CASCADE, related_name="payout_requests"
    )
    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, related_name="payout_requests"
    )
    requested_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="requested_payouts"
    )
    amount_requested = models.DecimalField(max_digits=12, decimal_places=2)
    platform_fee_deducted = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    net_payout_amount = models.DecimalField(max_digits=12, decimal_places=2)
    payout_phone = models.CharField(max_length=50)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="PENDING")
    mpesa_transaction_id = models.CharField(max_length=100, blank=True, null=True)
    notes = models.TextField(blank=True, null=True)
    disbursed_at = models.DateTimeField(blank=True, null=True)
    is_automatic = models.BooleanField(
        default=False, help_text="Created by the weekly / KES 100,000 payout run, not by the organizer."
    )

    class Meta:
        verbose_name = "Payout Request"
        verbose_name_plural = "Payout Requests"
        ordering = ["-created_at"]

    # Allowed status changes. DISBURSED and REJECTED are final.
    TRANSITIONS = {
        "PENDING": {"APPROVED", "REJECTED"},
        "APPROVED": {"DISBURSED", "REJECTED"},
        "DISBURSED": set(),
        "REJECTED": set(),
    }

    def can_transition_to(self, new_status):
        return new_status in self.TRANSITIONS.get(self.status, set())

    def __str__(self):
        return f"{self.event.name} - KES {self.net_payout_amount} ({self.status})"


class PromoLink(UniversalIdModel, TimeStampedModel, ReferenceModel):
    """
    A tracked link for one event (e.g. one per influencer or partner). Buyers who arrive
    through /e/<code> are counted, and bookings made after that carry the link, so the
    organizer can see which partner sold what.
    """

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="promo_links")
    name = models.CharField(max_length=120, help_text="Who the link is for, e.g. 'DJ Joe'")
    code = models.SlugField(max_length=40, unique=True)
    clicks = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name} ({self.code})"


class WaitlistEntry(UniversalIdModel, TimeStampedModel, ReferenceModel):
    """A buyer waiting for tickets to a sold-out event or ticket type."""

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="waitlist")
    ticket_type = models.ForeignKey(
        "tickettypes.TicketType",
        on_delete=models.CASCADE,
        related_name="waitlist",
        null=True,
        blank=True,
        help_text="Blank means any ticket type of the event.",
    )
    name = models.CharField(max_length=255)
    phone = models.CharField(max_length=25)
    email = models.EmailField(blank=True, null=True)
    notified_at = models.DateTimeField(null=True, blank=True)
    notify_status = models.CharField(max_length=20, blank=True, default="")

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["event", "ticket_type", "phone"], name="unique_waitlist_phone"
            )
        ]

    def __str__(self):
        return f"{self.name} waiting for {self.event.name}"


class GateStaff(UniversalIdModel, TimeStampedModel, ReferenceModel):
    """
    One person checking tickets at the gate, with their own PIN, so each check-in
    shows who let the person in. The event's shared gate PIN still works.
    """

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="gate_staff")
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=25, blank=True, default="")
    pin = models.CharField(max_length=20)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["event", "pin"], name="unique_gate_staff_pin")
        ]

    def __str__(self):
        return f"{self.name} ({self.event.name})"


class EventReminder(models.Model):
    """The day-before reminder for one booking. One row per booking, sent once."""

    booking = models.OneToOneField(
        "bookings.Booking", on_delete=models.CASCADE, related_name="reminder"
    )
    whatsapp_status = models.CharField(max_length=10, blank=True, default="")
    email_status = models.CharField(max_length=10, blank=True, default="")
    last_error = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Reminder for {self.booking_id}"


class PolicyTemplate(UniversalIdModel, TimeStampedModel, ReferenceModel):
    """
    An organizer's own saved cancellation and refund policy, reusable on any event of
    theirs. Sherehe's ready-made samples live in events/policy_templates.py, not here.
    """

    manager = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="policy_templates"
    )
    name = models.CharField(max_length=120)
    content = models.JSONField(help_text="Rich text (editor JSON), same shape as Event.refund_policy")

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["manager", "name"], name="unique_policy_template_name")
        ]

    def __str__(self):
        return self.name
