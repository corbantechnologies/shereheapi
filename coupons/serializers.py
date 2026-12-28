from rest_framework import serializers
from rest_framework.validators import UniqueValidator

from coupons.models import Coupon
from events.models import Event
from tickettypes.models import TicketType


class TicketTypeSimpleSerializer(serializers.ModelSerializer):
    class Meta:
        model = TicketType
        fields = ["ticket_type_code", "name", "price"]


class CouponSerializer(serializers.ModelSerializer):
    manager = serializers.CharField(source="manager.username", read_only=True)
    event = serializers.SlugRelatedField(
        slug_field="event_code", queryset=Event.objects.all()
    )
    ticket_type = serializers.SlugRelatedField(
        slug_field="ticket_type_code",
        queryset=TicketType.objects.all(),
        many=True,
        required=False,
    )
    code = serializers.CharField(
        required=False,
        validators=[
            UniqueValidator(
                queryset=Coupon.objects.all(), message="Coupon code already exists."
            )
        ],
    )
    event_details = serializers.SerializerMethodField()
    ticket_type_details = TicketTypeSimpleSerializer(
        source="ticket_type", many=True, read_only=True
    )

    def get_event_details(self, obj):
        return {
            "company": obj.event.company.name,
            "event_code": obj.event.event_code,
            "name": obj.event.name,
            "start_date": obj.event.start_date,
            "end_date": obj.event.end_date,
        }

    def validate(self, attrs):
        event = attrs.get("event")
        ticket_types = attrs.get("ticket_type")
        valid_from = attrs.get("valid_from")
        valid_to = attrs.get("valid_to")

        # Organizers can only create coupons for their own events.
        request = self.context.get("request")
        user = getattr(request, "user", None)
        target_event = event or (self.instance.event if self.instance else None)
        if target_event is not None and user is not None and user.is_authenticated:
            if not (user.is_superuser or target_event.manager_id == user.pk):
                raise serializers.ValidationError(
                    {"event": "You can only create coupons for your own events."}
                )
        if self.instance is not None and event is not None and event != self.instance.event:
            raise serializers.ValidationError({"event": "A coupon can't be moved to another event."})

        # Discount limits
        discount_type = attrs.get(
            "discount_type", self.instance.discount_type if self.instance else "PERCENTAGE"
        )
        discount_value = attrs.get(
            "discount_value", self.instance.discount_value if self.instance else None
        )
        if discount_value is not None:
            if discount_value <= 0:
                raise serializers.ValidationError(
                    {"discount_value": "Discount must be greater than zero."}
                )
            if discount_type == "PERCENTAGE" and discount_value > 100:
                raise serializers.ValidationError(
                    {"discount_value": "A percentage discount can't be more than 100."}
                )

        # For updates, if fields are missing from the request, use the existing instance values
        if self.instance:
            if event is None:
                event = self.instance.event
            if ticket_types is None:
                # If ticket_type is not in the request, we should check against current ticket types
                ticket_types = self.instance.ticket_type.all()

        if ticket_types and event:
            for ticket_type in ticket_types:
                if ticket_type.event != event:
                    raise serializers.ValidationError(
                        f"Ticket type {ticket_type.name} does not belong to event {event.name}"
                    )

        # Default logic for dates during creation
        if not self.instance:
            if not valid_from:
                from django.utils import timezone

                attrs["valid_from"] = timezone.now().date()

            if not valid_to:
                if ticket_types:
                    # Match user's logic: use sales_end of a ticket type or event start_date
                    # Using first().sales_end from model logic
                    first_tt = ticket_types[0]
                    attrs["valid_to"] = getattr(first_tt, "sales_end", None) or event.start_date
                elif event:
                    attrs["valid_to"] = event.start_date

        return attrs


    # def validate(self, attrs):
    #     # Get the event we're working with:
    #     # - If provided in request → use it
    #     # - If not → use the current coupon's event (for PATCH)
    #     event = attrs.get("event")
    #     if event is None and self.instance is not None:
    #         event = self.instance.event

    #     ticket_types = attrs.get("ticket_type", [])

    #     if ticket_types and event is not None:
    #         for ticket_type in ticket_types:
    #             if ticket_type.event != event:
    #                 raise serializers.ValidationError(
    #                     f"Ticket type '{ticket_type.name}' does not belong to event '{event.name}'"
    #                 )
    #     # If event is still None (very rare, e.g. creating without event), let model validation handle it

    #     return attrs

    class Meta:
        model = Coupon
        fields = (
            "id",
            "manager",
            "event",
            "ticket_type",
            "name",
            "code",
            "discount_value",
            "discount_type",
            "valid_from",
            "valid_to",
            "usage_limit",
            "usage_count",
            "tickets_sold",
            "is_active",
            "created_at",
            "updated_at",
            "reference",
            "email",
            "event_details",
            "ticket_type_details",
        )
        extra_kwargs = {
            "code": {"required": False},
            "valid_from": {"required": False},
            "valid_to": {"required": False},
            "usage_count": {"read_only": True},
            "tickets_sold": {"read_only": True},
            "reference": {"read_only": True},
        }

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        request = self.context.get("request")

        is_manager = False
        if request and request.user and request.user.is_authenticated:
            if request.user.is_superuser or (
                hasattr(request.user, "is_event_manager")
                and request.user.is_event_manager
                and instance.event.manager_id == request.user.pk
            ):
                is_manager = True

        if not is_manager:
            representation.pop("usage_count", None)
            representation.pop("tickets_sold", None)
            representation.pop("email", None)

        return representation
