from django.urls import path
from tickets.views import TicketListView, TicketDetailView, ticket_qr_png

app_name = "tickets"

urlpatterns = [
    path("", TicketListView.as_view(), name="list"),
    path("<str:reference>/qr.png", ticket_qr_png, name="qr"),
    path("<str:reference>/", TicketDetailView.as_view(), name="detail"),
    # Old route without the trailing slash, kept for links already sent.
    path("<str:reference>", TicketDetailView.as_view(), name="detail-legacy"),
]
