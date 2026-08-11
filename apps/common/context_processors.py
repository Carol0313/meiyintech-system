"""
全局模板上下文处理器
"""

from django.conf import settings

from apps.accounts.models import CustomerProfile
from apps.accounts.user_utils import safe_get_related
from utils.merchant_context import resolve_merchant_for_user


def global_context(request):
    """为所有模板提供全局上下文变量"""
    canonical = getattr(settings, 'CANONICAL_HOST', '').strip()
    aliases = getattr(settings, 'CANONICAL_HOST_ALIASES', frozenset())
    use_https = getattr(settings, 'USE_HTTPS', False)
    scheme = 'https' if use_https or request.is_secure() else request.scheme
    ctx = {
        'app_name': '制版之家',
        'brand_name': '制版之家',
        'user_type_display': '',
        'user_display_name': '',
        'user_avatar_letter': '?',
        'user_avatar_url': '',
        'user_role_badge': '',
        'staff_role_label': '',
        'user_merchant': None,
        'staff_role_name': '',
        'staff_permissions': {},
        'customer_permissions': {},
        'is_customer_main': False,
        'merchant_unprocessed_order_count': 0,
        'canonical_host': canonical,
        'canonical_host_aliases': sorted(aliases),
        'canonical_site_url': f'{scheme}://{canonical}' if canonical else '',
        'login_bg_version': getattr(settings, 'LOGIN_BG_VERSION', '1'),
        'frame_tool_download_url': getattr(settings, 'FRAME_TOOL_DOWNLOAD_URL', ''),
        'layout_tool_download_url': getattr(settings, 'LAYOUT_TOOL_DOWNLOAD_URL', ''),
    }
    if request.user.is_authenticated:
        user = request.user
        ctx['user_type_display'] = user.get_user_type_display()
        display_name = user.username or user.phone or ''
        if user.user_type == 'customer':
            profile = safe_get_related(user, 'customer_profile')
            if profile:
                ctx['user_merchant'] = profile.merchant
                ctx['effective_customer_profile'] = user.get_effective_customer_profile()
                ctx['is_customer_main'] = profile.is_main_account
                ctx['customer_permissions'] = {
                    code: profile.has_sub_permission(code)
                    for code in CustomerProfile.VALID_SUB_PERMISSIONS
                }
                if profile.real_name:
                    display_name = profile.real_name
        elif user.user_type in ('merchant_admin', 'merchant_staff'):
            ctx['user_merchant'] = resolve_merchant_for_user(user)
            if ctx['user_merchant']:
                # 商家端侧边栏与平台统一显示「制版之家」，不再用商家名覆盖
                ctx['merchant_unprocessed_order_count'] = ctx['user_merchant'].orders.filter(
                    is_submitted=True,
                    status__in=['pending_confirm', 'design_confirmed', 'pending_payment', 'paid'],
                    customer_service_processed_at__isnull=True,
                ).count()
            if user.user_type == 'merchant_staff':
                staff_profile = safe_get_related(user, 'staff_profile')
                if staff_profile and staff_profile.role:
                    role = staff_profile.role
                    ctx['staff_role_name'] = role.name
                    ctx['staff_role_label'] = role.custom_name or role.get_name_display()
                    from apps.accounts.models import Role
                    from apps.merchant_platform.permissions import staff_has_permission
                    ctx['staff_permissions'] = {
                        code: staff_has_permission(user, code)
                        for code in Role.VALID_PERMISSIONS
                    }
        ctx['user_display_name'] = display_name
        ctx['user_avatar_letter'] = (display_name[:1] or '?').upper()
        if user.avatar:
            try:
                ctx['user_avatar_url'] = user.avatar.url
            except Exception:
                ctx['user_avatar_url'] = ''
        role_badge = user.get_user_type_display()
        if user.user_type == 'merchant_staff' and ctx.get('staff_role_label'):
            role_badge = f'商家员工 · {ctx["staff_role_label"]}'
        elif user.user_type == 'customer':
            role_badge = '终端用户'
        elif user.user_type == 'merchant_admin':
            role_badge = '商家管理员'
        ctx['user_role_badge'] = role_badge
    return ctx
