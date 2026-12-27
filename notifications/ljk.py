"""
Client for the LJK Marketing Agency developer API, which Sherehe uses to send WhatsApp
and SMS messages from LJK's own platform.

Contract (LJK `integrations` app):
    POST {MARKETING_AGENCY_API_URL}/api/v1/integrations/dispatch/single/
    Headers: X-API-Key: ljk_live_... (or ljk_test_... for the sandbox)
             Idempotency-Key: <unique per attempt> (LJK replays the first result for a key,
             failures included, so each retry attempt uses a new key)
    Body:    channel ("SMS" | "WHATSAPP"), recipient, message, reference_id,
             template_name, language_code, template_variables [..], sender_id,
             respect_opt_out (false for transactional messages such as tickets/OTPs),
             sms_fallback + fallback_text (WhatsApp only: LJK sends the text by SMS if
             the WhatsApp message fails, also when Meta reports the failure later)
    201 -> {"success": true, "status": ..., "message_id": ...}
    A failed WhatsApp send that LJK already covered by SMS carries
    "sms_fallback": {"message_id": ..., "status": ...}.
    4xx/502 -> {"success": false, "error"/"detail": ...}
"""

import logging
from dataclasses import dataclass

import requests
from django.conf import settings

logger = logging.getLogger(__name__)


@dataclass
class SendResult:
    ok: bool
    error: str = ""
    provider_reference: str = ""
    status_code: int = 0
    retryable: bool = True
    # WhatsApp only: LJK sent the fallback SMS itself (status of that SMS, or "").
    sms_fallback_status: str = ""


def is_configured() -> bool:
    return bool(getattr(settings, "MARKETING_AGENCY_API_KEY", "")) and bool(
        getattr(settings, "MARKETING_AGENCY_API_URL", "")
    )


def send_message(
    *,
    channel: str,
    recipient: str,
    reference_id: str,
    message: str = "",
    template_name: str = "",
    language_code: str = "",
    template_variables=None,
    idempotency_key: str = "",
    fallback_text: str = "",
) -> SendResult:
    if not is_configured():
        return SendResult(False, "LJK API key or URL is not configured.", retryable=False)

    url = settings.MARKETING_AGENCY_API_URL.rstrip("/") + "/api/v1/integrations/dispatch/single/"
    payload = {
        "channel": channel,
        "recipient": recipient,
        "reference_id": reference_id[:100],
        # Ticket confirmations and OTPs are transactional, so they ignore STOP opt-outs.
        "respect_opt_out": False,
    }
    if template_name:
        payload["template_name"] = template_name
        payload["language_code"] = language_code or ""
        payload["template_variables"] = [str(v) for v in (template_variables or [])]
    else:
        payload["message"] = message
    sender_id = getattr(settings, "LJK_SMS_SENDER_ID", "")
    if channel == "SMS" and sender_id:
        payload["sender_id"] = sender_id
    if channel == "WHATSAPP":
        # LJK falls back to SMS itself when given a text, including failures that Meta
        # reports minutes later (number not on WhatsApp), which Sherehe never sees.
        payload["sms_fallback"] = bool(fallback_text)
        if fallback_text:
            payload["fallback_text"] = fallback_text
            if sender_id:
                payload["fallback_sender_id"] = sender_id

    headers = {
        "Content-Type": "application/json",
        "X-API-Key": settings.MARKETING_AGENCY_API_KEY,
        "Idempotency-Key": (idempotency_key or reference_id)[:128],
    }
    try:
        resp = requests.post(
            url,
            json=payload,
            headers=headers,
            timeout=getattr(settings, "LJK_TIMEOUT_SECONDS", 10),
        )
    except requests.RequestException as exc:
        logger.warning("[LJK] %s to %s failed: %s", channel, recipient[-4:], exc)
        return SendResult(False, f"Network error: {exc}")

    try:
        body = resp.json()
    except ValueError:
        body = {}

    if resp.status_code in (200, 201) and body.get("success") is not False:
        return SendResult(
            True,
            provider_reference=str(
                body.get("message_id") or body.get("reference") or body.get("message_reference") or ""
            ),
            status_code=resp.status_code,
        )

    error = (
        body.get("error")
        or body.get("detail")
        or body.get("message")
        or resp.text[:300]
        or f"HTTP {resp.status_code}"
    )
    # Most 4xx errors (bad template, bad key) won't fix themselves. 402 (no credit) and
    # 429 (rate limit) can, once the wallet is topped up or the limit resets.
    retryable = resp.status_code >= 500 or resp.status_code in (402, 429)
    fallback = body.get("sms_fallback") if isinstance(body.get("sms_fallback"), dict) else {}
    logger.warning("[LJK] %s send failed (%s): %s", channel, resp.status_code, error)
    return SendResult(
        False,
        str(error),
        status_code=resp.status_code,
        retryable=retryable,
        sms_fallback_status=str(fallback.get("status") or ""),
    )
