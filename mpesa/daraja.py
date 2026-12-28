"""Thin client for Safaricom Daraja (STK push and STK query)."""

import base64
import logging
from dataclasses import dataclass, field

import requests
from django.conf import settings
from django.utils import timezone

from mpesa.utils import get_access_token

logger = logging.getLogger(__name__)

# STK Query result codes that mean the payment definitely did not happen.
FINAL_FAILURE_CODES = {"1", "1001", "1019", "1025", "1032", "1037", "2001", "9999"}


class DarajaError(Exception):
    pass


REQUIRED_SETTINGS = (
    "MPESA_CONSUMER_KEY",
    "MPESA_CONSUMER_SECRET",
    "MPESA_SHORTCODE",
    "MPESA_PASSKEY",
    "MPESA_CALLBACK_SECRET",
)


def missing_settings():
    """Names of the M-Pesa variables that are empty on this server."""
    return [name for name in REQUIRED_SETTINGS if not getattr(settings, name, "")]


def credentials_configured():
    return not missing_settings()


def callback_url():
    return (
        f"{settings.BASE_URL.rstrip('/')}/api/v1/mpesa/callback/"
        f"{settings.MPESA_CALLBACK_SECRET}/"
    )


def _password_and_timestamp():
    # Daraja expects the timestamp in Kenyan time (EAT).
    timestamp = timezone.localtime().strftime("%Y%m%d%H%M%S")
    raw = f"{settings.MPESA_SHORTCODE}{settings.MPESA_PASSKEY}{timestamp}"
    return base64.b64encode(raw.encode()).decode(), timestamp


def _headers():
    try:
        token = get_access_token(
            access_token_url=f"{settings.MPESA_API_URL}/oauth/v1/generate?grant_type=client_credentials",
            consumer_key=settings.MPESA_CONSUMER_KEY,
            consumer_secret=settings.MPESA_CONSUMER_SECRET,
        )
    except ValueError as exc:
        raise DarajaError(str(exc)) from exc
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def stk_push(*, amount: int, phone: str, account_reference: str, description="ShereheTickets"):
    password, timestamp = _password_and_timestamp()
    payload = {
        "BusinessShortCode": settings.MPESA_SHORTCODE,
        "Password": password,
        "Timestamp": timestamp,
        "TransactionType": "CustomerPayBillOnline",
        "Amount": int(amount),
        "PartyA": phone,
        "PartyB": settings.MPESA_SHORTCODE,
        "PhoneNumber": phone,
        "CallBackURL": callback_url(),
        "AccountReference": account_reference[:12],
        "TransactionDesc": description[:13],
    }
    try:
        resp = requests.post(
            f"{settings.MPESA_API_URL}/mpesa/stkpush/v1/processrequest",
            json=payload,
            headers=_headers(),
            timeout=30,
        )
        return resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise DarajaError(f"STK push request failed: {exc}") from exc


@dataclass
class QueryResult:
    state: str  # "PAID" | "FAILED" | "PENDING" (still processing or query error)
    result_code: str = ""
    description: str = ""
    raw: dict = field(default_factory=dict)


def stk_query(checkout_request_id: str) -> QueryResult:
    """Ask Daraja for the real outcome of an STK push."""
    password, timestamp = _password_and_timestamp()
    payload = {
        "BusinessShortCode": settings.MPESA_SHORTCODE,
        "Password": password,
        "Timestamp": timestamp,
        "CheckoutRequestID": checkout_request_id,
    }
    try:
        resp = requests.post(
            f"{settings.MPESA_API_URL}/mpesa/stkpushquery/v1/query",
            json=payload,
            headers=_headers(),
            timeout=20,
        )
        data = resp.json()
    except (requests.RequestException, ValueError, DarajaError) as exc:
        logger.warning("[MPESA] STK query failed for %s: %s", checkout_request_id, exc)
        return QueryResult("PENDING", description=str(exc))

    code = str(data.get("ResultCode", "")).strip()
    desc = data.get("ResultDesc") or data.get("errorMessage") or ""
    if code == "0":
        return QueryResult("PAID", code, desc, data)
    if code in FINAL_FAILURE_CODES:
        return QueryResult("FAILED", code, desc, data)
    # e.g. errorCode 500.001.1001 "The transaction is being processed"
    return QueryResult("PENDING", code or str(data.get("errorCode", "")), desc, data)
