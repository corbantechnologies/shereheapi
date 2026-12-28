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

from events import feature_views as fv

app_name = "events"

urlpatterns = [
    path("", EventListCreateView.as_view(), name="event-list-create"),
    # Fixed paths must come before "<str:event_code>/" or they are treated as event codes.
    path(
        "platform-stats/",
        PlatformAdminStatsView.as_view(),
        name="platform-admin-stats",
    ),
    path("meta/", fv.EventMetaView.as_view(), name="event-meta"),
    path("policy-templates/", fv.PolicyTemplateListCreateView.as_view(), name="policy-templates"),
    path(
        "policy-templates/<str:reference>/",
        fv.PolicyTemplateDetailView.as_view(),
        name="policy-template-detail",
    ),
    path("sitemap/", fv.EventSitemapView.as_view(), name="event-sitemap"),
    path("promo/<slug:code>/", fv.PromoLinkOpenView.as_view(), name="promo-open"),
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
    path("<str:event_code>/feature/", fv.FeatureEventView.as_view(), name="event-feature"),
    path("<str:event_code>/promo-links/", fv.PromoLinkListCreateView.as_view(), name="promo-links"),
    path(
        "<str:event_code>/promo-links/<str:reference>/",
        fv.PromoLinkDetailView.as_view(),
        name="promo-link-detail",
    ),
    path("<str:event_code>/waitlist/", fv.WaitlistView.as_view(), name="waitlist"),
    path("<str:event_code>/waitlist/notify/", fv.WaitlistNotifyView.as_view(), name="waitlist-notify"),
    path("<str:event_code>/gate-staff/", fv.GateStaffListCreateView.as_view(), name="gate-staff"),
    path(
        "<str:event_code>/gate-staff/<str:reference>/",
        fv.GateStaffDetailView.as_view(),
        name="gate-staff-detail",
    ),
    path("<str:event_code>/report/", fv.EventReportView.as_view(), name="event-report"),
    path(
        "<str:event_code>/gate-passcode/rotate/",
        GatePasscodeRotateView.as_view(),
        name="event-gate-passcode-rotate",
    ),
]

