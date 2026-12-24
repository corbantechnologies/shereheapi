import datetime

from django.test import TestCase

from shereheapi.testutils import client_for, make_event, make_organizer, make_ticket_type, test_settings


@test_settings
class CouponTests(TestCase):
    def setUp(self):
        self.org, self.company = make_organizer()
        self.event = make_event(self.org, self.company)
        self.tt = make_ticket_type(self.event, price=1000)

    def test_percentage_over_100_rejected(self):
        r = client_for(self.org).post(
            "/api/v1/coupons/",
            {"event": self.event.event_code, "discount_type": "PERCENTAGE", "discount_value": "150"},
            format="json",
        )
        self.assertEqual(r.status_code, 400)

    def test_validate_shows_per_ticket_price(self):
        c = client_for(self.org)
        r = c.post(
            "/api/v1/coupons/",
            {"event": self.event.event_code, "discount_type": "FIXED", "discount_value": "200", "code": "TWOH"},
            format="json",
        )
        self.assertEqual(r.status_code, 201, r.content)
        r = client_for().post(
            "/api/v1/coupons/validate/",
            {"code": "TWOH", "event_code": self.event.event_code, "ticket_type_code": self.tt.ticket_type_code},
            format="json",
        )
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["final_price"], 800.0)
