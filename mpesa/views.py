import hmac
import logging

from django.conf import settings
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from bookings.models import Booking
from bookings.payments import amount_to_charge, confirm_payment, mark_payment_failed
from mpesa import daraja
from mpesa.models import MpesaBody
from notifications.phone import is_kenyan_mobile, normalize_phone_e164

logger = logging.getLogger(__name__)


class MpesaPaymentCreateView(APIView):
    """
    Start an M-Pesa STK push for a booking.
    Endpoint: POST /api/v1/mpesa/pay/  {"booking_code": "...", "phone_number": "07..."}
    """

    permission_classes = [AllowAny]
    throttle_scope = "mpesa_pay"

    def post(self, request, *args, **kwargs):
        booking_code = (request.data.get("booking_code") or "").strip()
        phone_number = normalize_phone_e164(request.data.get("phone_number"))

        if not booking_code:
            return Response({"error": "Booking code is required"}, status=status.HTTP_400_BAD_REQUEST)
        if not is_kenyan_mobile(phone_number):
            return Response(
                {"error": "Enter a Safaricom number, e.g. 0712345678 or 254712345678."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        booking = (
            Booking.objects.select_related("ticket_type", "ticket_type__event")
            .filter(booking_code=booking_code)
            .first()
        )
        if not booking:
            return Response({"error": "Booking not found"}, status=status.HTTP_404_NOT_FOUND)

        if booking.payment_status == "COMPLETED":
            if booking.amount == 0:
                # Free tickets are confirmed when booked; answer the old pay call the same way.
                return Response(
                    {"free": True, "customer_message": "Your free tickets are confirmed."},
                    status=status.HTTP_200_OK,
                )
            return Response({"error": "Booking already paid"}, status=status.HTTP_400_BAD_REQUEST)

        # A FAILED payment can be retried while the booking still holds its seats.
        if booking.status != "PENDING" or booking.payment_status not in ("PENDING", "FAILED"):
            return Response(
                {"error": "This booking can no longer be paid. Please make a new booking."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if booking.is_hold_expired:
            return Response(
                {
                    "error": "This booking expired because it wasn't paid within "
                    f"{settings.PAYMENT_TIMEOUT_MINUTES} minutes. Please make a new booking."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        amount = amount_to_charge(booking)
        if amount <= 0:
            # Free ticket (free tier or 100% coupon): no M-Pesa needed.
            booking, _ = confirm_payment(
                booking.pk, amount_paid=0, method="Free", description="Free ticket"
            )
            return Response(
                {"free": True, "customer_message": "Your free tickets are confirmed."},
                status=status.HTTP_200_OK,
            )

        if not daraja.credentials_configured():
            logger.error("M-Pesa is off: set %s on the API service", ", ".join(daraja.missing_settings()))
            return Response(
                {"error": "Payments are temporarily unavailable. Please try again later."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        try:
            data = daraja.stk_push(
                amount=amount, phone=phone_number, account_reference=booking.booking_code
            )
        except daraja.DarajaError as exc:
            logger.error("STK push failed for %s: %s", booking.booking_code, exc)
            return Response(
                {"error": "Could not reach M-Pesa. Please try again."},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        logger.info("M-Pesa STK push response for %s: %s", booking.booking_code, data)
        if str(data.get("ResponseCode")) != "0":
            return Response(
                {"error": data.get("errorMessage") or data.get("ResponseDescription") or "STK push failed"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        Booking.objects.filter(pk=booking.pk).update(
            checkout_request_id=data.get("CheckoutRequestID"),
            callback_url="(secret)",
            payment_method="M-Pesa STK Push",
            mpesa_phone_number=phone_number,
            amount_charged=amount,
            stk_requested_at=timezone.now(),
            payment_status="PENDING",
            payment_status_description="Waiting for M-Pesa PIN",
            updated_at=timezone.now(),
        )
        return Response(
            {
                "response_description": data.get("ResponseDescription"),
                "customer_message": data.get("CustomerMessage"),
            },
            status=status.HTTP_200_OK,
        )


def _metadata(stk_callback, name):
    for item in stk_callback.get("CallbackMetadata", {}).get("Item", []) or []:
        if item.get("Name") == name:
            return item.get("Value")
    return None


def _client_ip(request):
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    return (forwarded.split(",")[0].strip() if forwarded else "") or request.META.get(
        "REMOTE_ADDR", ""
    )


class MpesaCallbackView(APIView):
    """
    Safaricom posts the STK result here. Protections:
    1. The URL contains MPESA_CALLBACK_SECRET (any other path is rejected).
    2. Optional IP allow-list (MPESA_ALLOWED_CALLBACK_IPS).
    3. A success is only honoured after Daraja's STK Query confirms it
       (MPESA_VERIFY_WITH_QUERY) and the amount matches what was charged.
    4. Processing is idempotent: duplicate callbacks change nothing.
    """

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = []

    def post(self, request, secret=None, *args, **kwargs):
        expected = settings.MPESA_CALLBACK_SECRET
        if not expected or not secret or not hmac.compare_digest(str(secret), expected):
            logger.warning("[MPESA CALLBACK] Rejected: bad secret from %s", _client_ip(request))
            return Response(status=status.HTTP_404_NOT_FOUND)

        allowed = settings.MPESA_ALLOWED_CALLBACK_IPS
        if allowed and _client_ip(request) not in allowed:
            logger.warning("[MPESA CALLBACK] Rejected: IP %s not allowed", _client_ip(request))
            return Response(status=status.HTTP_403_FORBIDDEN)

        body = request.data
        if not isinstance(body, dict) or not body:
            return Response(status=status.HTTP_400_BAD_REQUEST)

        MpesaBody.objects.create(body=body)  # raw copy for audits (admin only)

        stk_callback = body.get("Body", {}).get("stkCallback", {}) or {}
        checkout_request_id = stk_callback.get("CheckoutRequestID")
        ack = {"ResultCode": 0, "ResultDesc": "Accepted"}
        if not checkout_request_id:
            return Response(ack, status=status.HTTP_200_OK)

        booking = Booking.objects.filter(checkout_request_id=checkout_request_id).first()
        if not booking:
            logger.error("[MPESA CALLBACK] No booking for CheckoutRequestID %s", checkout_request_id)
            return Response(ack, status=status.HTTP_200_OK)
        if booking.payment_status == "COMPLETED":
            return Response(ack, status=status.HTTP_200_OK)

        try:
            result_code = int(stk_callback.get("ResultCode"))
        except (TypeError, ValueError):
            result_code = -1

        if result_code != 0:
            mark_payment_failed(booking.pk, stk_callback.get("ResultDesc", "Payment failed"))
            logger.info("[MPESA CALLBACK] Booking %s failed: %s", booking.booking_code, result_code)
            return Response(ack, status=status.HTTP_200_OK)

        receipt = _metadata(stk_callback, "MpesaReceiptNumber")
        amount = _metadata(stk_callback, "Amount")
        payer = _metadata(stk_callback, "PhoneNumber")

        if settings.MPESA_VERIFY_WITH_QUERY:
            result = daraja.stk_query(checkout_request_id)
            if result.state == "FAILED":
                logger.error(
                    "[MPESA CALLBACK] Success callback for %s NOT confirmed by STK Query (%s). Ignored.",
                    booking.booking_code,
                    result.result_code,
                )
                mark_payment_failed(booking.pk, result.description or "Payment not confirmed")
                return Response(ack, status=status.HTTP_200_OK)
            if result.state == "PENDING":
                # Daraja couldn't confirm yet. Keep the details; run_worker retries the query.
                Booking.objects.filter(pk=booking.pk).update(
                    payment_status_description="Awaiting M-Pesa confirmation",
                    amount_paid=amount,
                    payment_account=str(payer) if payer else None,
                    confirmation_code=receipt,
                    updated_at=timezone.now(),
                )
                return Response(ack, status=status.HTTP_200_OK)

        confirm_payment(
            booking.pk, receipt=receipt, amount_paid=amount, payer_phone=payer
        )
        return Response(ack, status=status.HTTP_200_OK)
