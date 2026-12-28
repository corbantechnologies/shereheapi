from rest_framework import serializers

from bookings.models import Booking
from tickettypes.models import TicketType
from leads.models import Lead
from coupons.models import Coupon
from django.utils import timezone
from django.db import transaction
from django.conf import settings as dj_settings

from bookings.inventory import lock_inventory, seats_left
from notifications.phone import normalize_phone_e164


class BookingSerializer(serializers.ModelSerializer):
    ticket_type = serializers.SlugRelatedField(
        slug_field="ticket_type_code", queryset=TicketType.objects.all()
    )
    quantity = serializers.IntegerField(min_value=1, default=1)
    ticket_type_info = serializers.SerializerMethodField()
    coupon = serializers.SlugRelatedField(
        slug_field="code", queryset=Coupon.objects.all(), required=False
    )
    # TODO: Add tickets
    tickets = serializers.SerializerMethodField()
    refund = serializers.SerializerMethodField()
    # Code of the promo link the buyer arrived through (/e/<code>), if any.
    promo = serializers.CharField(write_only=True, required=False, allow_blank=True)
    is_free = serializers.SerializerMethodField()
    hold_expires_at = serializers.SerializerMethodField()
    is_hold_expired = serializers.BooleanField(read_only=True)

    class Meta:
        model = Booking
        fields = [
            "hold_expires_at",
            "is_hold_expired",
            "name",
            "email",
            "phone",
            "quantity",
            "amount",
            "status",
            "booking_code",
            "event",
            "payment_status",
            "payment_status_description",
            "payment_method",
            "confirmation_code",
            "payment_account",
            "currency",
            "payment_date",
            "mpesa_receipt_number",
            "mpesa_phone_number",
            "ticket_type",
            "created_at",
            "updated_at",
            "reference",
            "tickets",
            "ticket_type_info",
            "coupon",
            "marketing_opt_in",
            "requires_review",
            "promo",
            "is_free",
            "refund",
        ]
        # Everything about money and status is set by the server, never by the buyer.
        read_only_fields = [
            "amount",
            "status",
            "booking_code",
            "event",
            "payment_status",
            "payment_status_description",
            "payment_method",
            "confirmation_code",
            "payment_account",
            "currency",
            "payment_date",
            "mpesa_receipt_number",
            "mpesa_phone_number",
            "requires_review",
        ]

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        request = self.context.get("request")

        is_manager = False
        if request and request.user and request.user.is_authenticated:
            if request.user.is_superuser or (
                hasattr(request.user, "is_event_manager")
                and request.user.is_event_manager
                and instance.ticket_type.event.manager_id == request.user.pk
            ):
                is_manager = True

        if not is_manager:
            representation.pop("requires_review", None)
            sensitive_fields = [
                "payment_account",
                "mpesa_receipt_number",
                "mpesa_phone_number",
                "payment_method",
                "payment_date",
                "payment_status_description",
            ]
            for field in sensitive_fields:
                representation.pop(field, None)

        return representation

    def get_ticket_type_info(self, obj):
        return {
            "ticket_type_code": obj.ticket_type.ticket_type_code,
            "name": obj.ticket_type.name,
            "price": obj.ticket_type.price,
            "group_size": obj.ticket_type.group_size,
        }

    def get_tickets(self, obj):
        from tickets.serializers import tickets_for_booking_page

        return tickets_for_booking_page(obj, self.context)

    def get_hold_expires_at(self, obj):
        """When an unpaid booking lets go of its seats (None once it is paid or cancelled)."""
        if obj.status != "PENDING" or not obj.created_at:
            return None
        from datetime import timedelta

        from django.conf import settings

        return obj.created_at + timedelta(minutes=int(getattr(settings, "PAYMENT_TIMEOUT_MINUTES", 15)))

    def get_refund(self, obj):
        # Sorted in Python so a prefetched list is used without another query.
        r = max(obj.refund_requests.all(), key=lambda x: x.created_at, default=None)
        if not r:
            return None
        return {
            "reference": r.reference,
            "status": r.status,
            "amount": float(r.amount),
            "organizer_note": r.organizer_note,
            "created_at": r.created_at,
        }

    def get_is_free(self, obj):
        return obj.amount == 0

    def validate(self, attrs):
        ticket_type = attrs.get("ticket_type")
        quantity = attrs.get("quantity")

        status = ticket_type.status
        if status == "PAUSED":
            raise serializers.ValidationError(
                {
                    "ticket_type": "This ticket type is currently paused and not available for sale."
                }
            )
        elif status == "UPCOMING":
            raise serializers.ValidationError(
                {"ticket_type": "Sales for this ticket type have not started yet."}
            )
        elif status == "ENDED":
            raise serializers.ValidationError(
                {"ticket_type": "Sales for this ticket type have ended."}
            )
        elif status == "SOLD_OUT":
            raise serializers.ValidationError(
                {"ticket_type": "This ticket type is sold out."}
            )

        event = ticket_type.event
        if not event.is_published or event.is_closed:
            raise serializers.ValidationError(
                {"ticket_type": "This event is not open for bookings."}
            )

        if quantity > 50:
            raise serializers.ValidationError(
                {"quantity": "You can book at most 50 tickets at a time."}
            )
        if ticket_type.price == 0 and quantity > 10:
            raise serializers.ValidationError(
                {"quantity": "You can get at most 10 free tickets at a time."}
            )
        # Seat availability is checked again under a row lock in create().

        # Coupon Validation
        coupon = attrs.get("coupon")
        if coupon:
            # Coupon is already a model instance from SlugRelatedField validation
            if not coupon.is_active:
                raise serializers.ValidationError({"coupon": "Coupon is inactive"})

            if coupon.valid_from > timezone.now().date():
                raise serializers.ValidationError(
                    {"coupon": "Coupon is not yet active"}
                )

            if coupon.valid_to and coupon.valid_to < timezone.now().date():
                raise serializers.ValidationError({"coupon": "Coupon has expired"})

            if coupon.usage_limit > 0 and coupon.usage_count >= coupon.usage_limit:
                raise serializers.ValidationError(
                    {"coupon": "Coupon usage limit reached"}
                )

            # Check Event
            if coupon.event != ticket_type.event:
                raise serializers.ValidationError(
                    {"coupon": "Coupon is not valid for this event"}
                )

            # Check Ticket Type
            if (
                coupon.ticket_type.exists()
                and ticket_type not in coupon.ticket_type.all()
            ):
                raise serializers.ValidationError(
                    {"coupon": "Coupon is not valid for this ticket type"}
                )

            attrs["coupon"] = coupon

        return attrs

    def validate_phone(self, value):
        normalized = normalize_phone_e164(value)
        if not (len(normalized) == 12 and normalized.startswith(("2547", "2541"))):
            raise serializers.ValidationError(
                "Enter a Kenyan mobile number, e.g. 0712345678 or 254712345678."
            )
        return normalized

    def create(self, validated_data):
        promo_code = (validated_data.pop("promo", "") or "").strip()
        if promo_code:
            from events.models import PromoLink

            validated_data["promo_link"] = PromoLink.objects.filter(
                code=promo_code, is_active=True, event=validated_data["ticket_type"].event
            ).first()
        ticket_type = validated_data["ticket_type"]
        quantity = validated_data.get("quantity", 1)

        with transaction.atomic():
            # Lock the ticket type and event so concurrent buyers can't take the same seat.
            locked = lock_inventory(ticket_type)
            validated_data["ticket_type"] = locked
            left = seats_left(locked)
            if left is not None and quantity > left:
                raise serializers.ValidationError(
                    {
                        "ticket_type": f"Only {left} ticket(s) remaining. "
                        "Seats held by other buyers are released after "
                        f"{getattr(dj_settings, 'PAYMENT_TIMEOUT_MINUTES', 15)} minutes if unpaid."
                    }
                )
            # The PENDING booking holds its seats for PAYMENT_TIMEOUT_MINUTES.
            booking = Booking.objects.create(**validated_data)

        # Marketing leads only with the buyer's consent (Kenya Data Protection Act 2019).
        if booking.marketing_opt_in:
            Lead.objects.create(
                name=booking.name,
                email=booking.email,
                phone=booking.phone,
                message=f"Opted in while booking {booking.quantity} x {booking.ticket_type.name} for {booking.ticket_type.event.name}",
            )
        # Free tickets (price 0, or a 100% promo code) skip M-Pesa: confirmed and sent now.
        if booking.amount == 0:
            from bookings.payments import confirm_payment

            booking, _ = confirm_payment(
                booking.pk, amount_paid=0, method="Free", description="Free ticket"
            )
        return booking
