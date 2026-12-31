"""
The caller's real address, for rate limits.

Railway's edge puts the caller's address in X-Real-IP and passes
X-Forwarded-For through untouched, so a caller can write any address there
and look like a new client on every request. On Railway we therefore read
X-Real-IP. With Cloudflare in front, set CLIENT_IP_HEADER=HTTP_CF_CONNECTING_IP
(and remove the service's public *.up.railway.app domain, so nobody can skip
Cloudflare and fake that header).
"""

from django.conf import settings


def client_ip(request):
    meta = request.META
    header = getattr(settings, "CLIENT_IP_HEADER", "") or ""
    if header and meta.get(header):
        return meta[header].split(",")[0].strip()
    remote = meta.get("REMOTE_ADDR")
    proxies = int(settings.REST_FRAMEWORK.get("NUM_PROXIES") or 0)
    forwarded = meta.get("HTTP_X_FORWARDED_FOR")
    if not proxies or not forwarded:
        return remote
    addresses = [a.strip() for a in forwarded.split(",") if a.strip()]
    return addresses[-min(proxies, len(addresses))] if addresses else remote
