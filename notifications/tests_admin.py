"""Sherehe admin deliveries page: list problems, read LJK status, resend."""

from unittest import mock

from django.test import TestCase, override_settings

from events.tests_features import paid_booking
from notifications import ljk
from notifications.models import TicketDelivery
from shereheapi.testutils import client_for, make_event, make_organizer, make_ticket_type, test_settings


@test_settings
@override_settings(
    LJK_TICKET_TEMPLATE_NAME="sherehe_ticket_confirmed",
    MARKETING_AGENCY_API_URL="https://ljk.test",
    MARKETING_AGENCY_API_KEY="ljk_test_x",
)
@mock.patch("notifications.service.transaction.on_commit", lambda fn: None)
@mock.patch("django.db.transaction.on_commit", lambda fn: None)
class AdminDeliveryTests(TestCase):
    def setUp(self):
        self.org, self.company = make_organizer()
        self.event = make_event(self.org, self.company)
        self.tt = make_ticket_type(self.event, price=500, quantity=10)
        self.admin, _ = make_organizer(email="admin@test.local")
        self.admin.is_superuser = True
        self.admin.save()
        self.a = client_for(self.admin)

    def test_lists_failures_reads_ljk_and_resends(self):
        bad = ljk.SendResult(False, "Template language en does not exist", status_code=400, retryable=False)
        with mock.patch("notifications.ljk.send_whatsapp_template", return_value=bad):
            booking = paid_booking(self.tt, phone="254712345678")
            from notifications.service import process_delivery

            process_delivery(TicketDelivery.objects.get(booking=booking).pk)
        d = TicketDelivery.objects.get(booking=booking)
        self.assertEqual(d.whatsapp_status, "FAILED")

        self.assertEqual(client_for(self.org).get("/api/v1/notifications/deliveries/").status_code, 403)
        data = self.a.get("/api/v1/notifications/deliveries/").json()
        self.assertEqual(data["config"]["ticket_template"], "sherehe_ticket_confirmed")
        row = data["results"][0]
        self.assertIn("Template language", row["last_error"])
        self.assertEqual(data["counts"]["whatsapp_failed"], 1)

        fake = mock.Mock(status_code=200, json=lambda: {"status": "FAILED", "failure_reason": "131026 not on WhatsApp"})
        with mock.patch("notifications.ljk.requests.get", return_value=fake) as get:
            live = self.a.get(f"/api/v1/notifications/deliveries/{booking.reference}/whatsapp/").json()
        self.assertEqual(live["failure_reason"], "131026 not on WhatsApp")
        self.assertIn(f"TKT-WA-{booking.reference}", get.call_args.args[0])

        with mock.patch("notifications.ljk.send_whatsapp_template", return_value=ljk.SendResult(True)):
            r = self.a.post(
                f"/api/v1/notifications/deliveries/{booking.reference}/resend/", {"channel": "whatsapp"}, format="json"
            )
        self.assertEqual(r.json()["whatsapp_status"], "SENT")
