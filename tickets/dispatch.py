"""
Deprecated. Ticket delivery moved to the `notifications` app (outbox + LJK client +
retry worker). This module only re-exports for old imports and can be deleted.
"""

from notifications.phone import normalize_phone_e164  # noqa: F401


def dispatch_ticket_confirmation(booking):
    from notifications.service import queue_ticket_delivery

    return queue_ticket_delivery(booking)
