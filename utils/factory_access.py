"""????????????"""

from apps.merchant_platform.models import Factory


def get_staff_accessible_factories(user, merchant):
    """merchant_admin ???????? allowed_factories ????????????"""
    qs = merchant.factories.filter(is_active=True).order_by('name')
    if user.user_type == 'merchant_admin':
        return qs
    profile = getattr(user, 'staff_profile', None)
    if not profile or not profile.is_active:
        return Factory.objects.none()
    allowed = profile.allowed_factories.filter(is_active=True, merchant=merchant)
    if allowed.exists():
        return allowed.order_by('name')
    return qs


def staff_can_access_factory(user, factory, merchant=None):
    if not factory or not factory.is_active:
        return False
    merchant = merchant or factory.merchant
    if user.user_type == 'merchant_admin':
        managed = getattr(user, 'managed_merchant', None)
        return bool(managed and managed.pk == merchant.pk)
    accessible = get_staff_accessible_factories(user, merchant)
    return accessible.filter(pk=factory.pk).exists()
