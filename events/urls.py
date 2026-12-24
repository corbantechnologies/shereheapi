from django.urls import path

from events.views import (
    EventListCreateView,
    EventRetrieveUpdateDestroyView,
    GatePasscodeRotateView,
)
from tickets.scan_views import (
    TicketScanView,
    GateStatsView,
    GateAttendeeSearchView,
    GateManualCheckInView,
)

from events.settlement_views import (
    EventSettlementView,
    EventPayoutRequestView,
    PlatformAdminStatsView,
    AdminPayoutActionView,
)

app_name = "events"

urlpatterns = [
    path("", EventListCreateView.as_view(), name="event-list-create"),
    # Fixed paths must come before "<str:event_code>/" or they are treated as event codes.
    path(
        "platform-stats/",
        PlatformAdminStatsView.as_view(),
        name="platform-admin-stats",
    ),
    path(
        "payouts/<str:reference>/",
        AdminPayoutActionView.as_view(),
        name="admin-payout-action",
    ),
    path(
        "<str:event_code>/",
        EventRetrieveUpdateDestroyView.as_view(),
        name="event-retrieve-update-destroy",
    ),
    path(
        "<str:event_code>/scan/",
        TicketScanView.as_view(),
        name="event-scan",
    ),
    path(
        "<str:event_code>/gate-stats/",
        GateStatsView.as_view(),
        name="event-gate-stats",
    ),
    path(
        "<str:event_code>/attendees/",
        GateAttendeeSearchView.as_view(),
        name="event-attendees",
    ),
    path(
        "<str:event_code>/manual-checkin/",
        GateManualCheckInView.as_view(),
        name="event-manual-checkin",
    ),
    path(
        "<str:event_code>/settlement/",
        EventSettlementView.as_view(),
        name="event-settlement",
    ),
    path(
        "<str:event_code>/payout-request/",
        EventPayoutRequestView.as_view(),
        name="event-payout-request",
    ),
    path(
        "<str:event_code>/gate-passcode/rotate/",
        GatePasscodeRotateView.as_view(),
        name="event-gate-passcode-rotate",
    ),
]

