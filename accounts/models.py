from django.contrib.auth.models import (
    AbstractBaseUser,
    BaseUserManager,
    PermissionsMixin,
)
from django.db import models
from cloudinary.models import CloudinaryField

from accounts.abstracts import TimeStampedModel, UniversalIdModel, ReferenceModel
from accounts.utils import generate_username


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError("The Email field must be set")
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_event_manager", True)

        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True.")
        if extra_fields.get("is_event_manager") is not True:
            raise ValueError("Superuser must have is_event_manager=True.")

        return self.create_user(email, password, **extra_fields)


class User(
    AbstractBaseUser,
    PermissionsMixin,
    TimeStampedModel,
    UniversalIdModel,
    ReferenceModel,
):
    email = models.EmailField(unique=True)
    username = models.CharField(
        max_length=255, unique=True, default=generate_username, editable=False
    )
    first_name = models.CharField(max_length=255)
    last_name = models.CharField(max_length=255)
    avatar = CloudinaryField("avatar", null=True, blank=True)

    # Address
    phone_number = models.CharField(max_length=255, blank=True, null=True)
    country = models.CharField(max_length=255)

    # Password Reset
    password_reset_code = models.CharField(max_length=6, blank=True, null=True)
    password_reset_code_created_at = models.DateTimeField(blank=True, null=True)
    password_reset_attempts = models.PositiveSmallIntegerField(default=0)

    # Roles
    is_event_manager = models.BooleanField(default=False)
    is_staff = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    is_superuser = models.BooleanField(default=False)

    # Organizer approval (KYC). Set by a platform admin after checking ID, KRA PIN
    # and payout details. Required to publish events and request payouts.
    is_verified_organizer = models.BooleanField(
        default=False,
        help_text="Approved by an admin to publish events and receive payouts.",
    )

    # Payout phone, confirmed by a WhatsApp code before it can receive payouts
    payout_phone = models.CharField(max_length=20, blank=True, null=True)
    payout_phone_verified_at = models.DateTimeField(blank=True, null=True)
    payout_phone_pending = models.CharField(max_length=20, blank=True, null=True)
    payout_otp_hash = models.CharField(max_length=128, blank=True, null=True)
    payout_otp_created_at = models.DateTimeField(blank=True, null=True)
    payout_otp_attempts = models.PositiveSmallIntegerField(default=0)

    # Business
    is_premium = models.BooleanField(
        default=False, help_text="Is the user a premium user?"
    )

    objects = UserManager()

    REQUIRED_FIELDS = ["password", "first_name", "last_name"]
    USERNAME_FIELD = "email"

    class Meta:
        verbose_name = "User"
        verbose_name_plural = "Users"
        ordering = ["-created_at"]

    def __str__(self):
        return self.email

    def get_full_name(self):
        return f"{self.first_name} {self.last_name}"

    def get_short_name(self):
        return self.first_name
