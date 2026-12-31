from pathlib import Path
from datetime import timedelta

import dj_database_url
from corsheaders.defaults import default_headers
from decouple import config
from django.core.exceptions import ImproperlyConfigured

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent


# Quick-start development settings - unsuitable for production
# See https://docs.djangoproject.com/en/6.0/howto/deployment/checklist/

# SECURITY WARNING: keep the secret key used in production secret!
# SECURITY WARNING: don't run with debug turned on in production!
# DEBUG is off unless explicitly enabled, so a missing env var never exposes debug pages.
DEBUG = config("DEBUG", default=False, cast=bool)

# SECRET_KEY is required outside DEBUG. A dev-only key is used when DEBUG=True.
SECRET_KEY = config("SECRET_KEY", default="")
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = "django-insecure-dev-only-key-do-not-use-in-production"
    else:
        raise ImproperlyConfigured("SECRET_KEY must be set when DEBUG is False.")

ALLOWED_HOSTS = [
    h.strip()
    for h in config("ALLOWED_HOSTS", default="localhost,127.0.0.1").split(",")
    if h.strip()
]



# Application definition

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third party apps
    "rest_framework",
    "rest_framework.authtoken",
    "corsheaders",
    "storages",
    # Local apps
    "accounts",
    "company",
    "events",
    "tickettypes",
    "bookings",
    "tickets",
    "leads",
    "mpesa",
    "coupons",
    "notifications",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

# Only the frontend origins listed here may call the API from a browser.
CORS_ALLOWED_ORIGINS = [
    o.strip()
    for o in config(
        "CORS_ALLOWED_ORIGINS", default="http://localhost:3000,http://127.0.0.1:3000"
    ).split(",")
    if o.strip()
]
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_ALL_ORIGINS = False
CORS_ALLOW_HEADERS = default_headers + (
    "Access-Control-Allow-Origin",
    "Access-Control-Allow-Methods",
    "Access-Control-Allow-Credentials",
    "accept",
    "authorization",
    "content-type",
    "user-agent",
    "x-csrftoken",
    "x-requested-with",
    "x-gate-passcode",
)

CSRF_TRUSTED_ORIGINS = [
    o.strip()
    for o in config(
        "CSRF_TRUSTED_ORIGINS", default="http://localhost:3000,http://127.0.0.1:3000"
    ).split(",")
    if o.strip()
]

# HTTPS hardening (production only)
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = config("SECURE_SSL_REDIRECT", default=True, cast=bool)
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = config("SECURE_HSTS_SECONDS", default=60 * 60 * 24 * 30, cast=int)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_CONTENT_TYPE_NOSNIFF = True

AUTH_USER_MODEL = "accounts.User"

ROOT_URLCONF = "shereheapi.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "shereheapi.wsgi.application"


# Database
# https://docs.djangoproject.com/en/6.0/ref/settings/#databases

db_config = dj_database_url.config(
    default=config("DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}"),
    # Reuse database connections between requests instead of opening one per request.
    conn_max_age=config("DB_CONN_MAX_AGE", default=60, cast=int),
    conn_health_checks=True,
)
DATABASES = {"default": db_config}

# Cache. With REDIS_URL (a Railway Redis service) every web worker and the worker process
# share one cache: rate limits, the gate wrong-PIN lock, the M-Pesa token and the public
# events list. Without it each process keeps its own memory cache, which still works.
REDIS_URL = config("REDIS_URL", default="")
if REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
            "KEY_PREFIX": "sherehe",
            "TIMEOUT": 300,
        }
    }
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

# Seconds the public events list and its category/town counts may be served from cache.
PUBLIC_EVENTS_CACHE_SECONDS = config("PUBLIC_EVENTS_CACHE_SECONDS", default=60, cast=int)


# Password validation
# https://docs.djangoproject.com/en/6.0/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]


# Internationalization
# https://docs.djangoproject.com/en/6.0/topics/i18n/

LANGUAGE_CODE = "en-us"

TIME_ZONE = "Africa/Nairobi"

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/6.0/howto/static-files/

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "static"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}


REST_FRAMEWORK = {
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.AllowAny",
    ],
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework.authentication.TokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ),
    "DEFAULT_RENDERER_CLASSES": (
        ("rest_framework.renderers.JSONRenderer",)
        + (("rest_framework.renderers.BrowsableAPIRenderer",) if DEBUG else ())
    ),
    "TEST_REQUEST_RENDERER_CLASSES": (
        "rest_framework.renderers.MultiPartRenderer",
        "rest_framework.renderers.JSONRenderer",
    ),
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 500,
    "DEFAULT_FILTER_BACKENDS": ["django_filters.rest_framework.DjangoFilterBackend"],
    # Rate limits. Scoped rates apply to views that set throttle_scope.
    "DEFAULT_THROTTLE_CLASSES": [
        "shereheapi.throttling.RealAnonRateThrottle",
        "shereheapi.throttling.RealUserRateThrottle",
        "shereheapi.throttling.RealScopedRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": config("THROTTLE_ANON", default="120/min"),
        "user": config("THROTTLE_USER", default="300/min"),
        "login": config("THROTTLE_LOGIN", default="10/min"),
        "password_reset": config("THROTTLE_PASSWORD_RESET", default="5/hour"),
        "coupon_validate": config("THROTTLE_COUPON_VALIDATE", default="20/min"),
        "booking": config("THROTTLE_BOOKING", default="20/min"),
        "mpesa_pay": config("THROTTLE_MPESA_PAY", default="6/min"),
        "otp": config("THROTTLE_OTP", default="5/hour"),
    },
}

# Who is calling, for rate limits (shereheapi/client_ip.py). Railway's edge sets
# X-Real-IP and passes X-Forwarded-For through unchecked (callers can fake it),
# so on Railway the address comes from X-Real-IP. With Cloudflare in front set
# CLIENT_IP_HEADER=HTTP_CF_CONNECTING_IP. NUM_PROXIES only counts when no header is set.
ON_RAILWAY = bool(config("RAILWAY_ENVIRONMENT_NAME", default="") or config("RAILWAY_PROJECT_ID", default=""))
CLIENT_IP_HEADER = config("CLIENT_IP_HEADER", default="HTTP_X_REAL_IP" if ON_RAILWAY else "")
REST_FRAMEWORK["NUM_PROXIES"] = config("NUM_PROXIES", default=0, cast=int)

# Emails anyone can trigger without signing in (password reset): per address
# and overall hourly caps (shereheapi/email_caps.py).
EMAIL_CAP_PER_ADDRESS = config("EMAIL_CAP_PER_ADDRESS", default=3, cast=int)
EMAIL_CAP_PER_HOUR = config("EMAIL_CAP_PER_HOUR", default=200, cast=int)

# Uploaded images (event images, organizer logos and banners).
# With a Railway bucket (BUCKET, ENDPOINT, REGION, ACCESS_KEY_ID, SECRET_ACCESS_KEY, as the
# bucket provides them) files go to the bucket; without one they are kept on local disk.
# Railway buckets are private, so images are served at {BASE_URL}/media/<name>, which
# redirects to a short-lived signed link (see shereheapi/media.py).
MEDIA_ROOT = BASE_DIR / "media"
MAX_IMAGE_UPLOAD_MB = config("MAX_IMAGE_UPLOAD_MB", default=5, cast=int)
BUCKET = config("BUCKET", default="")
if BUCKET:
    STORAGES["default"] = {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "bucket_name": BUCKET,
            "endpoint_url": config("ENDPOINT", default="") or None,
            "region_name": config("REGION", default="auto"),
            "access_key": config("ACCESS_KEY_ID", default=""),
            "secret_key": config("SECRET_ACCESS_KEY", default=""),
            "addressing_style": config("BUCKET_ADDRESSING_STYLE", default="virtual"),
            "signature_version": "s3v4",
            "default_acl": None,
            "file_overwrite": False,
            "querystring_auth": True,
            "querystring_expire": 3600,
        },
    }

# Only used to move images that were uploaded to Cloudinary before Dec 2026 into storage
# (worker job "media"). Remove once the worker reports nothing left to move.
CLOUDINARY_NAME = config("CLOUDINARY_NAME", default="")

# Safaricom Mpesa Daraja API
MPESA_CONSUMER_KEY = config("MPESA_CONSUMER_KEY", default="")
MPESA_CONSUMER_SECRET = config("MPESA_CONSUMER_SECRET", default="")
MPESA_SHORTCODE = config("MPESA_SHORTCODE", default="")
MPESA_PASSKEY = config("MPESA_PASSKEY", default="")
MPESA_API_URL = config("MPESA_API_URL", default="https://sandbox.safaricom.co.ke")
# Long random secret that is part of the callback path. Safaricom calls
# {BASE_URL}/api/v1/mpesa/callback/<MPESA_CALLBACK_SECRET>/ and any other path is rejected.
MPESA_CALLBACK_SECRET = config("MPESA_CALLBACK_SECRET", default="")
# Optional comma-separated list of IPs allowed to post callbacks (Safaricom's published list).
# Empty = no IP check (the secret path and the STK Query check still apply).
MPESA_ALLOWED_CALLBACK_IPS = [
    ip.strip() for ip in config("MPESA_ALLOWED_CALLBACK_IPS", default="").split(",") if ip.strip()
]
# Confirm every successful callback with Daraja's STK Query API before issuing tickets.
MPESA_VERIFY_WITH_QUERY = config("MPESA_VERIFY_WITH_QUERY", default=True, cast=bool)

# Resend
RESEND_API_KEY = config("RESEND_API_KEY", default="")

# Bookings
# How long a PENDING booking holds its seats while the buyer pays.
PAYMENT_TIMEOUT_MINUTES = config("PAYMENT_TIMEOUT_MINUTES", default=15, cast=int)

# Organizers must be approved by an admin (User.is_verified_organizer) before they can
# publish events or request payouts.
REQUIRE_ORGANIZER_APPROVAL = config("REQUIRE_ORGANIZER_APPROVAL", default=True, cast=bool)

# Basic Settings
BASE_URL = config("BASE_URL", default="http://localhost:8000")
SITE_URL = config("SITE_URL", default="http://localhost:3000")
SUPPORT_EMAIL = config("SUPPORT_EMAIL", default="support@sherehe.co.ke")
SUPPORT_PHONE = config("SUPPORT_PHONE", default="+254700000000")

# LJK Marketing Agency developer API (WhatsApp only: ticket delivery and payout codes).
# Sherehe sends no SMS; the buyer's email (Resend) is the backup for tickets.
MARKETING_AGENCY_API_URL = config("MARKETING_AGENCY_API_URL", default="http://localhost:8001")
MARKETING_AGENCY_API_KEY = config("MARKETING_AGENCY_API_KEY", default="")  # ljk_live_... or ljk_test_...
# Approved WhatsApp Utility template for ticket confirmations. Empty = tickets go by
# email only (free-text WhatsApp is rejected by Meta outside a 24h session).
LJK_TICKET_TEMPLATE_NAME = config("LJK_TICKET_TEMPLATE_NAME", default="")
LJK_TICKET_TEMPLATE_LANGUAGE = config("LJK_TICKET_TEMPLATE_LANGUAGE", default="en_US")
# Approved WhatsApp Authentication template for payout-number codes.
LJK_OTP_TEMPLATE_NAME = config("LJK_OTP_TEMPLATE_NAME", default="")
LJK_OTP_TEMPLATE_LANGUAGE = config("LJK_OTP_TEMPLATE_LANGUAGE", default="en_US")
LJK_TIMEOUT_SECONDS = config("LJK_TIMEOUT_SECONDS", default=10, cast=int)
# Optional Utility templates. Empty = that message goes by email only.
# Reminder body: {{1}} name, {{2}} event, {{3}} date and time, {{4}} venue, {{5}} ticket link
LJK_REMINDER_TEMPLATE_NAME = config("LJK_REMINDER_TEMPLATE_NAME", default="")
# Waitlist body: {{1}} name, {{2}} event, {{3}} link to buy
LJK_WAITLIST_TEMPLATE_NAME = config("LJK_WAITLIST_TEMPLATE_NAME", default="")
LJK_EXTRA_TEMPLATE_LANGUAGE = config("LJK_EXTRA_TEMPLATE_LANGUAGE", default="en_US")
# Payouts: organizers request one and Sherehe approves and sends it. Optional (off by
# default): AUTO_PAYOUTS_ENABLED=True makes the worker also create requests every Friday
# after noon and when an event balance reaches AUTO_PAYOUT_THRESHOLD (still approved by Sherehe).
AUTO_PAYOUTS_ENABLED = config("AUTO_PAYOUTS_ENABLED", default=False, cast=bool)
AUTO_PAYOUT_THRESHOLD = config("AUTO_PAYOUT_THRESHOLD", default=100000, cast=int)

# Ticket deliveries that fail are retried by `python manage.py run_worker` up to this many times.
NOTIFICATION_MAX_ATTEMPTS = config("NOTIFICATION_MAX_ATTEMPTS", default=5, cast=int)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "simple": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"},
    },
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "simple"}},
    "root": {"handlers": ["console"], "level": config("LOG_LEVEL", default="INFO")},
    "loggers": {
        "django": {"handlers": ["console"], "level": "INFO", "propagate": False},
    },
}
