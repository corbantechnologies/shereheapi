from django.conf import settings
import string
import logging
import secrets
from datetime import datetime

logger = logging.getLogger(__name__)

current_year = datetime.now().year


def generate_event_code():
    year = datetime.now().year % 100
    characters = string.ascii_uppercase + string.digits
    random_characters = "".join(secrets.choice(characters) for _ in range(8))
    return f"SPE-{year}{random_characters}"


def send_event_created_email(user, event):
    """Confirms a new (draft) event and points to the next steps."""
    from notifications.emails import event_when, send_message

    company = getattr(event, "company", None)
    url = settings.SITE_URL.rstrip("/")
    if company is not None:
        url += f"/company/{company.reference}/events/{event.event_code}"
    response = send_message(
        user.email,
        f"{event.name} is saved as a draft",
        f"{event.name} is saved",
        [
            "Your event is saved as a draft. Buyers can't see it yet.",
            "Next: add at least one ticket type, check the poster, then publish. The event page lists these steps.",
        ],
        rows=[("Event", event.name), ("When", event_when(event)), ("Where", event.venue or "-"), ("Code", event.event_code)],
        button_text="Open the event",
        button_url=url,
    )
    logger.info("Event email to %s: %s", user.email, response)
    return response
