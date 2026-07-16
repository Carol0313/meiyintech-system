"""User lookup helpers for multi-role phone accounts."""

from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Q

from apps.accounts.models import User


def safe_get_related(instance, relation_name):
    """Safely read a reverse OneToOne; returns None when the related row is missing."""
    if instance is None:
        return None
    try:
        return getattr(instance, relation_name)
    except ObjectDoesNotExist:
        return None

PORTAL_USER_TYPES = {
    'customer': ('customer',),
    'merchant': ('merchant_admin', 'merchant_staff'),
    'platform': ('platform_admin',),
}


def phone_taken_for_type(phone, user_type):
    phone = (phone or '').strip()
    if not phone:
        return False
    return User.objects.filter(phone=phone, user_type=user_type).exists()


def find_users_by_login_id(login_id, portal=None):
    login_id = (login_id or '').strip()
    if not login_id:
        return User.objects.none()
    qs = User.objects.filter(Q(phone=login_id) | Q(username=login_id))
    if portal and portal in PORTAL_USER_TYPES:
        qs = qs.filter(user_type__in=PORTAL_USER_TYPES[portal])
    return qs.distinct()


def match_users_by_password(login_id, password, portal=None):
    matched = []
    for user in find_users_by_login_id(login_id, portal=portal):
        if user.check_password(password):
            matched.append(user)
    return matched


def suggest_username(phone, user_type, preferred=''):
    preferred = (preferred or phone or '').strip()
    if preferred and not User.objects.filter(username=preferred).exists():
        return preferred
    suffix = {
        'customer': '_customer',
        'merchant_admin': '_merchant',
        'merchant_staff': '_staff',
        'platform_admin': '_admin',
    }.get(user_type, '_user')
    base = f"{phone}{suffix}" if phone else preferred
    candidate = base
    n = 1
    while User.objects.filter(username=candidate).exists():
        candidate = f"{base}{n}"
        n += 1
    return candidate
