"""
Browse, promotion and organizer tools added in Dec 2026:
categories and towns, featured events, organizer pages, sitemap data, promo links,
waitlist, gate staff PINs, the end-of-event sales report and policy templates.
"""

import csv
import json
import re
import secrets
from decimal import Decimal

from django.db import IntegrityError
from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.text import slugify
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from company.models import Company
from company.permissions import is_owner_or_admin
from events.catalog import CATEGORIES, TOWNS
from events.policy_templates import BUILTIN as BUILTIN_POLICIES
from events.models import (
    GATE_PIN_ALPHABET,
    Event,
    GateStaff,
    PayoutRequest,
    PolicyTemplate,
    PromoLink,
    WaitlistEntry,
)
from notifications.phone import normalize_phone_e164


def _owned_event(request, event_code):
    event = Event.objects.filter(event_code=event_code).select_related("company", "manager").first()
    if not event or not is_owner_or_admin(request.user, event):
        return None
    return event


def _not_found():
    return Response({"error": "Event not found"}, status=status.HTTP_404_NOT_FOUND)


def _kenyan_phone(value):
    phone = normalize_phone_e164(value or "")
    if not (len(phone) == 12 and phone.startswith(("2547", "2541"))):
        return None
    return phone


def _upcoming_public():
    today = timezone.localdate()
    return Event.objects.filter(is_published=True, is_closed=False).filter(
        Q(start_date__gte=today) | Q(end_date__gte=today)
    )


# ---- Browse -----------------------------------------------------------------


class EventMetaView(APIView):
    """GET /api/v1/events/meta/ : the category and town lists, with upcoming event counts."""

    permission_classes = [AllowAny]

    def get(self, request):
        from events.public_cache import cached_public

        return Response(cached_public(request, self._counts))

    def _counts(self):
        qs = _upcoming_public()
        by_cat = dict(qs.values_list("category").annotate(n=Count("pk")))
        by_town = dict(qs.exclude(town="").values_list("town").annotate(n=Count("pk")))
        return {
            "categories": [{"name": c, "count": by_cat.get(c, 0)} for c in CATEGORIES],
            "towns": [{"name": t, "count": by_town.get(t, 0)} for t in TOWNS],
        }


class EventSitemapView(APIView):
    """GET /api/v1/events/sitemap/ : what the site's sitemap.xml lists."""

    permission_classes = [AllowAny]

    def get(self, request):
        events = list(
            Event.objects.filter(is_published=True)
            .order_by("-updated_at")
            .values("event_code", "updated_at", "category", "town")[:5000]
        )
        companies = list(
            Company.objects.filter(company_events__is_published=True)
            .distinct()
            .values("company_code", "updated_at")
        )
        return Response(
            {
                "events": events,
                "organizers": companies,
                "categories": sorted({e["category"] for e in events if e["category"]}),
                "towns": sorted({e["town"] for e in events if e["town"]}),
            }
        )


class FeatureEventView(APIView):
    """POST /api/v1/events/<code>/feature/ {is_featured, featured_rank} (Sherehe admins only)."""

    permission_classes = [IsAuthenticated]

    def post(self, request, event_code):
        if not request.user.is_superuser:
            return Response({"error": "Only Sherehe admins can feature events."}, status=403)
        event = get_object_or_404(Event, event_code=event_code)
        event.is_featured = str(request.data.get("is_featured", True)).lower() in ("1", "true", "yes")
        try:
            event.featured_rank = max(0, int(request.data.get("featured_rank", event.featured_rank) or 0))
        except (TypeError, ValueError):
            return Response({"featured_rank": "Enter a whole number."}, status=400)
        event.save(update_fields=["is_featured", "featured_rank", "updated_at"])
        return Response({"is_featured": event.is_featured, "featured_rank": event.featured_rank})


class PublicOrganizerView(APIView):
    """GET /api/v1/company/public/<company_code>/ : an organizer's public page."""

    permission_classes = [AllowAny]

    def get(self, request, company_code):
        company = get_object_or_404(Company, company_code=company_code)
        today = timezone.localdate()
        events = Event.objects.filter(company=company, is_published=True).prefetch_related(
            "ticket_types"
        )
        upcoming = events.filter(is_closed=False).filter(
            Q(start_date__gte=today) | Q(end_date__gte=today)
        ).order_by("start_date")
        past = events.exclude(pk__in=upcoming.values("pk")).order_by("-start_date")[:12]

        def card(e):
            prices = [t.price for t in e.ticket_types.all() if t.is_active]
            return {
                "event_code": e.event_code,
                "name": e.name,
                "start_date": e.start_date,
                "start_time": e.start_time,
                "end_date": e.end_date,
                "venue": e.venue,
                "town": e.town,
                "category": e.category,
                "image": e.image.url if e.image else None,
                "is_closed": e.is_closed,
                "lowest_price": float(min(prices)) if prices else None,
            }

        return Response(
            {
                "company_code": company.company_code,
                "name": company.name,
                "description": company.description,
                "logo": company.logo.url if company.logo else None,
                "banner": company.banner.url if company.banner else None,
                "city": company.city,
                "website": company.website,
                "upcoming": [card(e) for e in upcoming],
                "past": [card(e) for e in past],
            }
        )


# ---- Promo links --------------------------------------------------------------


def _promo_stats(link):
    paid = link.bookings.filter(payment_status="COMPLETED", requires_review=False)
    totals = paid.aggregate(n=Count("pk"), tickets=Sum("quantity"), revenue=Sum("amount"))
    return {
        "reference": link.reference,
        "name": link.name,
        "code": link.code,
        "clicks": link.clicks,
        "is_active": link.is_active,
        "bookings": totals["n"] or 0,
        "tickets": totals["tickets"] or 0,
        "revenue": float(totals["revenue"] or 0),
        "created_at": link.created_at,
    }


class PromoLinkListCreateView(APIView):
    """GET/POST /api/v1/events/<code>/promo-links/ (organizer)."""

    permission_classes = [IsAuthenticated]

    def get(self, request, event_code):
        event = _owned_event(request, event_code)
        if not event:
            return _not_found()
        return Response([_promo_stats(link) for link in event.promo_links.all()])

    def post(self, request, event_code):
        event = _owned_event(request, event_code)
        if not event:
            return _not_found()
        name = str(request.data.get("name", "")).strip()[:120]
        if not name:
            return Response({"name": "Say who the link is for."}, status=400)
        base = slugify(request.data.get("code") or name)[:30] or "link"
        code = base
        for _ in range(20):
            if not PromoLink.objects.filter(code=code).exists():
                break
            code = f"{base}-{secrets.token_hex(2)}"
        link = PromoLink.objects.create(event=event, name=name, code=code)
        return Response(_promo_stats(link), status=201)


class PromoLinkDetailView(APIView):
    """PATCH {is_active} or DELETE /api/v1/events/<code>/promo-links/<reference>/ (organizer)."""

    permission_classes = [IsAuthenticated]

    def _get(self, request, event_code, reference):
        event = _owned_event(request, event_code)
        if not event:
            return None
        return event.promo_links.filter(reference=reference).first()

    def patch(self, request, event_code, reference):
        link = self._get(request, event_code, reference)
        if not link:
            return _not_found()
        if "is_active" in request.data:
            link.is_active = str(request.data["is_active"]).lower() in ("1", "true", "yes")
        if request.data.get("name"):
            link.name = str(request.data["name"])[:120]
        link.save()
        return Response(_promo_stats(link))

    def delete(self, request, event_code, reference):
        link = self._get(request, event_code, reference)
        if not link:
            return _not_found()
        if link.bookings.exists():
            # Keep the history; just stop the link.
            link.is_active = False
            link.save(update_fields=["is_active", "updated_at"])
        else:
            link.delete()
        return Response(status=204)


class PromoLinkOpenView(APIView):
    """
    POST /api/v1/events/promo/<code>/ : the site calls this when someone opens /e/<code>.
    Counts the click and says which event to show. The site keeps the code and sends it
    as `promo` when the person books.
    """

    permission_classes = [AllowAny]
    throttle_scope = "booking"

    def post(self, request, code):
        link = PromoLink.objects.select_related("event").filter(code=code, is_active=True).first()
        if not link or not link.event.is_published:
            return Response({"error": "This link has expired."}, status=404)
        PromoLink.objects.filter(pk=link.pk).update(clicks=link.clicks + 1)
        return Response({"event_code": link.event.event_code, "promo": link.code})


# ---- Waitlist ------------------------------------------------------------------


class WaitlistView(APIView):
    """
    POST /api/v1/events/<code>/waitlist/ {name, phone, email?, ticket_type?} (anyone,
    only while the event or ticket type is sold out).
    GET  /api/v1/events/<code>/waitlist/ (organizer): the list.
    """

    throttle_scope = "booking"

    def get_permissions(self):
        return [AllowAny()] if self.request.method == "POST" else [IsAuthenticated()]

    def get(self, request, event_code):
        event = _owned_event(request, event_code)
        if not event:
            return _not_found()
        return Response(
            [
                {
                    "reference": w.reference,
                    "name": w.name,
                    "phone": w.phone,
                    "email": w.email,
                    "ticket_type": w.ticket_type.name if w.ticket_type else None,
                    "created_at": w.created_at,
                    "notified_at": w.notified_at,
                    "notify_status": w.notify_status,
                }
                for w in event.waitlist.select_related("ticket_type")
            ]
        )

    def post(self, request, event_code):
        event = Event.objects.filter(event_code=event_code, is_published=True).first()
        if not event:
            return _not_found()
        name = str(request.data.get("name", "")).strip()[:255]
        phone = _kenyan_phone(request.data.get("phone"))
        if not name or not phone:
            return Response(
                {"error": "Enter your name and a Kenyan mobile number, e.g. 0712345678."},
                status=400,
            )
        ticket_type = None
        code = request.data.get("ticket_type")
        if code:
            ticket_type = event.ticket_types.filter(ticket_type_code=code).first()
            if not ticket_type:
                return Response({"ticket_type": "Unknown ticket type."}, status=400)
            if ticket_type.status == "ON_SALE":
                return Response({"error": "These tickets are on sale. Buy them now."}, status=400)
        elif any(t.status == "ON_SALE" for t in event.ticket_types.all()):
            return Response({"error": "Tickets are on sale. Buy them now."}, status=400)
        # Unique constraints treat an empty ticket type as different each time, so check first.
        earlier = WaitlistEntry.objects.filter(event=event, ticket_type=ticket_type, phone=phone)
        if earlier.filter(notified_at__isnull=False).exists():
            # Told before and the tickets went again: wait for the next return.
            earlier.update(notified_at=None, notify_status="")
        elif not earlier.exists():
            try:
                WaitlistEntry.objects.create(
                    event=event,
                    ticket_type=ticket_type,
                    name=name,
                    phone=phone,
                    email=(request.data.get("email") or None),
                )
            except IntegrityError:
                pass  # already waiting: same answer
        return Response(
            {"message": "You're on the list. We'll send you a WhatsApp message if tickets come back."},
            status=201,
        )


class WaitlistNotifyView(APIView):
    """POST /api/v1/events/<code>/waitlist/notify/ (organizer): tell everyone waiting now."""

    permission_classes = [IsAuthenticated]

    def post(self, request, event_code):
        event = _owned_event(request, event_code)
        if not event:
            return _not_found()
        from notifications.extra import notify_waitlist_entry

        sent = 0
        for entry in event.waitlist.filter(notified_at__isnull=True):
            notify_waitlist_entry(entry)
            sent += 1
        return Response({"notified": sent})


# ---- Gate staff -------------------------------------------------------------------


def _new_staff_pin(event):
    for _ in range(50):
        pin = "".join(secrets.choice(GATE_PIN_ALPHABET) for _ in range(6))
        if not event.gate_staff.filter(pin=pin).exists() and pin != (event.gate_passcode or ""):
            return pin
    raise RuntimeError("Could not make a gate PIN")


def _staff_row(staff, checked_in=None):
    return {
        "reference": staff.reference,
        "name": staff.name,
        "phone": staff.phone,
        "pin": staff.pin,
        "is_active": staff.is_active,
        "checked_in": checked_in if checked_in is not None else staff.checked_in_tickets.count(),
        "created_at": staff.created_at,
    }


class GateStaffListCreateView(APIView):
    """GET/POST /api/v1/events/<code>/gate-staff/ (organizer). Each person gets a 6-character PIN."""

    permission_classes = [IsAuthenticated]

    def get(self, request, event_code):
        event = _owned_event(request, event_code)
        if not event:
            return _not_found()
        staff = event.gate_staff.annotate(n=Count("checked_in_tickets"))
        return Response([_staff_row(s, s.n) for s in staff])

    def post(self, request, event_code):
        event = _owned_event(request, event_code)
        if not event:
            return _not_found()
        name = str(request.data.get("name", "")).strip()[:120]
        if not name:
            return Response({"name": "Enter the person's name."}, status=400)
        staff = GateStaff.objects.create(
            event=event,
            name=name,
            phone=str(request.data.get("phone", ""))[:25],
            pin=_new_staff_pin(event),
        )
        return Response(_staff_row(staff, 0), status=201)


class GateStaffDetailView(APIView):
    """PATCH {is_active, name, new_pin} / DELETE /api/v1/events/<code>/gate-staff/<reference>/."""

    permission_classes = [IsAuthenticated]

    def _get(self, request, event_code, reference):
        event = _owned_event(request, event_code)
        if not event:
            return None
        return event.gate_staff.filter(reference=reference).first()

    def patch(self, request, event_code, reference):
        staff = self._get(request, event_code, reference)
        if not staff:
            return _not_found()
        if "is_active" in request.data:
            staff.is_active = str(request.data["is_active"]).lower() in ("1", "true", "yes")
        if request.data.get("name"):
            staff.name = str(request.data["name"])[:120]
        if str(request.data.get("new_pin", "")).lower() in ("1", "true", "yes"):
            staff.pin = _new_staff_pin(staff.event)
        staff.save()
        return Response(_staff_row(staff))

    def delete(self, request, event_code, reference):
        staff = self._get(request, event_code, reference)
        if not staff:
            return _not_found()
        # Keep the check-in history: switch the PIN off instead of deleting.
        staff.is_active = False
        staff.save(update_fields=["is_active", "updated_at"])
        return Response(status=204)


# ---- Sales report ---------------------------------------------------------------------


def build_report(event):
    from bookings.models import Booking, RefundRequest
    from events.settlement_views import calculate_event_settlement
    from tickets.models import Ticket

    paid = Booking.objects.filter(
        ticket_type__event=event, payment_status="COMPLETED", requires_review=False
    )
    tickets = Ticket.objects.filter(ticket_type__event=event, booking__payment_status="COMPLETED")
    by_type = []
    for tt in event.ticket_types.all():
        agg = paid.filter(ticket_type=tt).aggregate(n=Sum("quantity"), revenue=Sum("amount"))
        t_qs = tickets.filter(ticket_type=tt, is_void=False)
        by_type.append(
            {
                "name": tt.name,
                "price": float(tt.price),
                "sold": agg["n"] or 0,
                "people": t_qs.count(),
                "checked_in": t_qs.filter(is_used=True).count(),
                "revenue": float(agg["revenue"] or 0),
            }
        )
    coupons = [
        {"code": c.code, "uses": c.usage_count, "tickets": c.tickets_sold}
        for c in event.coupons.all()
    ]
    links = [_promo_stats(link) for link in event.promo_links.all()]
    staff = [
        {"name": s.name, "checked_in": s.n}
        for s in event.gate_staff.annotate(n=Count("checked_in_tickets"))
    ]
    settlement = calculate_event_settlement(event)
    refunds = RefundRequest.objects.filter(booking__ticket_type__event=event)
    payouts = PayoutRequest.objects.filter(event=event).order_by("created_at")
    live_tickets = tickets.filter(is_void=False)
    return {
        "event": {
            "event_code": event.event_code,
            "name": event.name,
            "start_date": event.start_date,
            "venue": event.venue,
            "town": event.town,
            "organizer": event.company.name,
        },
        "generated_at": timezone.now(),
        "totals": {
            "bookings": paid.count(),
            "tickets": live_tickets.count(),
            "checked_in": live_tickets.filter(is_used=True).count(),
            "gross_sales": settlement["gross_sales"],
            "platform_fee_percent": settlement["platform_fee_percent"],
            "platform_fee": settlement["platform_fee_amount"],
            "net": settlement["net_event_revenue"],
            "paid_out": settlement["disbursed_amount"],
            "pending_payouts": settlement["pending_amount"],
            "balance": settlement["withdrawable_balance"],
            "refunded": float(
                refunds.filter(status="REFUNDED").aggregate(t=Sum("amount"))["t"] or Decimal("0")
            ),
        },
        "ticket_types": by_type,
        "coupons": coupons,
        "promo_links": links,
        "gate_staff": staff,
        "payouts": [
            {
                "date": p.created_at,
                "amount": float(p.amount_requested),
                "status": p.status,
                "automatic": p.is_automatic,
                "mpesa_reference": p.mpesa_transaction_id,
            }
            for p in payouts
        ],
    }


class EventReportView(APIView):
    """GET /api/v1/events/<code>/report/ (JSON) or ?export=csv (organizer)."""

    permission_classes = [IsAuthenticated]

    def get(self, request, event_code):
        event = _owned_event(request, event_code)
        if not event:
            return _not_found()
        report = build_report(event)
        if request.query_params.get("export") != "csv":
            return Response(report)

        response = HttpResponse(content_type="text/csv")
        safe = re.sub(r"[^A-Za-z0-9-]+", "-", event.name)[:40]
        response["Content-Disposition"] = f'attachment; filename="sales-report-{safe}.csv"'
        w = csv.writer(response)
        t = report["totals"]
        w.writerow(["Sales report", event.name, event.event_code])
        w.writerow(["Date", event.start_date, "Venue", event.venue])
        w.writerow([])
        w.writerow(["Totals"])
        for label, key in [
            ("Paid bookings", "bookings"),
            ("Tickets (people)", "tickets"),
            ("Checked in", "checked_in"),
            ("Ticket sales (KES)", "gross_sales"),
            ("Commission %", "platform_fee_percent"),
            ("Commission (KES)", "platform_fee"),
            ("Net to organizer (KES)", "net"),
            ("Paid out (KES)", "paid_out"),
            ("Payouts waiting (KES)", "pending_payouts"),
            ("Balance (KES)", "balance"),
            ("Refunded (KES)", "refunded"),
        ]:
            w.writerow([label, t[key]])
        w.writerow([])
        w.writerow(["Ticket type", "Price", "Sold", "People", "Checked in", "Sales (KES)"])
        for row in report["ticket_types"]:
            w.writerow([row["name"], row["price"], row["sold"], row["people"], row["checked_in"], row["revenue"]])
        if report["promo_links"]:
            w.writerow([])
            w.writerow(["Promo link", "Code", "Clicks", "Bookings", "Tickets", "Sales (KES)"])
            for row in report["promo_links"]:
                w.writerow([row["name"], row["code"], row["clicks"], row["bookings"], row["tickets"], row["revenue"]])
        if report["coupons"]:
            w.writerow([])
            w.writerow(["Promo code", "Uses", "Tickets"])
            for row in report["coupons"]:
                w.writerow([row["code"], row["uses"], row["tickets"]])
        if report["gate_staff"]:
            w.writerow([])
            w.writerow(["Gate staff", "Checked in"])
            for row in report["gate_staff"]:
                w.writerow([row["name"], row["checked_in"]])
        if report["payouts"]:
            w.writerow([])
            w.writerow(["Payout date", "Amount (KES)", "Status", "Automatic", "M-Pesa ref"])
            for row in report["payouts"]:
                w.writerow([row["date"], row["amount"], row["status"], "Yes" if row["automatic"] else "No", row["mpesa_reference"] or ""])
        return response


# ---------------------------------------------------------------------------
# Cancellation and refund policy templates
# ---------------------------------------------------------------------------


def _policy_row(t):
    return {
        "reference": t.reference,
        "name": t.name,
        "summary": "",
        "content": t.content,
        "is_builtin": False,
        "updated_at": t.updated_at,
    }


def _clean_policy(request, partial=False):
    errors, data = {}, {}
    if "name" in request.data or not partial:
        name = str(request.data.get("name", "")).strip()[:120]
        if not name:
            errors["name"] = "Give the policy a name."
        data["name"] = name
    if "content" in request.data or not partial:
        content = request.data.get("content")
        if isinstance(content, str):
            try:
                content = json.loads(content)
            except ValueError:
                pass
        if not isinstance(content, dict) or not content.get("content"):
            errors["content"] = "Write the policy first."
        data["content"] = content
    return data, errors


class PolicyTemplateListCreateView(APIView):
    """
    GET  /api/v1/events/policy-templates/  Sherehe's samples, then the organizer's own.
    POST {name, content}                    save the organizer's own for reuse.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        builtin = [
            {
                "reference": f"sherehe-{t['key']}",
                "name": t["name"],
                "summary": t["summary"],
                "content": t["content"],
                "is_builtin": True,
            }
            for t in BUILTIN_POLICIES
        ]
        own = [_policy_row(t) for t in PolicyTemplate.objects.filter(manager=request.user)]
        return Response({"sherehe": builtin, "mine": own})

    def post(self, request):
        data, errors = _clean_policy(request)
        if errors:
            return Response(errors, status=400)
        existing = PolicyTemplate.objects.filter(manager=request.user, name__iexact=data["name"]).first()
        if existing:
            # Saving under a name you already use updates that policy.
            existing.content = data["content"]
            existing.save(update_fields=["content", "updated_at"])
            return Response(_policy_row(existing))
        if PolicyTemplate.objects.filter(manager=request.user).count() >= 50:
            return Response({"name": "You can keep up to 50 saved policies. Delete one first."}, status=400)
        t = PolicyTemplate.objects.create(manager=request.user, **data)
        return Response(_policy_row(t), status=201)


class PolicyTemplateDetailView(APIView):
    """PATCH {name?, content?} or DELETE /api/v1/events/policy-templates/<reference>/ (own only)."""

    permission_classes = [IsAuthenticated]

    def _get(self, request, reference):
        return PolicyTemplate.objects.filter(manager=request.user, reference=reference).first()

    def patch(self, request, reference):
        t = self._get(request, reference)
        if not t:
            return Response({"error": "Policy not found"}, status=status.HTTP_404_NOT_FOUND)
        data, errors = _clean_policy(request, partial=True)
        if errors:
            return Response(errors, status=400)
        if "name" in data and (
            PolicyTemplate.objects.filter(manager=request.user, name__iexact=data["name"]).exclude(pk=t.pk).exists()
        ):
            return Response({"name": "You already have a policy with this name."}, status=400)
        for k, v in data.items():
            setattr(t, k, v)
        t.save()
        return Response(_policy_row(t))

    def delete(self, request, reference):
        t = self._get(request, reference)
        if not t:
            return Response({"error": "Policy not found"}, status=status.HTTP_404_NOT_FOUND)
        t.delete()
        return Response(status=204)
