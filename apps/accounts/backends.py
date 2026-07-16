"""Allow the same phone number on different user_type accounts."""

from django.contrib.auth import login as django_login
from django.contrib.auth.backends import ModelBackend

from apps.accounts.user_utils import find_users_by_login_id, match_users_by_password

# Used when calling login() after manual password checks (multiple AUTHENTICATION_BACKENDS).
MULTI_ROLE_PHONE_BACKEND = 'apps.accounts.backends.MultiRolePhoneBackend'


def login_user(request, user):
    """Log in user with the multi-role phone backend explicitly set."""
    django_login(request, user, backend=MULTI_ROLE_PHONE_BACKEND)


class MultiRolePhoneBackend(ModelBackend):
    """
    Authenticate by phone or username.
    When several accounts share a phone, password must match exactly one
    unless the caller passes user_type via kwargs (used in tests).
    """

    def authenticate(self, request, username=None, password=None, user_type=None, **kwargs):
        if username is None or password is None:
            return None

        portal = kwargs.get('portal')
        if user_type:
            candidates = find_users_by_login_id(username).filter(user_type=user_type)
            matched = [u for u in candidates if u.check_password(password)]
        else:
            matched = match_users_by_password(username, password, portal=portal)

        matched = [u for u in matched if self.user_can_authenticate(u)]
        if len(matched) == 1:
            return matched[0]
        return None

    def get_user(self, user_id):
        from apps.accounts.models import User
        try:
            return User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return None
