from django.contrib import admin

from notifications.models import TicketDelivery


@admin.register(TicketDelivery)
class TicketDeliveryAdmin(admin.ModelAdmin):
    list_display = (
        "booking",
        "status",
        "whatsapp_status",
        "sms_status",
        "email_status",
        "attempts",
        "next_attempt_at",
        "sent_at",
    )
    list_filter = ("status", "whatsapp_status", "sms_status", "email_status")
    search_fields = ("booking__booking_code", "booking__phone", "booking__email")
    readonly_fields = ("created_at", "updated_at")
    actions = ["retry_now"]

    @admin.action(description="Retry delivery now")
    def retry_now(self, request, queryset):
        from django.utils import timezone

        queryset.update(status="PENDING", next_attempt_at=timezone.now())
