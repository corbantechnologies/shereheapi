"""Uploaded images: storage, stable /media/ links and moving old Cloudinary images."""

import io
import shutil
import tempfile
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image

from company.models import Company
from shereheapi.media import media_url, move_cloudinary_images, recover_missing_images
from shereheapi.testutils import client_for, make_event, make_organizer, test_settings


def png_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(buf, format="PNG")
    return buf.getvalue()


@test_settings
class MediaTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.tmp, BASE_URL="https://api.test")
        self.override.enable()
        self.org, self.company = make_organizer()
        self.c = client_for(self.org)

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_upload_gives_a_stable_media_link_that_serves_the_file(self):
        event = make_event(self.org, self.company)
        upload = SimpleUploadedFile("poster.png", png_bytes(), content_type="image/png")
        r = self.c.patch(f"/api/v1/events/{event.event_code}/", {"image": upload}, format="multipart")
        self.assertEqual(r.status_code, 200, r.content)
        url = r.json()["image"]
        self.assertTrue(url.startswith("https://api.test/media/events/"), url)
        served = self.c.get(url.replace("https://api.test", ""))
        self.assertEqual(served.status_code, 200)
        self.assertEqual(served["Content-Type"], "image/png")

    def test_media_view_refuses_other_paths(self):
        self.assertEqual(self.c.get("/media/../settings.py").status_code, 404)
        self.assertEqual(self.c.get("/media/secret.txt").status_code, 404)

    def test_rejects_big_or_wrong_files(self):
        event = make_event(self.org, self.company)
        with override_settings(MAX_IMAGE_UPLOAD_MB=0):
            upload = SimpleUploadedFile("poster.png", png_bytes(), content_type="image/png")
            r = self.c.patch(f"/api/v1/events/{event.event_code}/", {"image": upload}, format="multipart")
        self.assertEqual(r.status_code, 400)
        upload = SimpleUploadedFile("notes.pdf", b"%PDF-1.4", content_type="application/pdf")
        r = self.c.patch(f"/api/v1/events/{event.event_code}/", {"image": upload}, format="multipart")
        self.assertEqual(r.status_code, 400)

    @override_settings(CLOUDINARY_NAME="demo", BUCKET="")
    def test_no_move_without_a_bucket(self):
        Company.objects.filter(pk=self.company.pk).update(logo="image/upload/v1/logo_abc.png")
        with mock.patch("requests.get") as get:
            self.assertIsNone(move_cloudinary_images())
            get.assert_not_called()
        self.company.refresh_from_db()
        self.assertEqual(self.company.logo.name, "image/upload/v1/logo_abc.png")

    @override_settings(CLOUDINARY_NAME="demo", BUCKET="b")
    def test_missing_files_are_fetched_again_from_cloudinary(self):
        from django.core.cache import cache

        cache.clear()
        # Points at a file the storage doesn't have (copied to another disk earlier).
        Company.objects.filter(pk=self.company.pk).update(logo="company/logos/logo_abc_Ab3dE7x.png")
        ok = mock.Mock(status_code=200, content=png_bytes())
        missing = mock.Mock(status_code=404, content=b"")
        with mock.patch("requests.get", side_effect=[missing, ok]) as get:
            self.assertEqual(recover_missing_images(), "recovered 1")
        self.assertEqual(
            [c.args[0] for c in get.call_args_list],
            [
                "https://res.cloudinary.com/demo/image/upload/logo_abc_Ab3dE7x.png",
                "https://res.cloudinary.com/demo/image/upload/logo_abc.png",
            ],
        )
        self.company.refresh_from_db()
        served = self.c.get(media_url(self.company.logo).replace("https://api.test", ""))
        self.assertEqual(served.status_code, 200)
        with mock.patch("requests.get") as get:
            self.assertIsNone(recover_missing_images())
            get.assert_not_called()

    @override_settings(CLOUDINARY_NAME="demo", BUCKET="b")
    def test_old_cloudinary_images_show_then_move_into_storage(self):
        Company.objects.filter(pk=self.company.pk).update(logo="image/upload/v1/logo_abc.png")
        self.company.refresh_from_db()
        self.assertEqual(media_url(self.company.logo), "https://res.cloudinary.com/demo/image/upload/v1/logo_abc.png")

        fake = mock.Mock(content=png_bytes())
        fake.raise_for_status = mock.Mock()
        with mock.patch("requests.get", return_value=fake) as get:
            self.assertEqual(move_cloudinary_images(), "moved 1, failed 0")
            get.assert_called_once_with("https://res.cloudinary.com/demo/image/upload/v1/logo_abc.png", timeout=20)
        self.company.refresh_from_db()
        self.assertTrue(self.company.logo.name.startswith("company/logos/logo_abc"))
        self.assertTrue(media_url(self.company.logo).startswith("https://api.test/media/company/logos/"))
        # Nothing left to move.
        self.assertIsNone(move_cloudinary_images())


class SetupWarningTests(TestCase):
    @override_settings(MPESA_CALLBACK_SECRET="", BUCKET="", REDIS_URL="")
    def test_admin_overview_names_missing_settings(self):
        from events.settlement_views import _setup_warnings

        text = " ".join(_setup_warnings())
        self.assertIn("MPESA_CALLBACK_SECRET", text)
        self.assertIn("bucket", text)
        self.assertIn("REDIS_URL", text)
