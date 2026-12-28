"""
Sherehe's ready-made cancellation and refund policies. Organizers pick one on the event
form, use it as it is or edit it, and can save their own versions (PolicyTemplate).
Content is editor JSON (the same shape the event form saves in Event.refund_policy).
They match how refunds work on Sherehe: buyers ask from their booking page before the
event, the organizer approves or declines, and approved refunds go back to the M-Pesa
number that paid.
"""


def _p(text):
    return {"type": "paragraph", "content": [{"type": "text", "text": text}]}


def _h(text):
    return {"type": "heading", "attrs": {"level": 3}, "content": [{"type": "text", "text": text}]}


def _ul(*items):
    return {
        "type": "bulletList",
        "content": [{"type": "listItem", "content": [_p(item)]} for item in items],
    }


def _doc(*blocks):
    return {"type": "doc", "content": list(blocks)}


_IF_WE_CANCEL = (
    _h("If the event is cancelled or moved"),
    _ul(
        "Cancelled by the organizer: every ticket holder gets a full refund of the ticket price.",
        "Moved to a new date: your ticket stays valid for the new date. If you can't make the new date, ask for a full refund within 7 days of the change.",
    ),
)

_HOW = (
    _h("How to ask"),
    _ul(
        "Open your booking page (the link in your ticket email or WhatsApp) and choose Ask for a refund.",
        "Approved refunds go back to the M-Pesa number that paid, usually within 7 working days.",
        "Can't make it? You can also send your ticket to someone else from the ticket page.",
    ),
)

BUILTIN = [
    {
        "key": "flexible",
        "name": "Flexible",
        "summary": "Full refund up to 48 hours before the event.",
        "content": _doc(
            _h("Refunds"),
            _ul(
                "Full refund of the ticket price if you ask at least 48 hours before the event starts.",
                "No refunds within 48 hours of the event, but you can send your ticket to someone else.",
            ),
            *_IF_WE_CANCEL,
            *_HOW,
        ),
    },
    {
        "key": "moderate",
        "name": "Moderate",
        "summary": "Full refund up to 7 days before, half up to 3 days before.",
        "content": _doc(
            _h("Refunds"),
            _ul(
                "Full refund of the ticket price if you ask at least 7 days before the event.",
                "Half the ticket price back if you ask 3 to 7 days before the event.",
                "No refunds within 3 days of the event, but you can send your ticket to someone else.",
            ),
            *_IF_WE_CANCEL,
            *_HOW,
        ),
    },
    {
        "key": "strict",
        "name": "Strict",
        "summary": "Half back up to 14 days before, then no refunds.",
        "content": _doc(
            _h("Refunds"),
            _ul(
                "Half the ticket price back if you ask at least 14 days before the event.",
                "No refunds within 14 days of the event, but you can send your ticket to someone else.",
            ),
            *_IF_WE_CANCEL,
            *_HOW,
        ),
    },
    {
        "key": "no-refunds",
        "name": "No refunds, transfers allowed",
        "summary": "All sales final unless the event is cancelled or moved.",
        "content": _doc(
            _h("Refunds"),
            _ul(
                "All ticket sales are final. Tickets are not refunded if you can't attend.",
                "You can send your ticket to someone else from the ticket page at any time before the event.",
            ),
            *_IF_WE_CANCEL,
            _h("How to ask"),
            _ul(
                "If the event is cancelled or moved, open your booking page and choose Ask for a refund.",
                "Approved refunds go back to the M-Pesa number that paid, usually within 7 working days.",
            ),
        ),
    },
    {
        "key": "free-event",
        "name": "Free event (RSVP)",
        "summary": "For free events: cancel your spot so someone else can come.",
        "content": _doc(
            _h("Your spot"),
            _ul(
                "This is a free event, so there is nothing to refund.",
                "Can't make it? Send your ticket to a friend from the ticket page so the spot isn't wasted.",
                "If the event is cancelled or moved, we will let you know by WhatsApp or email.",
            ),
        ),
    },
]
