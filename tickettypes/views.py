from rest_framework import generics, status
from rest_framework.response import Response

from tickettypes.models import TicketType
from tickettypes.serializers import TicketTypeSerializer
from company.permissions import IsEventManagerOwnerOrReadOnly


class TicketTypeListCreateView(generics.ListCreateAPIView):
    queryset = TicketType.objects.all().select_related("event")
    serializer_class = TicketTypeSerializer
    permission_classes = [IsEventManagerOwnerOrReadOnly]

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if user.is_authenticated and user.is_superuser:
            return qs
        if user.is_authenticated and getattr(user, "is_event_manager", False):
            from django.db.models import Q

            return qs.filter(Q(event__manager=user) | Q(event__is_published=True))
        return qs.filter(event__is_published=True)


class TicketTypeDetailView(generics.RetrieveUpdateDestroyAPIView):
    """
    Anyone can read a ticket type; only the event's organizer (or a superuser) can
    change or delete it.
    """

    queryset = TicketType.objects.all().select_related("event")
    permission_classes = [IsEventManagerOwnerOrReadOnly]
    serializer_class = TicketTypeSerializer
    lookup_field = "ticket_type_code"

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        # A ticket type with paid or in-progress bookings is never deleted, because that
        # would also delete the buyers' bookings and tickets. It is paused instead.
        if instance.bookings.exclude(status__in=["CANCELLED", "EXPIRED"]).exists():
            instance.is_active = False
            instance.save(update_fields=["is_active", "updated_at"])
            return Response(
                {
                    "detail": "This ticket type has bookings, so it was paused instead of deleted."
                },
                status=status.HTTP_200_OK,
            )
        return super().destroy(request, *args, **kwargs)
