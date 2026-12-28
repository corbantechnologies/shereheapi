from unittest import mock

from django.test import TestCase

from accounts.models import User
from shereheapi.testutils import PASSWORD, client_for, make_organizer, test_settings


@test_settings
@mock.patch("resend.Emails.send", return_value={"id": "x"})
class AccountSecurityTests(TestCase):
    def test_signup_cannot_grant_roles(self, _send):
        resp = client_for().post(
            "/api/v1/auth/signup/event-manager/",
            {
                "email": "evil@example.com",
                "password": PASSWORD,
                "first_name": "E",
                "last_name": "V",
                "country": "KE",
                "is_superuser": True,
                "is_staff": True,
                "is_verified_organizer": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        user = User.objects.get(email="evil@example.com")
        self.assertFalse(user.is_superuser)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_verified_organizer)
        self.assertTrue(user.is_event_manager)

    def test_profile_patch_cannot_escalate_or_set_raw_password(self, _send):
        user, _ = make_organizer()
        resp = client_for(user).patch(
            f"/api/v1/auth/{user.username}/",
            {"is_superuser": True, "is_staff": True, "password": "Plain1!xx", "first_name": "New"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        user.refresh_from_db()
        self.assertFalse(user.is_superuser)
        self.assertFalse(user.is_staff)
        self.assertEqual(user.first_name, "New")
        self.assertTrue(user.check_password(PASSWORD))

    def test_event_manager_list_is_admin_only(self, _send):
        make_organizer()
        self.assertIn(client_for().get("/api/v1/auth/event-manager/list/").status_code, (401, 403))

    def test_password_reset_does_not_reveal_accounts_and_locks_after_5_tries(self, _send):
        user, _ = make_organizer()
        c = client_for()
        self.assertEqual(
            c.post("/api/v1/auth/password/reset/", {"email": "nobody@example.com"}).status_code, 200
        )
        self.assertEqual(
            c.post("/api/v1/auth/password/reset/", {"email": user.email}).status_code, 200
        )
        user.refresh_from_db()
        real = user.password_reset_code
        wrong = "000000" if real != "000000" else "111111"
        for _ in range(5):
            r = c.post(
                "/api/v1/auth/password/reset/confirm/",
                {"email": user.email, "code": wrong, "password": "N3w-pass!"},
            )
            self.assertEqual(r.status_code, 400)
        # Even the right code is refused once the attempts are used up.
        r = c.post(
            "/api/v1/auth/password/reset/confirm/",
            {"email": user.email, "code": real, "password": "N3w-pass!"},
        )
        self.assertEqual(r.status_code, 400)


@test_settings
class PayoutPhoneTests(TestCase):
    @mock.patch("notifications.service.ljk.send_whatsapp_code")
    def test_payout_phone_otp_flow(self, send):
        from notifications.ljk import SendResult

        sent = {}

        def capture(**kw):
            sent["message"] = kw["code"]
            return SendResult(True)

        send.side_effect = capture
        user, _ = make_organizer()
        c = client_for(user)
        r = c.post("/api/v1/auth/payout-phone/request/", {"phone_number": "0712345678"})
        self.assertEqual(r.status_code, 200, r.content)
        import re

        code = re.search(r"\b(\d{6})\b", sent["message"]).group(1)
        self.assertEqual(c.post("/api/v1/auth/payout-phone/confirm/", {"code": "999999" if code != "999999" else "111111"}).status_code, 400)
        r = c.post("/api/v1/auth/payout-phone/confirm/", {"code": code})
        self.assertEqual(r.status_code, 200, r.content)
        user.refresh_from_db()
        self.assertEqual(user.payout_phone, "254712345678")
        self.assertIsNotNone(user.payout_phone_verified_at)
