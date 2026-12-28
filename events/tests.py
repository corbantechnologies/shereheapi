from decimal import Decimal
from unittest import mock

from django.test import TestCase

from bookings.models import Booking
from events.models import PayoutRequest
from shereheapi.testutils import (
    client_for,
    make_event,
    make_organizer,
    make_ticket_type,
    test_settings,
)


@test_settings
@mock.patch("resend.Emails.send", return_value={"id": "x"})
class OwnershipTests(TestCase):
    def setUp(self):
        self.org, self.company = make_organizer("org@example.com")
        self.other, self.other_company = make_organizer("other@example.com")
        self.event = make_event(self.org, self.company)
        self.tt = make_ticket_type(self.event, price=1000, quantity=100)

    def test_other_organizer_cannot_edit_or_delete_ticket_type(self, _s):
        c = client_for(self.other)
        r = c.patch(f"/api/v1/tickettypes/{self.tt.ticket_type_code}/", {"price": "1.00"}, format="json")
        self.assertEqual(r.status_code, 403)
        r = c.delete(f"/api/v1/tickettypes/{self.tt.ticket_type_code}/")
        self.assertEqual(r.status_code, 403)
        self.tt.refresh_from_db()
        self.assertEqual(self.tt.price, Decimal("1000"))

    def test_other_organizer_cannot_add_ticket_type_or_coupon_or_event(self, _s):
        c = client_for(self.other)
        r = c.post(
            "/api/v1/tickettypes/",
            {"event": self.event.event_code, "name": "Hack", "price": "1"},
            format="json",
        )
        self.assertEqual(r.status_code, 400)
        r = c.post(
            "/api/v1/coupons/",
            {"event": self.event.event_code, "discount_type": "PERCENTAGE", "discount_value": "100"},
            format="json",
        )
        self.assertEqual(r.status_code, 400)
        r = c.post(
            "/api/v1/events/",
            {
                "company": self.company.company_code,
                "name": "Squat",
                "start_date": "2099-01-01",
                "venue": "X",
            },
            format="json",
        )
        self.assertEqual(r.status_code, 400)

    def test_new_events_get_the_commission_from_the_terms(self, _s):
        c = client_for(self.org)
        body = {"company": self.company.company_code, "start_date": "2099-01-01", "venue": "X"}
        r = c.post("/api/v1/events/", {**body, "name": "Standard"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(Decimal(str(r.json()["platform_fee_percent"])), Decimal("10.00"))
        self.org.is_premium = True
        self.org.save(update_fields=["is_premium"])
        r = c.post("/api/v1/events/", {**body, "name": "Premium"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(Decimal(str(r.json()["platform_fee_percent"])), Decimal("5.00"))

    def test_platform_fee_and_gate_pin_are_read_only(self, _s):
        c = client_for(self.org)
        old_pin = self.event.gate_passcode
        r = c.patch(
            f"/api/v1/events/{self.event.event_code}/",
            {"platform_fee_percent": "0", "gate_passcode": "SH-1"},
            format="json",
        )
        self.assertEqual(r.status_code, 200, r.content)
        self.event.refresh_from_db()
        self.assertEqual(self.event.platform_fee_percent, Decimal("10.00"))
        self.assertEqual(self.event.gate_passcode, old_pin)
        self.assertEqual(len(old_pin), 11)  # SH- + 8 characters

    def test_public_event_hides_coupons(self, _s):
        from coupons.models import Coupon
        import datetime

        Coupon.objects.create(
            manager=self.org, event=self.event, discount_value=10, valid_from=datetime.date.today(), code="SECRET"
        )
        r = client_for().get(f"/api/v1/events/{self.event.event_code}/")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("coupons", r.json())
        self.assertNotIn("SECRET", r.content.decode())
        r = client_for().get("/api/v1/coupons/")
        self.assertIn(r.status_code, (401, 403))

    def test_unverified_organizer_cannot_publish(self, _s):
        newbie, company = make_organizer("new@example.com", verified=False)
        event = make_event(newbie, company, published=False)
        r = client_for(newbie).patch(
            f"/api/v1/events/{event.event_code}/", {"is_published": True}, format="json"
        )
        self.assertEqual(r.status_code, 400)

    def test_delete_event_closes_it(self, _s):
        r = client_for(self.org).delete(f"/api/v1/events/{self.event.event_code}/")
        self.assertEqual(r.status_code, 204)
        self.event.refresh_from_db()
        self.assertTrue(self.event.is_closed)
        self.assertFalse(self.event.is_published)

    def test_platform_stats_route_reachable(self, _s):
        admin, _ = make_organizer("admin@example.com")
        admin.is_staff = admin.is_superuser = True
        admin.save()
        r = client_for(admin).get("/api/v1/events/platform-stats/")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIn("platform_fee_earned", r.json())


@test_settings
class PayoutTests(TestCase):
    def setUp(self):
        self.org, self.company = make_organizer()
        self.event = make_event(self.org, self.company)
        self.tt = make_ticket_type(self.event, price=1000)
        Booking.objects.create(
            ticket_type=self.tt, name="A", phone="254700000001", quantity=10,
            payment_status="COMPLETED", status="CONFIRMED",
        )

    def test_payout_needs_verified_phone_and_respects_balance(self):
        c = client_for(self.org)
        url = f"/api/v1/events/{self.event.event_code}/payout-request/"
        r = c.post(url, {"amount": "100"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["code"], "payout_phone_unverified")

        from django.utils import timezone

        self.org.payout_phone = "254700000009"
        self.org.payout_phone_verified_at = timezone.now()
        self.org.save()
        # 10 x 1000 = 10,000 gross, 10% fee -> 9,000 withdrawable
        self.assertEqual(c.post(url, {"amount": "9001"}, format="json").status_code, 400)
        r = c.post(url, {"amount": "9000", "phone_number": "254711111111"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        payout = PayoutRequest.objects.get()
        self.assertEqual(payout.payout_phone, "254700000009")  # never the number in the request
        self.assertEqual(c.post(url, {"amount": "1"}, format="json").status_code, 400)

    def test_payout_state_machine(self):
        admin, _ = make_organizer("admin@example.com")
        admin.is_staff = True
        admin.save()
        payout = PayoutRequest.objects.create(
            event=self.event, company=self.company, amount_requested=10,
            net_payout_amount=10, payout_phone="254700000009", status="REJECTED",
        )
        r = client_for(admin).patch(
            f"/api/v1/events/payouts/{payout.reference}/",
            {"action": "DISBURSE", "mpesa_transaction_id": "ABC"},
            format="json",
        )
        self.assertEqual(r.status_code, 400)
