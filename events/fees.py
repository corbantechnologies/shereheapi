"""Platform commission rates (organizer terms): 10% of ticket sales, 5% for premium accounts.

Each event stores its own rate, set when the event is created. Sherehe admins can
still change one event's rate in the Django admin.
"""

from decimal import Decimal

STANDARD_FEE_PERCENT = Decimal("10.00")
PREMIUM_FEE_PERCENT = Decimal("5.00")


def fee_percent_for(user) -> Decimal:
    return PREMIUM_FEE_PERCENT if getattr(user, "is_premium", False) else STANDARD_FEE_PERCENT
