"""
One layout for every Sherehe email (templates/email/base.html): light page, the
sherehe. wordmark, a white card and a short footer. Styles are inline because
Gmail and Outlook drop most <style> rules.
"""

import base64
import logging

import resend
from django.conf import settings
from django.template.loader import render_to_string

logger = logging.getLogger(__name__)

FROM = "Sherehe Tickets Kenya <noreply@sherehe.co.ke>"


def render(template, subject, **context):
    context.setdefault("site_url", settings.SITE_URL.rstrip("/"))
    context.setdefault("support_email", settings.SUPPORT_EMAIL)
    context["subject"] = subject
    return render_to_string(template, context)


def deliver(to, subject, page, attachments=None):
    """Send through Resend. Returns Resend's reply, or None when it failed."""
    if not to:
        return None
    params = {"from": FROM, "to": [to], "subject": subject, "html": page}
    if attachments:
        params["attachments"] = [
            {"filename": name, "content": base64.b64encode(data).decode()} for name, data in attachments
        ]
    try:
        resend.api_key = getattr(settings, "RESEND_API_KEY", "")
        return resend.Emails.send(params)
    except Exception:
        logger.exception("[EMAIL] %s to %s failed", subject, to)
        return None


def send_message(to, subject, heading, paragraphs, button_text="", button_url="", rows=None, code="", note="", preheader=""):
    """A short branded email: heading, paragraphs, optional detail rows, code box and button."""
    page = render(
        "email/message.html",
        subject,
        heading=heading,
        paragraphs=paragraphs,
        button_text=button_text,
        button_url=button_url,
        rows=rows or [],
        code=code,
        note=note,
        preheader=preheader or (paragraphs[0] if paragraphs else ""),
    )
    return deliver(to, subject, page)


def money(amount, currency="KES"):
    value = float(amount or 0)
    text = f"{value:,.0f}" if value == int(value) else f"{value:,.2f}"
    return f"{currency} {text}"


def event_when(event):
    """'Thu 31 Dec 2026 · 19:00 – 23:00', or 'Date to be announced'."""
    if not event.start_date:
        return "Date to be announced"
    text = event.start_date.strftime("%a %-d %b %Y")
    if event.end_date and event.end_date != event.start_date:
        text += " – " + event.end_date.strftime("%a %-d %b %Y")
    if event.start_time:
        text += " · " + event.start_time.strftime("%H:%M")
        if event.end_time:
            text += " – " + event.end_time.strftime("%H:%M")
    return text
