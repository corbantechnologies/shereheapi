
from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated

from events.models import Event, generate_gate_passcode
from events.serializers import EventSerializer
from company.permissions import IsEventManagerOwnerOrReadOnly, is_owner_or_admin


def _visible_events(request, queryset):
    """Organizers see their own events (published or not); everyone else sees published ones."""
    user = request.user
    if user.is_authenticated and user.is_superuser:
        return queryset
    if user.is_authenticated and getattr(user, "is_event_manager", False):
        return queryset.filter(manager=user)
    return queryset.filter(is_published=True)


class EventListCreateView(generics.ListCreateAPIView):
    queryset = Event.objects.all().select_related("company", "manager")
    serializer_class = EventSerializer
    permission_classes = [IsEventManagerOwnerOrReadOnly]

    def perform_create(self, serializer):
        serializer.save(manager=self.request.user)

    def get_queryset(self):
        return _visible_events(self.request, super().get_queryset())


class EventRetrieveUpdateDestroyView(generics.RetrieveUpdateDestroyAPIView):
    queryset = Event.objects.all().select_related("company", "manager")
    serializer_class = EventSerializer
    permission_classes = [IsEventManagerOwnerOrReadOnly]
    lookup_field = "event_code"

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        # Anyone can read a published event (organizers too, e.g. browsing other events).
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            if user.is_authenticated and user.is_superuser:
                return queryset
            if user.is_authenticated:
                from django.db.models import Q

                return queryset.filter(Q(is_published=True) | Q(manager=user))
            return queryset.filter(is_published=True)
        return _visible_events(self.request, queryset)

    def destroy(self, request, *args, **kwargs):
        # Events are never deleted because they hold bookings and money.
        # "Delete" unpublishes and closes the event instead.
        instance = self.get_object()
        instance.is_published = False
        instance.is_closed = True
        instance.save(update_fields=["is_published", "is_closed", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class GatePasscodeRotateView(APIView):
    """
    Issue a new gate PIN for an event (old PIN stops working immediately).
    Endpoint: POST /api/v1/events/<event_code>/gate-passcode/rotate/
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, event_code):
        event = Event.objects.filter(event_code=event_code).first()
        if not event or not is_owner_or_admin(request.user, event):
            return Response({"error": "Event not found"}, status=status.HTTP_404_NOT_FOUND)
        event.gate_passcode = generate_gate_passcode()
        event.save(update_fields=["gate_passcode", "updated_at"])
        return Response({"gate_passcode": event.gate_passcode}, status=status.HTTP_200_OK)
