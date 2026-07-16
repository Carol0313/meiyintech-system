"""Common HTTP middleware."""

from django.conf import settings
from django.http import HttpResponsePermanentRedirect


class CanonicalHostMiddleware:
    """
    Optional redirect from CANONICAL_HOST_ALIASES to CANONICAL_HOST.
    When CANONICAL_HOST is empty (default), www and bare domain both work.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not settings.DEBUG:
            canonical = getattr(settings, 'CANONICAL_HOST', '').strip()
            if canonical:
                host = request.get_host().split(':')[0].lower()
                aliases = getattr(settings, 'CANONICAL_HOST_ALIASES', frozenset())
                if host in aliases and host != canonical:
                    if getattr(settings, 'USE_HTTPS', False) or request.is_secure():
                        scheme = 'https'
                    else:
                        scheme = 'http'
                    return HttpResponsePermanentRedirect(
                        f'{scheme}://{canonical}{request.get_full_path()}'
                    )
        return self.get_response(request)
