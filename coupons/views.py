from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.permissions import AllowAny
from django.utils import timezone

from coupons.models import Coupon
from coupons.serializers import CouponSerializer
from company.permissions import IsEventManagerOwner
from tickettypes.models import TicketType


class CouponListCreateView(generics.ListCreateAPIView):
    """Organizers list and create coupons for their own events. Codes are never public."""

    serializer_class = CouponSerializer
    permission_classes = [IsEventManagerOwner]

    def get_queryset(self):
        queryset = Coupon.objects.select_related("event", "event__company")
        user = self.request.user
        if not user.is_superuser:
            queryset = queryset.filter(event__manager=user)
        event_code = self.request.query_params.get("event_code")
        if event_code:
            queryset = queryset.filter(event__event_code=event_code)
        return queryset

    def perform_create(self, serializer):
        serializer.save(manager=self.request.user)


class CouponRetrieveUpdateDestroyView(generics.RetrieveUpdateDestroyAPIView):
    queryset = Coupon.objects.select_related("event")
    serializer_class = CouponSerializer
    permission_classes = [IsEventManagerOwner]

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        return qs if user.is_superuser else qs.filter(event__manager=user)
    lookup_field = "reference"

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        self.perform_destroy(instance)
        return Response(status=status.HTTP_204_NO_CONTENT)


class CouponValidateView(APIView):
    permission_classes = [AllowAny]
    throttle_scope = "coupon_validate"

    def post(self, request):
        code = request.data.get("code")
        event_code = request.data.get("event_code")
        ticket_type_code = request.data.get("ticket_type_code")

        if not code or not event_code:
            return Response(
                {"error": "Please provide code and event_code"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            coupon = Coupon.objects.get(code=code, event__event_code=event_code)
        except Coupon.DoesNotExist:
            return Response(
                {"error": "Invalid coupon code"}, status=status.HTTP_404_NOT_FOUND
            )

        if not coupon.is_active:
            return Response(
                {"error": "Coupon is inactive"}, status=status.HTTP_400_BAD_REQUEST
            )

        if coupon.valid_from > timezone.now().date():
            return Response(
                {"error": "Coupon is not yet active"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if coupon.valid_to and coupon.valid_to < timezone.now().date():
            return Response(
                {"error": "Coupon has expired"}, status=status.HTTP_400_BAD_REQUEST
            )

        if coupon.usage_limit > 0 and coupon.usage_count >= coupon.usage_limit:
            return Response(
                {"error": "Coupon usage limit reached"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Check Event
        if coupon.event.event_code != event_code:
            return Response(
                {"error": "Coupon is not valid for this event"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Check Ticket Type
        if ticket_type_code:
            try:
                ticket_type = TicketType.objects.get(ticket_type_code=ticket_type_code)
            except TicketType.DoesNotExist:
                return Response(
                    {"error": "Invalid ticket type"}, status=status.HTTP_404_NOT_FOUND
                )

            if (
                coupon.ticket_type.exists()
                and ticket_type not in coupon.ticket_type.all()
            ):
                return Response(
                    {"error": "Coupon is not valid for this ticket type"},
                    status=status.HTTP_400_BAD_REQUEST,
                )


        response_data = {
            "message": "Coupon applied successfully",
            "discount_value": coupon.discount_value,
            "discount_type": coupon.discount_type,
            "applies_to_all": not coupon.ticket_type.exists(),
        }

        if ticket_type_code:
            discount_value = coupon.apply_discount(ticket_type)
            response_data["discount_amount"] = float(ticket_type.price - discount_value)
            response_data["final_price"] = float(discount_value)
            response_data["valid_tickets"] = [
                {
                    "ticket_type_code": ticket_type.ticket_type_code,
                    "name": ticket_type.name,
                    "original_price": float(ticket_type.price),
                    "discounted_price": float(discount_value),
                }
            ]
        else:
            response_data["discount_amount"] = 0
            if coupon.ticket_type.exists():
                applicable_tickets = coupon.ticket_type.all()
            else:
                applicable_tickets = coupon.event.ticket_types.all()

            response_data["valid_tickets"] = [
                {
                    "ticket_type_code": tt.ticket_type_code,
                    "name": tt.name,
                    "original_price": float(tt.price),
                    "discounted_price": float(coupon.apply_discount(tt)),
                }
                for tt in applicable_tickets
            ]

        return Response(response_data, status=status.HTTP_200_OK)
