from django.contrib import admin

from bookings.models import Booking


class BookingAdmin(admin.ModelAdmin):
    list_display = (
        "booking_code",
        "name",
        "email",
        "phone",
        "quantity",
        "amount",
        "status",
        "payment_status",
        "payment_method",
        "confirmation_code",
        "payment_account",
        "currency",
        "payment_date",
        "mpesa_receipt_number",
        "mpesa_phone_number",
    )


admin.site.register(Booking, BookingAdmin)


from bookings.models import RefundRequest  # noqa: E402


@admin.register(RefundRequest)
class RefundRequestAdmin(admin.ModelAdmin):
    list_display = ("booking", "status", "amount", "created_at", "decided_at", "refunded_at")
    list_filter = ("status",)
    search_fields = ("booking__booking_code", "booking__name", "booking__phone")
