"""
Short cache for what buyers browse (events list, category/town counts). Organizers'
own views are never cached. Saving an event or ticket type starts a new cache version,
so edits show at once; sales show within PUBLIC_EVENTS_CACHE_SECONDS.
"""

import json

from django.conf import settings
from django.core.cache import cache
from django.db.models.signals import post_delete, post_save
from rest_framework.utils.encoders import JSONEncoder

VERSION_KEY = "public-events-version"


def _version():
    v = cache.get(VERSION_KEY)
    if v is None:
        v = 1
        cache.set(VERSION_KEY, v, None)
    return v


def bump(*args, **kwargs):
    try:
        cache.incr(VERSION_KEY)
    except ValueError:
        cache.set(VERSION_KEY, 2, None)


def cached_public(request, build):
    """Return build()'s data, cached for anonymous GETs keyed by the full URL."""
    seconds = getattr(settings, "PUBLIC_EVENTS_CACHE_SECONDS", 60)
    if request.method != "GET" or request.user.is_authenticated or seconds <= 0:
        return build()
    key = f"public-events:{_version()}:{request.get_full_path()}"
    data = cache.get(key)
    if data is None:
        # Plain JSON types, so any cache backend (Redis included) can store it.
        data = json.loads(json.dumps(build(), cls=JSONEncoder))
        cache.set(key, data, seconds)
    return data


def connect():
    from events.models import Event
    from tickettypes.models import TicketType

    for model in (Event, TicketType):
        post_save.connect(bump, sender=model, dispatch_uid=f"public-cache-save-{model.__name__}")
        post_delete.connect(bump, sender=model, dispatch_uid=f"public-cache-del-{model.__name__}")
