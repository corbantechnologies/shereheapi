from django.conf import settings
import string
import logging
import secrets
from datetime import datetime

logger = logging.getLogger(__name__)

current_year = datetime.now().year


def generate_company_code():
    year = datetime.now().year % 100
    characters = string.ascii_uppercase + string.digits
    random_characters = "".join(secrets.choice(characters) for _ in range(8))
    return f"SPC-{year}{random_characters}"


def send_company_created_email(user, company):
    """Confirms a new organization profile."""
    from notifications.emails import send_message

    response = send_message(
        user.email,
        f"{company.name} is set up on Sherehe",
        f"{company.name} is set up",
        [
            "Your organization profile is ready. Events you create are listed under it.",
            "Add a logo, a banner and contact details so buyers know who is hosting.",
        ],
        rows=[("Organization", company.name), ("Code", company.company_code)],
        button_text="Open my organization",
        button_url=f"{settings.SITE_URL.rstrip('/')}/company/{company.reference}",
    )
    logger.info("Organization email to %s: %s", user.email, response)
    return response
