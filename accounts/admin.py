from django.contrib import admin

from django.contrib.auth import get_user_model

User = get_user_model()


class UserAdmin(admin.ModelAdmin):
    list_display = (
        "email",
        "first_name",
        "last_name",
        "username",
        "is_event_manager",
        "is_verified_organizer",
        "payout_phone",
        "is_staff",
        "is_active",
    )
    list_editable = ("is_verified_organizer",)
    exclude = ("password_reset_code", "payout_otp_hash")
    readonly_fields = ("payout_phone", "payout_phone_verified_at")
    search_fields = ("email", "first_name", "last_name", "username")
    list_filter = ("is_staff", "is_active", "is_event_manager", "is_verified_organizer")
    ordering = ("-created_at",)


admin.site.register(User, UserAdmin)
