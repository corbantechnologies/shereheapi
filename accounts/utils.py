import logging
import string
import secrets
from datetime import datetime

from django.conf import settings

logger = logging.getLogger(__name__)


def generate_reference():
    characters = string.digits
    year = datetime.now().year % 100
    random_string = "".join(secrets.choice(characters) for _ in range(20))
    return f"CTLGS-{year}{random_string}"


def generate_username():
    year = datetime.now().year % 100
    random_number = "".join(secrets.choice(string.digits) for _ in range(8))
    return f"sherehe{year}{random_number}"


def send_event_manager_account_created_email(user):
    """Welcome email for a new organizer account."""
    from notifications.emails import send_message

    site = settings.SITE_URL.rstrip("/")
    response = send_message(
        user.email,
        "Welcome to Sherehe",
        f"Welcome to Sherehe, {user.first_name or 'organizer'}",
        [
            "Your organizer account is ready. You can now create events, sell tickets through M-Pesa and check guests in at the gate.",
            "Start with your organization profile, then create your first event. It stays a draft until you add a ticket type and publish it.",
        ],
        button_text="Sign in to Sherehe",
        button_url=f"{site}/login",
        note=f"By using Sherehe you agree to our terms: {site}/terms-and-conditions",
    )
    logger.info("Welcome email to %s: %s", user.email, response)
    return response


def send_password_reset_email(user, code):
    """The password reset code."""
    from notifications.emails import send_message

    response = send_message(
        user.email,
        "Your Sherehe password reset code",
        "Reset your password",
        [f"Hi {user.first_name or 'there'}, use this code to set a new password for your Sherehe account."],
        code=code,
        note="The code expires in 15 minutes. If you didn't ask for it, ignore this email; your password stays the same.",
        preheader=f"Your reset code is {code}",
    )
    logger.info("Password reset email sent to %s", user.email)
    return response
