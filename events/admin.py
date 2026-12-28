from django.contrib import admin

from events.models import Event, PayoutRequest


class EventAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "manager",
        "start_date",
        "end_date",
        "venue",
        "capacity",
        "event_code",
        "is_published",
        "is_closed",
        "gate_passcode",
    )
    list_filter = ("manager", "is_published", "is_closed", "capacity", "event_code", "company")
    search_fields = ("name", "manager__username", "event_code")


class PayoutRequestAdmin(admin.ModelAdmin):
    list_display = (
        "reference",
        "event",
        "company",
        "requested_by",
        "amount_requested",
        "net_payout_amount",
        "payout_phone",
        "status",
        "mpesa_transaction_id",
        "created_at",
        "disbursed_at",
    )
    list_filter = ("status", "created_at", "disbursed_at")
    search_fields = (
        "reference",
        "event__name",
        "payout_phone",
        "mpesa_transaction_id",
        "requested_by__email",
    )


admin.site.register(Event, EventAdmin)
admin.site.register(PayoutRequest, PayoutRequestAdmin)



from events.models import EventReminder, GateStaff, PromoLink, WaitlistEntry  # noqa: E402


@admin.register(PromoLink)
class PromoLinkAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "event", "clicks", "is_active", "created_at")
    search_fields = ("name", "code", "event__name")


@admin.register(WaitlistEntry)
class WaitlistEntryAdmin(admin.ModelAdmin):
    list_display = ("name", "phone", "event", "ticket_type", "notified_at", "notify_status")
    search_fields = ("name", "phone", "event__name")


@admin.register(GateStaff)
class GateStaffAdmin(admin.ModelAdmin):
    list_display = ("name", "event", "is_active", "created_at")
    search_fields = ("name", "event__name")
    exclude = ("pin",)


@admin.register(EventReminder)
class EventReminderAdmin(admin.ModelAdmin):
    list_display = ("booking", "whatsapp_status", "email_status", "created_at")
