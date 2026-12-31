"""Public endpoints under a flood: real caller address, email caps."""

from unittest import mock

from django.core.cache import cache
from django.test import RequestFactory, TestCase, override_settings

from accounts.models import User
from shereheapi.client_ip import client_ip
from shereheapi.testutils import TEST_SETTINGS
from shereheapi.throttling import RealScopedRateThrottle


@override_settings(**TEST_SETTINGS)
class AbuseTests(TestCase):
    def setUp(self):
        cache.clear()

    @override_settings(CLIENT_IP_HEADER="HTTP_X_REAL_IP")
    def test_faked_forwarded_for_is_ignored(self):
        req = RequestFactory().get("/", HTTP_X_REAL_IP="1.2.3.4", HTTP_X_FORWARDED_FOR="9.9.9.9")
        self.assertEqual(client_ip(req), "1.2.3.4")

    @override_settings(CLIENT_IP_HEADER="HTTP_X_REAL_IP")
    def test_reset_limit_holds_when_forwarded_for_changes(self):
        rest = {**TEST_SETTINGS["REST_FRAMEWORK"], "DEFAULT_THROTTLE_CLASSES": ["shereheapi.throttling.RealScopedRateThrottle"]}
        codes = []
        with override_settings(REST_FRAMEWORK=rest), mock.patch.object(
            RealScopedRateThrottle, "THROTTLE_RATES", {"password_reset": "2/hour", "login": "1000/min"}
        ):
            for i in range(4):
                r = self.client.post(
                    "/api/v1/auth/password/reset/", {"email": "nobody@example.com"},
                    HTTP_X_REAL_IP="5.6.7.8", HTTP_X_FORWARDED_FOR=f"10.0.0.{i}",
                    content_type="application/json",
                )
                codes.append(r.status_code)
        self.assertEqual(codes, [200, 200, 429, 429])

    @override_settings(EMAIL_CAP_PER_ADDRESS=2, EMAIL_CAP_PER_HOUR=1000)
    def test_reset_emails_capped_per_address(self):
        User.objects.create_user(email="a@example.com", password="Passw0rd!x", first_name="A", last_name="B", country="KE")
        with mock.patch("accounts.serializers.send_password_reset_email") as send:
            for _ in range(4):
                r = self.client.post("/api/v1/auth/password/reset/", {"email": "a@example.com"}, content_type="application/json")
                self.assertEqual(r.status_code, 200)
        self.assertEqual(send.call_count, 2)

    @override_settings(EMAIL_CAP_PER_ADDRESS=5, EMAIL_CAP_PER_HOUR=3)
    def test_reset_emails_capped_overall(self):
        for i in range(5):
            User.objects.create_user(email=f"u{i}@example.com", password="Passw0rd!x", first_name="A", last_name="B", country="KE")
        with mock.patch("accounts.serializers.send_password_reset_email") as send:
            for i in range(5):
                self.client.post("/api/v1/auth/password/reset/", {"email": f"u{i}@example.com"}, content_type="application/json")
        self.assertEqual(send.call_count, 3)
