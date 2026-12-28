"""Tests for the browse, selling, buyer and organizer features (Dec 2026)."""

import datetime
from decimal import Decimal
from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone

from bookings.models import Booking, RefundRequest
from bookings.payments import confirm_payment
from events.models import EventReminder, GateStaff, PayoutRequest, PromoLink, WaitlistEntry
from shereheapi.testutils import (
    client_for,
    make_event,
    make_organizer,
    make_ticket_type,
    test_settings,
)
from tickets.models import Ticket


def paid_booking(tt, quantity=1, phone="254712345678", **kw):
    b = Booking.objects.create(
        ticket_type=tt,
        name=kw.pop("name", "Buyer"),
        phone=phone,
        email=kw.pop("email", None),
        quantity=quantity,
        amount=tt.price * quantity,
        **kw,
    )
    confirm_payment(b.pk, receipt=f"R{b.pk}X", amount_paid=b.amount)
    b.refresh_from_db()
    return b


@test_settings
@mock.patch("notifications.service.transaction.on_commit", lambda fn: None)
@mock.patch("django.db.transaction.on_commit", lambda fn: None)
class FeatureTests(TestCase):
    def setUp(self):
        self.org, self.company = make_organizer()
        self.event = make_event(self.org, self.company, category="Music", town="Nairobi")
        self.tt = make_ticket_type(self.event, price=1000, quantity=10)
        self.anon = client_for()
        self.c = client_for(self.org)

    # --- browse ---------------------------------------------------------------
    def test_filters_meta_and_organizer_page(self):
        other = make_event(self.org, self.company, name="Sermon", category="Church & Gospel", town="Kisumu")
        make_ticket_type(other, price=0)
        r = self.anon.get("/api/v1/events/?category=Music")
        self.assertEqual([e["event_code"] for e in r.json()["results"]], [self.event.event_code])
        r = self.anon.get("/api/v1/events/?town=Kisumu")
        self.assertEqual([e["event_code"] for e in r.json()["results"]], [other.event_code])
        meta = self.anon.get("/api/v1/events/meta/").json()
        music = next(c for c in meta["categories"] if c["name"] == "Music")
        self.assertEqual(music["count"], 1)
        page = self.anon.get(f"/api/v1/company/public/{self.company.company_code}/").json()
        self.assertEqual(len(page["upcoming"]), 2)
        self.assertEqual(self.anon.get("/api/v1/events/sitemap/").status_code, 200)

    def test_category_and_town_must_be_from_the_lists(self):
        r = self.c.patch(f"/api/v1/events/{self.event.event_code}/", {"category": "Raves"}, format="json")
        self.assertEqual(r.status_code, 400)
        r = self.c.patch(f"/api/v1/events/{self.event.event_code}/", {"town": "Atlantis"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_only_superusers_feature_events(self):
        url = f"/api/v1/events/{self.event.event_code}/feature/"
        self.assertEqual(self.c.post(url, {"is_featured": True}, format="json").status_code, 403)
        self.org.is_superuser = True
        self.org.save()
        self.assertEqual(self.c.post(url, {"is_featured": True, "featured_rank": 1}, format="json").status_code, 200)
        r = self.anon.get("/api/v1/events/?featured=1")
        self.assertEqual(len(r.json()["results"]), 1)

    # --- buying -----------------------------------------------------------------
    def test_free_rsvp_confirms_without_mpesa(self):
        free = make_ticket_type(self.event, name="Free", price=0)
        r = self.anon.post(
            "/api/v1/bookings/create/event/",
            {"name": "A", "phone": "0712345678", "ticket_type": free.ticket_type_code, "quantity": 2},
            format="json",
        )
        self.assertEqual(r.status_code, 201, r.content)
        b = Booking.objects.get(ticket_type=free)
        self.assertEqual(b.payment_status, "COMPLETED")
        self.assertEqual(b.tickets.count(), 2)

    def test_group_ticket_issues_one_ticket_per_person(self):
        table = make_ticket_type(self.event, name="Table of 10", price=10000, group_size=10)
        b = paid_booking(table, quantity=1)
        self.assertEqual(b.tickets.count(), 10)

    def test_promo_link_counts_clicks_and_sales(self):
        r = self.c.post(f"/api/v1/events/{self.event.event_code}/promo-links/", {"name": "Wanjiku"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        code = r.json()["code"]
        opened = self.anon.post(f"/api/v1/events/promo/{code}/").json()
        self.assertEqual(opened["event_code"], self.event.event_code)
        r = self.anon.post(
            "/api/v1/bookings/create/event/",
            {"name": "A", "phone": "0712345678", "ticket_type": self.tt.ticket_type_code, "quantity": 1, "promo": code},
            format="json",
        )
        self.assertEqual(r.status_code, 201, r.content)
        b = Booking.objects.get()
        confirm_payment(b.pk, receipt="RX1", amount_paid=b.amount)
        stats = self.c.get(f"/api/v1/events/{self.event.event_code}/promo-links/").json()[0]
        self.assertEqual((stats["clicks"], stats["bookings"], stats["tickets"]), (1, 1, 1))

    def test_waitlist_only_when_sold_out_and_notifies(self):
        url = f"/api/v1/events/{self.event.event_code}/waitlist/"
        r = self.anon.post(url, {"name": "W", "phone": "0711111111"}, format="json")
        self.assertEqual(r.status_code, 400)  # tickets are on sale
        self.tt.quantity_available = 1
        self.tt.save()
        paid_booking(self.tt)
        self.tt.refresh_from_db()
        self.assertEqual(self.tt.status, "SOLD_OUT")
        r = self.anon.post(url, {"name": "W", "phone": "0711111111"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.anon.post(url, {"name": "W", "phone": "0711111111"}, format="json")  # twice = once
        self.assertEqual(WaitlistEntry.objects.count(), 1)
        self.assertEqual(len(self.c.get(url).json()), 1)
        # Tickets come back: the worker tells the list once.
        self.tt.quantity_available = 5
        self.tt.save()
        with mock.patch("notifications.extra._whatsapp", return_value="SENT") as wa:
            from notifications.extra import notify_waitlists

            notify_waitlists()
            notify_waitlists()
        self.assertEqual(wa.call_count, 1)
        self.assertIsNotNone(WaitlistEntry.objects.get().notified_at)

    # --- after buying --------------------------------------------------------------
    def test_transfer_gives_new_code_and_old_one_stops(self):
        b = paid_booking(self.tt)
        ticket = b.tickets.get()
        old_code, old_ref = ticket.ticket_code, ticket.reference
        r = self.anon.post(
            f"/api/v1/tickets/{old_ref}/transfer/",
            {"name": "Friend", "phone": "0722222222"},
            format="json",
        )
        self.assertEqual(r.status_code, 200, r.content)
        ticket.refresh_from_db()
        self.assertNotEqual(ticket.ticket_code, old_code)
        self.assertNotEqual(ticket.reference, old_ref)
        self.assertEqual(ticket.holder_name, "Friend")
        # The old link no longer finds the ticket.
        r = self.anon.post(f"/api/v1/tickets/{old_ref}/transfer/", {"name": "X", "phone": "0733333333"}, format="json")
        self.assertEqual(r.status_code, 404)

    def test_day_before_reminder_once_per_booking(self):
        self.event.start_date = timezone.localdate() + datetime.timedelta(days=1)
        self.event.save()
        paid_booking(self.tt)
        from notifications import extra

        noon = timezone.localtime().replace(hour=12)
        with mock.patch.object(extra.timezone, "localtime", return_value=noon), mock.patch(
            "notifications.extra._whatsapp", return_value="SENT"
        ) as wa:
            extra.send_day_before_reminders()
            extra.send_day_before_reminders()
        self.assertEqual(wa.call_count, 1)
        self.assertEqual(EventReminder.objects.count(), 1)

    def test_refund_request_approve_and_mark_refunded(self):
        b = paid_booking(self.tt, quantity=2)
        r = self.anon.post(f"/api/v1/bookings/{b.reference}/refund-request/", {"reason": "Sick"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        again = self.anon.post(f"/api/v1/bookings/{b.reference}/refund-request/", {"reason": "Sick"}, format="json")
        self.assertEqual(again.status_code, 400)
        ref = r.json()["reference"]
        self.assertEqual(len(self.c.get("/api/v1/bookings/refunds/").json()), 1)
        r = self.c.post(f"/api/v1/bookings/refunds/{ref}/decide/", {"decision": "approve"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(all(t.is_void for t in b.tickets.all()))
        from events.settlement_views import calculate_event_settlement

        self.assertEqual(calculate_event_settlement(self.event)["gross_sales"], Decimal("0"))
        # Organizers can't mark the money as sent; Sherehe admins can.
        r = self.c.post(f"/api/v1/bookings/refunds/{ref}/refunded/", {"mpesa_reference": "QX1"}, format="json")
        self.assertEqual(r.status_code, 403)
        self.org.is_superuser = True
        self.org.save()
        r = self.c.post(f"/api/v1/bookings/refunds/{ref}/refunded/", {"mpesa_reference": "QX1"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(RefundRequest.objects.get().status, "REFUNDED")
        b.refresh_from_db()
        self.assertEqual(b.payment_status, "REVERSED")

    def test_void_ticket_is_refused_at_the_gate(self):
        b = paid_booking(self.tt)
        ticket = b.tickets.get()
        ticket.is_void = True
        ticket.save()
        r = self.c.post(
            f"/api/v1/events/{self.event.event_code}/manual-checkin/",
            {"ticket_reference": ticket.reference},
            format="json",
        )
        self.assertFalse(r.json().get("success", False), r.content)
        ticket.refresh_from_db()
        self.assertFalse(ticket.is_used)

    # --- organizer tools -------------------------------------------------------------
    def test_gate_staff_pin_checks_in_and_is_recorded(self):
        r = self.c.post(f"/api/v1/events/{self.event.event_code}/gate-staff/", {"name": "Otieno"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        pin = r.json()["pin"]
        b = paid_booking(self.tt)
        ticket = b.tickets.get()
        r = self.anon.post(
            f"/api/v1/events/{self.event.event_code}/manual-checkin/",
            {"ticket_reference": ticket.reference},
            format="json",
            HTTP_X_GATE_PASSCODE=pin,
        )
        self.assertEqual(r.status_code, 200, r.content)
        ticket.refresh_from_db()
        self.assertTrue(ticket.is_used)
        self.assertEqual(ticket.checked_in_by_staff.name, "Otieno")
        # A switched-off PIN stops working.
        staff = GateStaff.objects.get()
        self.c.delete(f"/api/v1/events/{self.event.event_code}/gate-staff/{staff.reference}/")
        r = self.anon.get(f"/api/v1/events/{self.event.event_code}/gate-stats/", HTTP_X_GATE_PASSCODE=pin)
        self.assertIn(r.status_code, (401, 403))

    def test_sales_report_json_and_csv(self):
        paid_booking(self.tt, quantity=3)
        r = self.c.get(f"/api/v1/events/{self.event.event_code}/report/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["totals"]["tickets"], 3)
        r = self.c.get(f"/api/v1/events/{self.event.event_code}/report/?export=csv")
        self.assertEqual(r["Content-Type"], "text/csv")
        self.assertIn(b"Regular", r.content)
        other, _ = make_organizer("x@example.com")
        self.assertEqual(client_for(other).get(f"/api/v1/events/{self.event.event_code}/report/").status_code, 404)

    @override_settings(AUTO_PAYOUTS_ENABLED=True)
    def test_automatic_payouts_friday_and_threshold(self):
        from events.payout_runs import create_automatic_payouts

        self.org.payout_phone = "254712345678"
        self.org.payout_phone_verified_at = timezone.now()
        self.org.save()
        paid_booking(self.tt, quantity=2)
        friday = timezone.localtime().replace(hour=13)
        while friday.weekday() != 4:
            friday += datetime.timedelta(days=1)
        thursday = friday - datetime.timedelta(days=1)
        self.assertEqual(create_automatic_payouts(thursday), 0)
        self.assertEqual(create_automatic_payouts(friday), 1)
        self.assertEqual(create_automatic_payouts(friday), 0)  # one per Friday
        p = PayoutRequest.objects.get()
        self.assertTrue(p.is_automatic)
        self.assertEqual(p.amount_requested, Decimal("1800.00"))  # 2000 less 10%
        # A big balance is paid out on any day.
        big = make_ticket_type(self.event, name="VVIP", price=60000)
        paid_booking(big, quantity=2)
        with self.settings(AUTO_PAYOUT_THRESHOLD=100000):
            self.assertEqual(create_automatic_payouts(thursday + datetime.timedelta(days=7)), 1)


POLICY = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "No refunds."}]}]}


@test_settings
@mock.patch("notifications.service.transaction.on_commit", lambda fn: None)
@mock.patch("django.db.transaction.on_commit", lambda fn: None)
class PolicyAndSpeedTests(TestCase):
    def setUp(self):
        self.org, self.company = make_organizer()
        self.event = make_event(self.org, self.company)
        self.tt = make_ticket_type(self.event, price=1000, quantity=500)
        self.anon = client_for()
        self.c = client_for(self.org)

    def test_policy_templates_samples_and_own(self):
        url = "/api/v1/events/policy-templates/"
        self.assertEqual(self.anon.get(url).status_code, 401)
        data = self.c.get(url).json()
        self.assertGreaterEqual(len(data["sherehe"]), 4)
        self.assertEqual(data["mine"], [])
        self.assertEqual(self.c.post(url, {"name": "", "content": POLICY}, format="json").status_code, 400)
        r = self.c.post(url, {"name": "Our usual", "content": POLICY}, format="json")
        self.assertEqual(r.status_code, 201)
        ref = r.json()["reference"]
        # Same name again updates instead of making a second copy.
        self.assertEqual(self.c.post(url, {"name": "our usual", "content": POLICY}, format="json").status_code, 200)
        self.assertEqual(len(self.c.get(url).json()["mine"]), 1)
        # Another organizer can't see or change it.
        other, _ = make_organizer(email="other@test.local")
        oc = client_for(other)
        self.assertEqual(oc.get(url).json()["mine"], [])
        self.assertEqual(oc.delete(f"{url}{ref}/").status_code, 404)
        r = self.c.patch(f"{url}{ref}/", {"name": "Renamed"}, format="json")
        self.assertEqual(r.json()["name"], "Renamed")
        self.assertEqual(self.c.delete(f"{url}{ref}/").status_code, 204)

    def test_lists_stay_fast_with_many_bookings(self):
        for i in range(30):
            paid_booking(self.tt, quantity=2, phone=f"2547000000{i:02d}")
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        for client, url in [
            (self.anon, "/api/v1/events/"),
            (self.c, "/api/v1/events/"),
            (self.c, f"/api/v1/company/{self.company.reference}/"),
            (self.c, f"/api/v1/auth/{self.org.username}/"),
        ]:
            with CaptureQueriesContext(connection) as q:
                r = client.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertLess(len(q), 20, f"{url} ran {len(q)} queries")
        # Buyers never see other people's bookings or tickets in the list.
        row = self.anon.get("/api/v1/events/").json()["results"][0]
        self.assertNotIn("tickets", row)
        self.assertNotIn("bookings", row["ticket_types"][0])

    def test_public_list_cache_clears_when_an_event_changes(self):
        before = self.anon.get("/api/v1/events/").json()["results"][0]["name"]
        self.event.name = "Renamed event"
        self.event.save()
        after = self.anon.get("/api/v1/events/").json()["results"][0]["name"]
        self.assertNotEqual(before, after)
        self.assertEqual(after, "Renamed event")
