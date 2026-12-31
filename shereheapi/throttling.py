"""DRF throttles that identify anonymous callers by their real address (client_ip.py)."""

from rest_framework.throttling import AnonRateThrottle, ScopedRateThrottle, UserRateThrottle

from shereheapi.client_ip import client_ip


class RealAddressMixin:
    def get_ident(self, request):
        return client_ip(request)


class RealAnonRateThrottle(RealAddressMixin, AnonRateThrottle):
    pass


class RealUserRateThrottle(RealAddressMixin, UserRateThrottle):
    pass


class RealScopedRateThrottle(RealAddressMixin, ScopedRateThrottle):
    pass
