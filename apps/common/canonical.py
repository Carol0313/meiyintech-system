"""Canonical host helpers - optional redirect when CANONICAL_HOST is set."""

from django.conf import settings
from django.http import HttpResponsePermanentRedirect


def redirect_to_canonical_host(request):
    """
    If CANONICAL_HOST is set and request hits an alias host, 301 to canonical.
    When CANONICAL_HOST is empty, returns None (both hosts allowed).
    """
    if settings.DEBUG:
        return None

    canonical = getattr(settings, 'CANONICAL_HOST', '').strip()
    if not canonical:
        return None

    host = request.get_host().split(':')[0].lower()
    aliases = getattr(settings, 'CANONICAL_HOST_ALIASES', frozenset())
    if host not in aliases or host == canonical:
        return None

    if getattr(settings, 'USE_HTTPS', False) or request.is_secure():
        scheme = 'https'
    else:
        scheme = 'http'

    return HttpResponsePermanentRedirect(f'{scheme}://{canonical}{request.get_full_path()}')
