from rest_framework import generics
from django.contrib.auth import get_user_model, authenticate
from rest_framework.permissions import AllowAny, IsAuthenticated, IsAdminUser
from rest_framework.authtoken.models import Token
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

from shereheapi.media import media_url

from accounts.serializers import (
    BaseUserSerializer,
    EventManagerSerializer,
    PasswordResetSerializer,
    PasswordResetConfirmSerializer,
)

User = get_user_model()

"""
Login View
"""


class TokenView(APIView):
    permission_classes = (AllowAny,)
    throttle_scope = "login"
    serializer_class = BaseUserSerializer

    def post(self, request):
        email = request.data.get("email")
        password = request.data.get("password")
        user = authenticate(email=email, password=password)
        if user:
            if user.is_active:
                token, created = Token.objects.get_or_create(user=user)
                user_details = {
                    "id": user.id,
                    "reference": user.reference,
                    "username": user.username,
                    "email": user.email,
                    "first_name": user.first_name,
                    "last_name": user.last_name,
                    "avatar": media_url(user.avatar),
                    "phone_number": user.phone_number,
                    "country": user.country,
                    "is_event_manager": user.is_event_manager,
                    "is_premium": user.is_premium,
                    "is_staff": user.is_staff,
                    "is_active": user.is_active,
                    "is_superuser": user.is_superuser,
                    "is_verified_organizer": user.is_verified_organizer,
                    "token": token.key,
                }
                return Response(user_details, status=status.HTTP_200_OK)

            else:
                return Response(
                    {"error": "User is not active"}, status=status.HTTP_401_UNAUTHORIZED
                )
        return Response(
            {"error": "Invalid credentials"}, status=status.HTTP_401_UNAUTHORIZED
        )


"""
Logout View
"""


class LogoutView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        request.auth.delete()
        return Response(status=status.HTTP_200_OK)


"""
Account Views
"""


class EventManagerCreateView(generics.CreateAPIView):
    permission_classes = (AllowAny,)
    throttle_scope = "login"
    serializer_class = EventManagerSerializer
    queryset = User.objects.all()


class EventManagerListView(generics.ListAPIView):
    # Contains emails and phone numbers: platform admins only.
    permission_classes = (IsAdminUser,)
    serializer_class = EventManagerSerializer
    queryset = User.objects.filter(is_event_manager=True)


class UserDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = (IsAuthenticated,)
    serializer_class = BaseUserSerializer
    queryset = User.objects.all()
    lookup_field = "username"

    def get_queryset(self):
        return self.queryset.filter(
            username=self.request.user.username
        ).prefetch_related("companies__company_events")


"""
Password Reset Views
"""


class PasswordResetRequestView(APIView):
    permission_classes = (AllowAny,)
    throttle_scope = "password_reset"
    serializer_class = PasswordResetSerializer

    def post(self, request):
        serializer = self.serializer_class(data=request.data)
        if serializer.is_valid():
            serializer.save()
            return Response(
                {
                    "message": "If an account exists for this email, a reset code has been sent."
                },
                status=status.HTTP_200_OK,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class PasswordResetConfirmView(APIView):
    permission_classes = (AllowAny,)
    # Wrong codes are also capped per account (5 tries) in the serializer.
    throttle_scope = "login"
    serializer_class = PasswordResetConfirmSerializer

    def post(self, request):
        serializer = self.serializer_class(data=request.data)
        if serializer.is_valid():
            serializer.save()
            return Response(
                {"message": "Password has been reset successfully."},
                status=status.HTTP_200_OK,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


"""
Payout phone verification
"""

PAYOUT_OTP_TTL_MINUTES = 10
PAYOUT_OTP_MAX_ATTEMPTS = 5


class PayoutPhoneRequestCodeView(APIView):
    """
    Send a 6-digit code to a new payout number by WhatsApp.
    Endpoint: POST /api/v1/auth/payout-phone/request/ {"phone_number": "07..."}
    """

    permission_classes = (IsAuthenticated,)
    throttle_scope = "otp"

    def post(self, request):
        import secrets

        from django.contrib.auth.hashers import make_password
        from django.utils import timezone
        from notifications.phone import is_kenyan_mobile, normalize_phone_e164
        from notifications.service import send_payout_code

        user = request.user
        if not (user.is_event_manager or user.is_superuser):
            return Response({"error": "Only organizers have payout numbers."}, status=403)
        phone = normalize_phone_e164(request.data.get("phone_number"))
        if not is_kenyan_mobile(phone):
            return Response(
                {"error": "Enter a Kenyan M-Pesa number, e.g. 0712345678."}, status=400
            )
        code = "".join(secrets.choice("0123456789") for _ in range(6))
        user.payout_phone_pending = phone
        user.payout_otp_hash = make_password(code)
        user.payout_otp_created_at = timezone.now()
        user.payout_otp_attempts = 0
        user.save(
            update_fields=[
                "payout_phone_pending",
                "payout_otp_hash",
                "payout_otp_created_at",
                "payout_otp_attempts",
            ]
        )
        result = send_payout_code(phone, code, f"{user.pk}-{int(user.payout_otp_created_at.timestamp())}")
        if not result.ok:
            return Response(
                {
                    "error": "We couldn't send the code by WhatsApp. Make sure this number "
                    "is on WhatsApp, then try again."
                },
                status=502,
            )
        return Response({"message": f"Code sent to {phone[:6]}***{phone[-3:]}."}, status=200)


class PayoutPhoneConfirmView(APIView):
    """
    Confirm the code and make the number the organizer's payout number.
    Endpoint: POST /api/v1/auth/payout-phone/confirm/ {"code": "123456"}
    """

    permission_classes = (IsAuthenticated,)
    throttle_scope = "login"

    def post(self, request):
        from datetime import timedelta

        from django.contrib.auth.hashers import check_password
        from django.utils import timezone

        user = request.user
        code = str(request.data.get("code") or "").strip()
        invalid = Response({"error": "Invalid or expired code."}, status=400)
        if not (user.payout_otp_hash and user.payout_phone_pending and user.payout_otp_created_at):
            return invalid
        if timezone.now() > user.payout_otp_created_at + timedelta(minutes=PAYOUT_OTP_TTL_MINUTES):
            return invalid
        if user.payout_otp_attempts >= PAYOUT_OTP_MAX_ATTEMPTS:
            user.payout_otp_hash = None
            user.save(update_fields=["payout_otp_hash"])
            return invalid
        if not check_password(code, user.payout_otp_hash):
            user.payout_otp_attempts += 1
            user.save(update_fields=["payout_otp_attempts"])
            return invalid

        user.payout_phone = user.payout_phone_pending
        user.payout_phone_verified_at = timezone.now()
        user.payout_phone_pending = None
        user.payout_otp_hash = None
        user.payout_otp_attempts = 0
        user.save(
            update_fields=[
                "payout_phone",
                "payout_phone_verified_at",
                "payout_phone_pending",
                "payout_otp_hash",
                "payout_otp_attempts",
            ]
        )
        return Response({"payout_phone": user.payout_phone}, status=200)
