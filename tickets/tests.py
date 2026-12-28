from unittest import mock

from django.test import TestCase

from bookings.models import Booking
from shereheapi.testutils import (
    client_for,
    make_event,
    make_organizer,
    make_ticket_type,
    test_settings,
)
from tickets.models import Ticket


@test_settings
class TicketAndGateTests(TestCase):
    def setUp(self):
        self.org, self.company = make_organizer()
        self.event = make_event(self.org, self.company)
        self.tt = make_ticket_type(self.event)
        self.booking = Booking.objects.create(
            ticket_type=self.tt, name="Buyer", phone="254712345678", quantity=2,
            payment_status="COMPLETED", status="CONFIRMED", mpesa_receipt_number="RCPT1",
        )
        self.t1 = Ticket.objects.create(booking=self.booking, ticket_type=self.tt)
        self.t2 = Ticket.objects.create(booking=self.booking, ticket_type=self.tt)
        self.gate = client_for()
        self.gate.credentials(HTTP_X_GATE_PASSCODE=self.event.gate_passcode)
        self.scan_url = f"/api/v1/events/{self.event.event_code}/scan/"

    def test_each_ticket_has_its_own_signed_qr(self):
        self.assertNotEqual(self.t1.qr_payload, self.t2.qr_payload)
        self.assertNotIn("None", self.t1.qr_payload)
        code, signed = Ticket.parse_qr_payload(self.t1.qr_payload)
        self.assertEqual((code, signed), (self.t1.ticket_code, True))
        forged = f"SHT1.{self.t1.ticket_code}.0000000000000000"
        self.assertEqual(Ticket.parse_qr_payload(forged), (None, True))

    def test_qr_png_and_ticket_page_routes(self):
        r = client_for().get(f"/api/v1/tickets/{self.t1.reference}/qr.png")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "image/png")
        r = client_for().get(f"/api/v1/tickets/{self.t1.reference}/")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["qr_code"].endswith(f"/tickets/{self.t1.reference}/qr.png"))

    def test_scan_qr_admits_once(self):
        r = self.gate.post(self.scan_url, {"qr_data": self.t1.qr_payload}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        r = self.gate.post(self.scan_url, {"qr_data": self.t1.qr_payload}, format="json")
        self.assertEqual(r.status_code, 409)

    def test_forged_qr_not_found(self):
        r = self.gate.post(
            self.scan_url, {"qr_data": f"SHT1.{self.t1.ticket_code}.0000000000000000"}, format="json"
        )
        self.assertEqual(r.status_code, 404)

    def test_pin_in_query_string_is_ignored_and_wrong_pins_lock_out(self):
        from django.core.cache import cache

        cache.clear()
        url = f"/api/v1/events/{self.event.event_code}/gate-stats/"
        r = client_for().get(url, {"gate_passcode": self.event.gate_passcode})
        self.assertEqual(r.status_code, 403)
        bad = client_for()
        bad.credentials(HTTP_X_GATE_PASSCODE="SH-WRONG")
        for _ in range(10):
            bad.get(url)
        # Now even the right PIN from the same IP is refused for a while.
        r = self.gate.get(url)
        self.assertEqual(r.status_code, 403)
        cache.clear()

    def test_gate_staff_dont_see_pin_or_receipts(self):
        from django.core.cache import cache

        cache.clear()
        r = self.gate.get(f"/api/v1/events/{self.event.event_code}/gate-stats/")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("gate_passcode", r.json())
        r = self.gate.get(f"/api/v1/events/{self.event.event_code}/attendees/", {"q": "Buyer"})
        self.assertIsNone(r.json()["results"][0]["mpesa_receipt"])

    def test_organizer_ticket_list(self):
        r = client_for(self.org).get("/api/v1/tickets/")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["count"], 2)


@test_settings
class DeliveryTests(TestCase):
    def setUp(self):
        org, company = make_organizer()
        event = make_event(org, company)
        tt = make_ticket_type(event)
        self.booking = Booking.objects.create(
            ticket_type=tt, name="Buyer", phone="254712345678", quantity=1,
            payment_status="COMPLETED", status="CONFIRMED", email="b@example.com",
        )
        Ticket.objects.create(booking=self.booking, ticket_type=tt)

    def _resp(self, status, body):
        r = mock.Mock(status_code=status, text=str(body))
        r.json.return_value = body
        return r

    @mock.patch("bookings.utils.send_booking_confirmation_email", return_value={"id": "e"})
    @mock.patch("notifications.ljk.requests.post")
    def test_whatsapp_template_via_ljk(self, post, _email):
        from notifications.service import process_delivery, queue_ticket_delivery

        post.return_value = self._resp(201, {"success": True, "reference": "LJK1"})
        with mock.patch("notifications.service.transaction.on_commit", lambda fn: None):
            d = queue_ticket_delivery(self.booking)
        d = process_delivery(d.pk)
        self.assertEqual(d.status, "SENT")
        self.assertEqual(d.whatsapp_status, "SENT")
        self.assertEqual(post.call_count, 1)
        kwargs = post.call_args.kwargs
        self.assertTrue(post.call_args.args[0].endswith("/api/v1/integrations/dispatch/single/"))
        self.assertEqual(kwargs["headers"]["X-API-Key"], "ljk_test_abc")
        self.assertEqual(kwargs["json"]["channel"], "WHATSAPP")
        self.assertEqual(kwargs["json"]["template_name"], "sherehe_ticket_confirmed")
        self.assertEqual(len(kwargs["json"]["template_variables"]), 6)
        self.assertFalse(kwargs["json"]["respect_opt_out"])

    @mock.patch("bookings.utils.send_booking_confirmation_email", return_value={"id": "e"})
    @mock.patch("notifications.ljk.requests.post")
    def test_no_sms_when_whatsapp_fails_email_is_the_backup(self, post, email):
        from notifications.service import process_delivery, queue_ticket_delivery

        post.return_value = self._resp(502, {"success": False, "error": "131026 not on WhatsApp"})
        with mock.patch("notifications.service.transaction.on_commit", lambda fn: None):
            d = queue_ticket_delivery(self.booking)
        d = process_delivery(d.pk)
        self.assertEqual(post.call_count, 1)  # WhatsApp only, never SMS
        self.assertFalse(post.call_args.kwargs["json"]["sms_fallback"])
        self.assertEqual(d.whatsapp_status, "FAILED")
        self.assertEqual(d.sms_status, "SKIPPED")
        self.assertEqual(d.email_status, "SENT")
        self.assertEqual(d.status, "SENT")
        email.assert_called_once()

    @mock.patch("bookings.utils.send_booking_confirmation_email", return_value=None)
    @mock.patch("notifications.ljk.requests.post")
    def test_retries_when_whatsapp_and_email_both_fail(self, post, _email):
        from notifications.service import process_delivery, queue_ticket_delivery

        post.return_value = self._resp(502, {"success": False, "error": "gateway down"})
        with mock.patch("notifications.service.transaction.on_commit", lambda fn: None):
            d = queue_ticket_delivery(self.booking)
        d = process_delivery(d.pk)
        self.assertEqual(d.status, "PENDING")  # will be retried by the worker
        self.assertEqual(d.sms_status, "SKIPPED")
        self.assertIsNotNone(d.next_attempt_at)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(post.call_args.kwargs["json"]["channel"], "WHATSAPP")

    @mock.patch("bookings.utils.send_booking_confirmation_email", return_value=None)
    @mock.patch("notifications.ljk.requests.post")
    def test_gives_up_when_template_rejected_and_no_email(self, post, _email):
        from notifications.service import process_delivery, queue_ticket_delivery

        self.booking.email = ""
        self.booking.save(update_fields=["email"])
        post.return_value = self._resp(400, {"success": False, "error": "template not found"})
        with mock.patch("notifications.service.transaction.on_commit", lambda fn: None):
            d = queue_ticket_delivery(self.booking)
        d = process_delivery(d.pk)
        self.assertEqual(d.status, "FAILED")
        self.assertEqual(d.email_status, "SKIPPED")
