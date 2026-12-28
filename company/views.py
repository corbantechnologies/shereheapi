from rest_framework import generics

from company.models import Company
from company.serializers import CompanySerializer
from company.permissions import IsEventManagerOwnerOrReadOnly
from company.mixins import EventManagerOwnedFilterMixin
from django.db.models import Prefetch


class CompanyEventsMixin:
    """Load each company's events with a fixed number of queries (see events.prefetch)."""

    def get_queryset(self):
        from events.models import Event
        from events.prefetch import prefetch_events, sees_private

        qs = super().get_queryset()
        if self.request.method in ("GET", "HEAD"):
            events = prefetch_events(Event.objects.all(), with_bookings=sees_private(self.request))
            qs = qs.select_related("manager").prefetch_related(Prefetch("company_events", queryset=events))
        return qs

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "compact_tickets": True}


class CompanyListCreateView(CompanyEventsMixin, EventManagerOwnedFilterMixin, generics.ListCreateAPIView):
    queryset = Company.objects.all()
    serializer_class = CompanySerializer
    permission_classes = [
        IsEventManagerOwnerOrReadOnly,
    ]

    def perform_create(self, serializer):
        serializer.save(manager=self.request.user)


class CompanyDetailView(
    CompanyEventsMixin, EventManagerOwnedFilterMixin, generics.RetrieveUpdateAPIView
):
    queryset = Company.objects.all()
    serializer_class = CompanySerializer
    permission_classes = [
        IsEventManagerOwnerOrReadOnly,
    ]
    lookup_field = "reference"
