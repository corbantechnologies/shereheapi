"""Shared fixtures for the API test suite."""

import datetime

from django.test import override_settings
from rest_framework.test import APIClient

from accounts.models import User
from company.models import Company
from events.models import Event
from tickettypes.models import TicketType

TEST_SETTINGS = dict(
    MPESA_CONSUMER_KEY="key",
    MPESA_CONSUMER_SECRET="secret",
    MPESA_SHORTCODE="174379",
    MPESA_PASSKEY="passkey",
    MPESA_CALLBACK_SECRET="cb-secret-123",
    MPESA_VERIFY_WITH_QUERY=True,
    MARKETING_AGENCY_API_URL="https://ljk.test",
    MARKETING_AGENCY_API_KEY="ljk_test_abc",
    LJK_TICKET_TEMPLATE_NAME="sherehe_ticket_confirmed",
    LJK_OTP_TEMPLATE_NAME="sherehe_payout_code",
    RESEND_API_KEY="",
    REST_FRAMEWORK={
        "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
        "DEFAULT_AUTHENTICATION_CLASSES": (
            "rest_framework.authentication.TokenAuthentication",
        ),
        "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
        "PAGE_SIZE": 50,
        "DEFAULT_THROTTLE_CLASSES": [],
        "DEFAULT_THROTTLE_RATES": {
            k: "1000/min"
            for k in (
                "anon user login password_reset coupon_validate booking mpesa_pay otp"
            ).split()
        },
    },
)

PASSWORD = "Passw0rd!x"


def make_organizer(email="org@example.com", verified=True):
    user = User.objects.create_user(
        email=email, password=PASSWORD, first_name="O", last_name="G", country="KE"
    )
    user.is_event_manager = True
    user.is_verified_organizer = verified
    user.save()
    company = Company.objects.create(manager=user, name=f"{email} co")
    return user, company


def make_event(organizer, company, capacity=None, published=True, **kw):
    return Event.objects.create(
        manager=organizer,
        company=company,
        name=kw.pop("name", "Gig"),
        start_date=datetime.date.today() + datetime.timedelta(days=30),
        venue="KICC",
        capacity=capacity,
        is_published=published,
        **kw,
    )


def make_ticket_type(event, price=1000, quantity=None, **kw):
    return TicketType.objects.create(
        event=event,
        name=kw.pop("name", "Regular"),
        price=price,
        quantity_available=quantity,
        is_limited=quantity is not None,
        **kw,
    )


def client_for(user=None):
    # Throttle counters live in the cache; start every client with clean counters.
    from django.core.cache import cache

    cache.clear()
    c = APIClient()
    if user is not None:
        c.force_authenticate(user)
    return c


test_settings = override_settings(**TEST_SETTINGS)
