from rest_framework import serializers

from shereheapi.media import MediaImageField
from django.contrib.auth import get_user_model
from rest_framework.validators import UniqueValidator
import secrets
import string
from django.utils import timezone
from accounts.utils import (
    send_password_reset_email,
    send_event_manager_account_created_email,
)

from accounts.validators import (
    validate_password_digit,
    validate_password_lowercase,
    validate_password_symbol,
    validate_password_uppercase,
)
from company.models import Company
from company.serializers import CompanySummarySerializer

User = get_user_model()


class BaseUserSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(
        required=True,
        validators=[UniqueValidator(queryset=User.objects.all())],
    )
    password = serializers.CharField(
        max_length=128,
        min_length=5,
        write_only=True,
        validators=[
            validate_password_digit,
            validate_password_uppercase,
            validate_password_symbol,
            validate_password_lowercase,
        ],
    )
    avatar = MediaImageField()
    companies = CompanySummarySerializer(many=True, read_only=True)

    class Meta:
        model = User
        fields = [
            "email",
            "password",
            "first_name",
            "last_name",
            "username",
            "avatar",
            "phone_number",
            "country",
            "is_event_manager",
            "is_premium",
            "is_staff",
            "is_active",
            "is_superuser",
            "is_verified_organizer",
            "payout_phone",
            "companies",
        ]
        # Role and approval flags can only be changed by platform admins (Django admin).
        read_only_fields = [
            "username",
            "is_event_manager",
            "is_premium",
            "is_staff",
            "is_active",
            "is_superuser",
            "is_verified_organizer",
            "payout_phone",
        ]

    ROLE_FIELDS = (
        "is_event_manager",
        "is_premium",
        "is_staff",
        "is_active",
        "is_superuser",
        "is_verified_organizer",
        "groups",
        "user_permissions",
    )

    def create_user(self, validated_data, role_field):
        for field in self.ROLE_FIELDS:
            validated_data.pop(field, None)
        user = User.objects.create_user(**validated_data)
        setattr(user, role_field, True)
        user.is_active = True
        user.save()
        return user

    def update(self, instance, validated_data):
        # Passwords change only through the password reset flow, never as plain text here.
        validated_data.pop("password", None)
        for field in self.ROLE_FIELDS:
            validated_data.pop(field, None)
        return super().update(instance, validated_data)

    def get_fields(self):
        fields = super().get_fields()
        # On updates the password field is not required (and is ignored).
        if self.instance is not None and "password" in fields:
            fields["password"].required = False
        return fields


# Accounts
class EventManagerSerializer(BaseUserSerializer):
    def create(self, validated_data):
        user = self.create_user(validated_data, "is_event_manager")
        send_event_manager_account_created_email(user)

        Company.objects.create(manager=user, name=f"{user.username}'s Company")
        return user


# Password Reset


MAX_RESET_ATTEMPTS = 5


class PasswordResetSerializer(serializers.Serializer):
    email = serializers.EmailField()

    def save(self):
        # Same response whether or not the account exists, so emails can't be enumerated.
        email = self.validated_data["email"]
        user = User.objects.filter(email__iexact=email).first()
        if not user:
            return
        from shereheapi.email_caps import allow_email

        if not allow_email("password_reset", user.email):
            return  # capped: same answer, no email (and the last code stays valid)

        # Generate 6-digit code
        alphabet = string.digits
        code = "".join(secrets.choice(alphabet) for _ in range(6))

        user.password_reset_code = code
        user.password_reset_code_created_at = timezone.now()
        user.password_reset_attempts = 0
        user.save(
            update_fields=[
                "password_reset_code",
                "password_reset_code_created_at",
                "password_reset_attempts",
            ]
        )

        send_password_reset_email(user, code)


class PasswordResetConfirmSerializer(serializers.Serializer):
    email = serializers.EmailField()
    code = serializers.CharField(max_length=6)
    password = serializers.CharField(
        max_length=128,
        min_length=5,
        write_only=True,
        validators=[
            validate_password_digit,
            validate_password_uppercase,
            validate_password_symbol,
            validate_password_lowercase,
        ],
    )

    def validate(self, attrs):
        email = attrs.get("email")
        code = attrs.get("code")

        invalid = serializers.ValidationError({"code": "Invalid or expired reset code."})
        user = User.objects.filter(email__iexact=email).first()
        if not user or not user.password_reset_code:
            raise invalid

        if user.password_reset_attempts >= MAX_RESET_ATTEMPTS:
            # Too many wrong guesses: the code is burnt and a new one must be requested.
            user.password_reset_code = None
            user.save(update_fields=["password_reset_code"])
            raise invalid

        if not secrets.compare_digest(str(user.password_reset_code), str(code)):
            user.password_reset_attempts += 1
            user.save(update_fields=["password_reset_attempts"])
            raise invalid

        # Check expiration (15 minutes)
        if user.password_reset_code_created_at:
            created_at = user.password_reset_code_created_at
            if timezone.now() > created_at + timezone.timedelta(minutes=15):
                raise invalid
        else:
            raise invalid

        attrs["user"] = user
        return attrs

    def save(self):
        user = self.validated_data["user"]
        password = self.validated_data["password"]

        user.set_password(password)
        user.password_reset_code = None
        user.password_reset_code_created_at = None
        user.password_reset_attempts = 0
        user.save()
        # Log out every existing session/token after a password reset.
        from rest_framework.authtoken.models import Token

        Token.objects.filter(user=user).delete()
        return user
