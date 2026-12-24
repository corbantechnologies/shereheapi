import datetime
from decimal import Decimal
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from bookings.models import Booking
from coupons.models import Coupon
from mpesa.daraja import QueryResult
from notifications.models import TicketDelivery
from shereheapi.testutils import (
    client_for,
    make_event,
    make_organizer,
    make_ticket_type,
    test_settings,
)
from tickets.models import Ticket

CALLBACK = "/api/v1/mpesa/callback/cb-secret-123/"


def callback_body(checkout_id, result_code=0, amount=2000, receipt="RKT123ABC"):
    cb = {"CheckoutRequestID": checkout_id, "ResultCode": result_code, "ResultDesc": "x"}
    if result_code == 0:
        cb["CallbackMetadata"] = {
            "Item": [
                {"Name": "Amount", "Value": amount},
                {"Name": "MpesaReceiptNumber", "Value": receipt},
                {"Name": "PhoneNumber", "Value": 254712345678},
            ]
        }
    return {"Body": {"stkCallback": cb}}


@test_settings
@mock.patch("notifications.service.transaction.on_commit", lambda fn: None)
class BookingAndPaymentTests(TestCase):
    def setUp(self):
        self.org, self.company = make_organizer()
        self.event = make_event(self.org, self.company)
        self.tt = make_ticket_type(self.event, price=1000, quantity=4)
        self.c = client_for()

    def book(self, quantity=2, **extra):
        data = {
            "name": "Buyer",
            "phone": "0712345678",
            "ticket_type": self.tt.ticket_type_code,
            "quantity": quantity,
            **extra,
        }
        return self.c.post("/api/v1/bookings/create/event/", data, format="json")

    def pay(self, booking, checkout_id="ws_CO_1"):
        with mock.patch(
            "mpesa.daraja.stk_push",
            return_value={"ResponseCode": "0", "CheckoutRequestID": checkout_id},
        ):
            return self.c.post(
                "/api/v1/mpesa/pay/",
                {"booking_code": booking["booking_code"], "phone_number": "0712345678"},
                format="json",
            )

    def test_buyer_cannot_set_amount_or_status(self):
        r = self.book(amount="1", status="CONFIRMED", payment_status="COMPLETED")
        self.assertEqual(r.status_code, 201, r.content)
        b = Booking.objects.get()
        self.assertEqual(b.amount, Decimal("2000"))
        self.assertEqual(b.status, "PENDING")
        self.assertEqual(b.phone, "254712345678")

    def test_forged_callback_is_rejected(self):
        b = self.book().json()
        self.pay(b)
        # Wrong secret path
        r = self.c.post("/api/v1/mpesa/callback/wrong/", callback_body("ws_CO_1"), format="json")
        self.assertEqual(r.status_code, 404)
        # Right path, but Daraja says the push was cancelled
        with mock.patch("mpesa.daraja.stk_query", return_value=QueryResult("FAILED", "1032")):
            self.c.post(CALLBACK, callback_body("ws_CO_1"), format="json")
        self.assertFalse(Ticket.objects.exists())
        self.assertEqual(Booking.objects.get().payment_status, "FAILED")

    def test_underpayment_is_flagged_not_ticketed(self):
        b = self.book().json()
        self.pay(b)
        with mock.patch("mpesa.daraja.stk_query", return_value=QueryResult("PAID", "0")):
            self.c.post(CALLBACK, callback_body("ws_CO_1", amount=1), format="json")
        booking = Booking.objects.get()
        self.assertTrue(booking.requires_review)
        self.assertFalse(Ticket.objects.exists())

    def test_successful_payment_issues_tickets_once(self):
        b = self.book().json()
        self.assertEqual(self.pay(b).status_code, 200)
        with mock.patch("mpesa.daraja.stk_query", return_value=QueryResult("PAID", "0")):
            for _ in range(3):  # Safaricom retries callbacks
                r = self.c.post(CALLBACK, callback_body("ws_CO_1"), format="json")
                self.assertEqual(r.status_code, 200)
        booking = Booking.objects.get()
        self.assertEqual(booking.payment_status, "COMPLETED")
        self.assertEqual(booking.mpesa_receipt_number, "RKT123ABC")
        self.assertEqual(Ticket.objects.count(), 2)
        self.assertEqual(TicketDelivery.objects.count(), 1)
        # Capacity is fixed: 2 of 4 sold leaves 2, and the type is still on sale.
        self.tt.refresh_from_db()
        self.assertEqual(self.tt.quantity_available, 4)
        self.assertEqual(self.tt.tickets_sold, 2)
        self.assertEqual(self.tt.status, "ON_SALE")

    def test_callback_get_is_gone(self):
        self.assertEqual(self.c.get(CALLBACK).status_code, 405)

    def test_holds_prevent_overselling(self):
        self.assertEqual(self.book(quantity=3).status_code, 201)
        r = self.book(quantity=2)  # only 1 left while the first buyer pays
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.book(quantity=1).status_code, 201)
        self.tt.refresh_from_db()
        self.assertEqual(self.tt.status, "SOLD_OUT")

    def test_expired_hold_releases_seats(self):
        self.book(quantity=4)
        Booking.objects.update(created_at=timezone.now() - datetime.timedelta(minutes=30))
        self.assertEqual(self.book(quantity=4).status_code, 201)

    def test_failed_payment_can_be_retried(self):
        b = self.book().json()
        self.pay(b)
        self.c.post(CALLBACK, callback_body("ws_CO_1", result_code=1032), format="json")
        booking = Booking.objects.get()
        self.assertEqual(booking.status, "PENDING")
        self.assertEqual(booking.payment_status, "FAILED")
        self.assertEqual(self.pay(b, "ws_CO_2").status_code, 200)

    def test_coupon_cannot_make_price_negative_and_free_booking_confirms(self):
        Coupon.objects.create(
            manager=self.org, event=self.event, discount_type="FIXED",
            discount_value=5000, valid_from=datetime.date.today(), code="BIG",
        )
        b = self.book(coupon="BIG").json()
        booking = Booking.objects.get()
        self.assertEqual(booking.amount, Decimal("0"))
        r = self.c.post(
            "/api/v1/mpesa/pay/",
            {"booking_code": b["booking_code"], "phone_number": "0712345678"},
            format="json",
        )
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()["free"])
        self.assertEqual(Ticket.objects.count(), 2)

    def test_price_change_does_not_reprice_paid_booking(self):
        b = self.book().json()
        self.pay(b)
        self.tt.price = 5
        self.tt.save()
        with mock.patch("mpesa.daraja.stk_query", return_value=QueryResult("PAID", "0")):
            self.c.post(CALLBACK, callback_body("ws_CO_1"), format="json")
        self.assertEqual(Booking.objects.get().amount, Decimal("2000"))

    def test_late_payment_after_expiry_is_reconciled(self):
        from bookings.reconcile import expire_unpaid_bookings, reconcile_pending_payments

        b = self.book().json()
        self.pay(b)
        Booking.objects.update(
            created_at=timezone.now() - datetime.timedelta(minutes=30),
            stk_requested_at=timezone.now() - datetime.timedelta(minutes=10),
        )
        expire_unpaid_bookings()
        # Still PENDING: the STK push is inside the reconcile window.
        self.assertEqual(Booking.objects.get().status, "PENDING")
        with mock.patch("mpesa.daraja.stk_query", return_value=QueryResult("PAID", "0")):
            stats = reconcile_pending_payments()
        self.assertEqual(stats["paid"], 1)
        self.assertEqual(Ticket.objects.count(), 2)

    def test_lead_only_with_consent(self):
        from leads.models import Lead

        self.book()
        self.assertEqual(Lead.objects.count(), 0)
        self.book(quantity=1, marketing_opt_in=True)
        self.assertEqual(Lead.objects.count(), 1)

    def test_organizer_booking_list_and_anonymous(self):
        self.book()
        self.assertIn(self.c.get("/api/v1/bookings/").status_code, (401, 403))
        r = client_for(self.org).get("/api/v1/bookings/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["count"], 1)
