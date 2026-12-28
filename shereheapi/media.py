"""
Uploaded images: stable public links and the field serializers use.

Images live in the default storage (a private Railway bucket in production, local disk
in development). Every image is shown at {BASE_URL}/media/<name>. That link never
changes, so it is safe in emails, link previews, sitemaps and caches; for a bucket it
redirects to a signed link that lasts an hour.

Images uploaded before Dec 2026 are still on Cloudinary until the worker moves them
(move_cloudinary_images); until then their old Cloudinary link is returned.
"""

import logging
import mimetypes
import os
import re

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.http import FileResponse, Http404, HttpResponseRedirect
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_GET
from rest_framework import serializers

logger = logging.getLogger(__name__)

MEDIA_PREFIXES = ("events/", "company/", "avatars/")
CLOUDINARY_PREFIXES = ("image/upload/", "image/private/", "image/authenticated/")
IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}


def is_cloudinary_name(name):
    return bool(name) and str(name).startswith(CLOUDINARY_PREFIXES)


def cloudinary_url(name):
    if not settings.CLOUDINARY_NAME:
        return None
    return f"https://res.cloudinary.com/{settings.CLOUDINARY_NAME}/{name}"


def media_url(value):
    """Public link for a stored image (FieldFile or name), or None."""
    name = getattr(value, "name", value)
    if not name:
        return None
    name = str(name)
    if name.startswith(("http://", "https://")):
        return name
    if is_cloudinary_name(name):
        return cloudinary_url(name)
    return f"{settings.BASE_URL.rstrip('/')}/media/{name}"


class MediaImageField(serializers.ImageField):
    """ImageField that returns the stable /media/ link and checks size and type."""

    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("allow_null", True)
        super().__init__(**kwargs)

    def to_representation(self, value):
        return media_url(value)

    def to_internal_value(self, data):
        limit = settings.MAX_IMAGE_UPLOAD_MB * 1024 * 1024
        size = getattr(data, "size", 0) or 0
        if size > limit:
            raise serializers.ValidationError(f"Images can be up to {settings.MAX_IMAGE_UPLOAD_MB} MB.")
        content_type = getattr(data, "content_type", "") or ""
        if content_type and content_type not in IMAGE_TYPES:
            raise serializers.ValidationError("Upload a JPG, PNG, WebP or GIF image.")
        return super().to_internal_value(data)


@require_GET
@cache_control(public=True, max_age=1800)
def serve_media(request, name):
    if ".." in name or name.startswith("/") or not name.startswith(MEDIA_PREFIXES):
        raise Http404
    storage_class = default_storage.__class__.__name__
    if storage_class == "S3Storage":
        return HttpResponseRedirect(default_storage.url(name))
    if not default_storage.exists(name):
        raise Http404
    content_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return FileResponse(default_storage.open(name, "rb"), content_type=content_type)


def _image_fields():
    from accounts.models import User
    from company.models import Company
    from events.models import Event

    return [(Event, "image"), (Company, "logo"), (Company, "banner"), (User, "avatar")]


def move_cloudinary_images(limit=20):
    """
    Copy up to `limit` images still on Cloudinary into storage and point the record at
    the copy. Safe to run again and again; returns how many were moved (or failed).
    """
    import requests

    if not settings.CLOUDINARY_NAME:
        return None
    if not settings.BUCKET:
        # Without a bucket the copy would land on this container's own disk (the
        # worker's), which the web service can't see and which is wiped on deploy.
        return None
    moved = failed = 0
    for model, field in _image_fields():
        rows = model.objects.filter(
            **{f"{field}__regex": r"^image/(upload|private|authenticated)/"}
        ).only("pk", field)[: max(limit - moved - failed, 0)]
        for obj in rows:
            name = str(getattr(obj, field).name)
            url = cloudinary_url(name)
            try:
                r = requests.get(url, timeout=20)
                r.raise_for_status()
                base = os.path.basename(name.split("?")[0]) or "image.jpg"
                getattr(obj, field).save(base, ContentFile(r.content), save=False)
                model.objects.filter(pk=obj.pk).update(**{field: getattr(obj, field).name})
                moved += 1
            except Exception as exc:  # noqa: BLE001 - log and keep going
                logger.warning("[MEDIA] could not move %s %s %s: %s", model.__name__, obj.pk, field, exc)
                failed += 1
    if moved or failed:
        return f"moved {moved}, failed {failed}"
    return None


DJANGO_SUFFIX = re.compile(r"_[A-Za-z0-9]{7}(?=\.[A-Za-z0-9]+$)")


def recover_missing_images(limit=20):
    """
    Records that point at a file the bucket doesn't have (for example images an earlier
    version copied to the worker's disk before a bucket existed): fetch the original
    from Cloudinary again by file name and store it in the bucket. Each record is
    checked at most once a day; found files are remembered for a week.
    """
    import requests
    from django.core.cache import cache

    if not (settings.BUCKET and settings.CLOUDINARY_NAME):
        return None
    checked = recovered = 0
    for model, field in _image_fields():
        rows = (
            model.objects.exclude(**{f"{field}__isnull": True})
            .exclude(**{field: ""})
            .exclude(**{f"{field}__regex": r"^(image/(upload|private|authenticated)/|https?://)"})
            .only("pk", field)
        )
        for obj in rows.iterator():
            if checked >= limit:
                break
            name = str(getattr(obj, field).name)
            key = f"media-check:{model.__name__}:{obj.pk}:{field}:{name}"
            if cache.get(key):
                continue
            checked += 1
            try:
                if default_storage.exists(name):
                    cache.set(key, "ok", 7 * 86400)
                    continue
            except Exception as exc:  # noqa: BLE001
                logger.warning("[MEDIA] could not check %s: %s", name, exc)
                continue
            cache.set(key, "missing", 86400)
            base = os.path.basename(name)
            for candidate in dict.fromkeys([base, DJANGO_SUFFIX.sub("", base)]):
                try:
                    r = requests.get(cloudinary_url(f"image/upload/{candidate}"), timeout=20)
                    if r.status_code != 200 or not r.content:
                        continue
                    getattr(obj, field).save(candidate, ContentFile(r.content), save=False)
                    model.objects.filter(pk=obj.pk).update(**{field: getattr(obj, field).name})
                    recovered += 1
                    break
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[MEDIA] could not recover %s from Cloudinary: %s", name, exc)
            else:
                logger.warning("[MEDIA] %s %s %s: file %s is missing and not on Cloudinary", model.__name__, obj.pk, field, name)
    if recovered:
        return f"recovered {recovered}"
    return None
