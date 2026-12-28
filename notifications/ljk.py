"""
Client for the LJK Marketing Agency developer API, which Sherehe uses to send WhatsApp
messages from LJK's own platform. Sherehe sends no SMS: when WhatsApp fails, the buyer's
email (Resend) is the backup.

Contract (LJK `integrations` app):
    POST {MARKETING_AGENCY_API_URL}/api/v1/integrations/dispatch/single/
    Headers: X-API-Key: ljk_live_... (or ljk_test_... for the sandbox)
             Idempotency-Key: <unique per attempt> (LJK replays the first result for a key,
             failures included, so each retry attempt uses a new key)
    Body:    channel "WHATSAPP", recipient, reference_id, template_name, language_code,
             template_variables [..], sms_fallback false,
             respect_opt_out (false for transactional messages such as tickets)
    201 -> {"success": true, "status": ..., "message_id": ...}
    4xx/502 -> {"success": false, "error"/"detail": ...}

    POST {MARKETING_AGENCY_API_URL}/api/v1/integrations/dispatch/otp/
    Body:    recipient, template_name (approved Authentication template), language_code,
             code, reference_id, sms_fallback false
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


def is_configured() -> bool:
    return bool(getattr(settings, "MARKETING_AGENCY_API_KEY", "")) and bool(
        getattr(settings, "MARKETING_AGENCY_API_URL", "")
    )


def _post(path: str, payload: dict, idempotency_key: str) -> SendResult:
    if not is_configured():
        return SendResult(False, "LJK API key or URL is not configured.", retryable=False)

    url = settings.MARKETING_AGENCY_API_URL.rstrip("/") + path
    headers = {
        "Content-Type": "application/json",
        "X-API-Key": settings.MARKETING_AGENCY_API_KEY,
        "Idempotency-Key": idempotency_key[:128],
    }
    try:
        resp = requests.post(
            url,
            json=payload,
            headers=headers,
            timeout=getattr(settings, "LJK_TIMEOUT_SECONDS", 10),
        )
    except requests.RequestException as exc:
        logger.warning("[LJK] %s to %s failed: %s", path, str(payload.get("recipient", ""))[-4:], exc)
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
    logger.warning("[LJK] %s failed (%s): %s", path, resp.status_code, error)
    return SendResult(False, str(error), status_code=resp.status_code, retryable=retryable)


def send_whatsapp_template(
    *,
    recipient: str,
    reference_id: str,
    template_name: str,
    language_code: str = "",
    template_variables=None,
    idempotency_key: str = "",
) -> SendResult:
    payload = {
        "channel": "WHATSAPP",
        "recipient": recipient,
        "reference_id": reference_id[:100],
        "template_name": template_name,
        "language_code": language_code or "",
        "template_variables": [str(v) for v in (template_variables or [])],
        # No SMS: if WhatsApp fails, Sherehe's own email is the backup.
        "sms_fallback": False,
        # Tickets are transactional, so they ignore STOP opt-outs.
        "respect_opt_out": False,
    }
    return _post("/api/v1/integrations/dispatch/single/", payload, idempotency_key or reference_id)


def send_whatsapp_code(
    *, recipient: str, code: str, reference_id: str, idempotency_key: str = ""
) -> SendResult:
    """One-time code through an approved WhatsApp Authentication template."""
    template = getattr(settings, "LJK_OTP_TEMPLATE_NAME", "")
    if not template:
        return SendResult(False, "LJK_OTP_TEMPLATE_NAME is not set.", retryable=False)
    payload = {
        "recipient": recipient,
        "template_name": template,
        "language_code": getattr(settings, "LJK_OTP_TEMPLATE_LANGUAGE", "") or "",
        "code": code,
        "reference_id": reference_id[:100],
        "sms_fallback": False,
    }
    return _post("/api/v1/integrations/dispatch/otp/", payload, idempotency_key or reference_id)


def message_status(reference_id: str) -> dict:
    """
    What LJK knows about a message we sent (queued, sent, delivered, read or failed, and
    Meta's reason when it failed). Returns {"error": ...} when it can't be read.
    """
    if not is_configured():
        return {"error": "LJK API key or URL is not configured."}
    url = settings.MARKETING_AGENCY_API_URL.rstrip("/") + f"/api/v1/integrations/dispatch/status/{reference_id}/"
    try:
        resp = requests.get(
            url,
            headers={"X-API-Key": settings.MARKETING_AGENCY_API_KEY},
            timeout=getattr(settings, "LJK_TIMEOUT_SECONDS", 10),
        )
    except requests.RequestException as exc:
        return {"error": f"Network error: {exc}"}
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if resp.status_code == 404:
        return {"error": "LJK has no message for this booking (it was never accepted)."}
    if resp.status_code != 200:
        return {"error": body.get("error") or body.get("detail") or f"HTTP {resp.status_code}"}
    return {
        "status": body.get("status"),
        "failure_reason": body.get("failure_reason") or "",
        "delivered_at": body.get("delivered_at"),
        "read_at": body.get("read_at"),
        "created_at": body.get("created_at"),
    }
