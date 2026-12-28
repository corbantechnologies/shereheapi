from django.contrib import admin
from django.urls import path, include

from shereheapi.media import serve_media

urlpatterns = [
    path("admin/", admin.site.urls),
    path("media/<path:name>", serve_media, name="media"),
    path("api/v1/auth/", include("accounts.urls")),
    path("api/v1/company/", include("company.urls")),
    path("api/v1/events/", include("events.urls")),
    path("api/v1/tickettypes/", include("tickettypes.urls")),
    path("api/v1/bookings/", include("bookings.urls")),
    path("api/v1/tickets/", include("tickets.urls")),
    path("api/v1/coupons/", include("coupons.urls")),
    path("api/v1/mpesa/", include("mpesa.urls")),
    path("api/v1/notifications/", include("notifications.urls")),
]
