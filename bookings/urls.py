from django.urls import path

from bookings.views import BookingCreateView, BookingListView, BookingDetailView
from bookings import refund_views as rv

app_name = "bookings"

urlpatterns = [
    path("create/event/", BookingCreateView.as_view(), name="create"),
    path("", BookingListView.as_view(), name="list"),
    path("refunds/", rv.RefundListView.as_view(), name="refunds"),
    path("refunds/<str:reference>/<str:action>/", rv.RefundDecisionView.as_view(), name="refund-action"),
    path("<str:reference>/refund-request/", rv.RefundRequestCreateView.as_view(), name="refund-request"),
    path("<str:reference>/", BookingDetailView.as_view(), name="detail"),
]
