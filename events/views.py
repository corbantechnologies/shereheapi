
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
        from events.prefetch import prefetch_events, sees_private

        qs = _visible_events(self.request, super().get_queryset())
        qs = prefetch_events(qs, with_bookings=sees_private(self.request))
        return filter_events(self.request, qs)

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "compact_tickets": True}

    def list(self, request, *args, **kwargs):
        from rest_framework.response import Response

        from events.public_cache import cached_public

        return Response(cached_public(request, lambda: super(EventListCreateView, self).list(request, *args, **kwargs).data))


def filter_events(request, qs):
    """
    Browse filters for the events list:
    ?category=Music  ?town=Mombasa  ?featured=1  ?company=<company_code>
    ?q=<words in name, venue or town>  ?upcoming=1 (today or later, not closed)
    ?public=1 (only published events, even for a signed-in organizer)
    """
    from django.db.models import Q
    from django.utils import timezone

    p = request.query_params
    if p.get("public") in ("1", "true"):
        qs = qs.filter(is_published=True)
    if p.get("category"):
        qs = qs.filter(category=p["category"])
    if p.get("town"):
        qs = qs.filter(town=p["town"])
    if p.get("featured") in ("1", "true"):
        qs = qs.filter(is_featured=True).order_by("featured_rank", "start_date")
    if p.get("company"):
        qs = qs.filter(company__company_code=p["company"])
    if p.get("upcoming") in ("1", "true"):
        today = timezone.localdate()
        qs = qs.filter(is_closed=False).filter(
            Q(start_date__gte=today) | Q(end_date__gte=today)
        )
    if p.get("q"):
        q = p["q"].strip()
        qs = qs.filter(Q(name__icontains=q) | Q(venue__icontains=q) | Q(town__icontains=q))
    return qs


class EventRetrieveUpdateDestroyView(generics.RetrieveUpdateDestroyAPIView):
    queryset = Event.objects.all().select_related("company", "manager")
    serializer_class = EventSerializer
    permission_classes = [IsEventManagerOwnerOrReadOnly]
    lookup_field = "event_code"

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "include_event_tickets": True, "compact_tickets": True}

    def get_queryset(self):
        from events.prefetch import prefetch_events, sees_private

        queryset = super().get_queryset()
        if self.request.method in ("GET", "HEAD"):
            queryset = prefetch_events(queryset, with_bookings=sees_private(self.request))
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
