"""Resolve which merchant a logged-in user should operate on."""

import os

from django.conf import settings

from apps.accounts.models import Merchant
from apps.accounts.user_utils import safe_get_related

# Dev-only merchant from reset_test_accounts
TEST_MERCHANT_INVITE = 'MA1B2C3'
# Legacy hardcoded invite from early deploy scripts (may be the old test row in DB)
LEGACY_PRODUCTION_INVITE = 'M9CCACD'


def get_production_merchant_invite():
    code = (
        os.environ.get('PRODUCTION_MERCHANT_INVITE', '').strip()
        or getattr(settings, 'PRODUCTION_MERCHANT_INVITE', '').strip()
    )
    return code


def get_production_merchant():
    """
    Primary merchant for customer seed accounts / dev-test fallback.
    Set PRODUCTION_MERCHANT_INVITE in .env (e.g. M3AAA95).
    """
    code = get_production_merchant_invite()
    if code:
        merchant = Merchant.objects.filter(invite_code=code, status='approved').first()
        if merchant:
            return merchant
    return (
        Merchant.objects.filter(status='approved')
        .exclude(invite_code=TEST_MERCHANT_INVITE)
        .order_by('-created_at')
        .first()
    )


def resolve_merchant_for_user(user):
    """
    Return the merchant this user should operate on.
    Merchant admins use managed_merchant; staff use staff_profile.merchant.
    """
    if not user or not getattr(user, 'is_authenticated', False) or not user.is_authenticated:
        return None

    merchant = _legacy_resolve(user)
    if not merchant:
        return None

    # Never use dev test merchant on a live (non-DEBUG) site
    if not settings.DEBUG and merchant.invite_code == TEST_MERCHANT_INVITE:
        fallback = get_production_merchant()
        if fallback and fallback.pk != merchant.pk:
            return fallback

    return merchant


def _legacy_resolve(user):
    if user.user_type == 'merchant_admin':
        return safe_get_related(user, 'managed_merchant')
    profile = safe_get_related(user, 'staff_profile')
    if profile and profile.is_active and profile.merchant_id:
        return profile.merchant
    return None
