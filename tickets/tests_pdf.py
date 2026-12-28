"""Tickets PDF download and the branded emails."""

from unittest import mock

from django.test import TestCase

from bookings.models import Booking
from shereheapi.testutils import client_for, make_event, make_organizer, make_ticket_type, test_settings
from tickets.models import Ticket


@test_settings
class TicketsPdfAndEmailTests(TestCase):
    def setUp(self):
        self.org, self.company = make_organizer()
        self.event = make_event(self.org, self.company)
        self.tt = make_ticket_type(self.event)
        self.booking = Booking.objects.create(
            ticket_type=self.tt, name="Wanjiku Kamau", phone="254712345678", email="w@example.com",
            quantity=3, payment_status="COMPLETED", status="CONFIRMED", mpesa_receipt_number="RCPT1",
        )
        self.tickets = [Ticket.objects.create(booking=self.booking, ticket_type=self.tt) for _ in range(3)]

    def test_pdf_has_one_page_per_held_ticket(self):
        Ticket.objects.filter(pk=self.tickets[2].pk).update(is_void=True)
        r = client_for().get(f"/api/v1/bookings/{self.booking.reference}/tickets.pdf")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertIn("attachment;", r["Content-Disposition"])
        self.assertTrue(r.content.startswith(b"%PDF"))
        self.assertEqual(r.content.count(b"/Type /Page\n") or r.content.count(b"/Type /Page "), 2)

    def test_pdf_needs_a_paid_booking(self):
        Booking.objects.filter(pk=self.booking.pk).update(payment_status="PENDING")
        r = client_for().get(f"/api/v1/bookings/{self.booking.reference}/tickets.pdf")
        self.assertEqual(r.status_code, 404)

    @mock.patch("resend.Emails.send", return_value={"id": "x"})
    def test_confirmation_email_has_qr_codes_and_pdf(self, send):
        from bookings.utils import send_booking_confirmation_email

        self.assertEqual(send_booking_confirmation_email("w@example.com", self.booking), {"id": "x"})
        params = send.call_args.args[0]
        self.assertEqual(params["subject"], f"Your tickets for {self.event.name}")
        self.assertIn("Hi Wanjiku", params["html"])
        for t in self.tickets:
            self.assertIn(t.ticket_code, params["html"])
            self.assertIn(t.qr_code_url, params["html"])
        self.assertNotIn("Description:", params["html"])
        self.assertEqual(params["attachments"][0]["filename"], f"sherehe-tickets-{self.booking.reference}.pdf")

    @mock.patch("resend.Emails.send", return_value={"id": "x"})
    def test_reset_email_uses_the_layout(self, send):
        from accounts.utils import send_password_reset_email

        send_password_reset_email(self.org, "482913")
        page = send.call_args.args[0]["html"]
        self.assertIn("482913", page)
        self.assertIn("sherehe<span", page)
