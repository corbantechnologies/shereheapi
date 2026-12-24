from rest_framework.permissions import BasePermission

SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


def get_object_owner(obj):
    """
    Return the organizer who owns obj. Works for objects with a `manager`
    (Event, Company, Coupon) and for objects that hang off an event
    (TicketType, Booking via ticket_type).
    """
    if hasattr(obj, "manager_id"):
        return obj.manager
    event = getattr(obj, "event", None)
    if event is not None and hasattr(event, "manager_id"):
        return event.manager
    ticket_type = getattr(obj, "ticket_type", None)
    if ticket_type is not None:
        return ticket_type.event.manager
    return None


def is_owner_or_admin(user, obj):
    if not (user and user.is_authenticated):
        return False
    if user.is_superuser:
        return True
    return bool(user.is_event_manager and get_object_owner(obj) == user)


class IsEventManagerOwnerOrReadOnly(BasePermission):
    """
    - Read-only access for anyone (views narrow the queryset where data is private).
    - Creation only for authenticated event managers or superusers.
    - Update/delete only by the organizer who owns the object (or a superuser).
    """

    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True

        return bool(
            request.user
            and request.user.is_authenticated
            and (request.user.is_event_manager or request.user.is_superuser)
        )

    def has_object_permission(self, request, view, obj):
        if request.method in SAFE_METHODS:
            return True
        return is_owner_or_admin(request.user, obj)


class IsEventManagerOwner(BasePermission):
    """Owner-only access, including reads (for private data such as bookings and coupons)."""

    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and (request.user.is_event_manager or request.user.is_superuser)
        )

    def has_object_permission(self, request, view, obj):
        return is_owner_or_admin(request.user, obj)


def check_owns(user, obj, field_name):
    """Raise a ValidationError unless `user` owns `obj` (used in serializer validate())."""
    from rest_framework import serializers

    if obj is None or user is None:
        return
    if not is_owner_or_admin(user, obj):
        raise serializers.ValidationError(
            {field_name: "You can only use your own events, companies and ticket types."}
        )
