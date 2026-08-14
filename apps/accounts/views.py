"""
认证与账户视图
包含：登录、注册、忘记密码、个人中心、地址管理
"""

import logging

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import logout
from .backends import login_user
from django.urls import reverse
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from apps.common.canonical import redirect_to_canonical_host
from .models import User, CustomerProfile, Merchant, StaffProfile, Role, Address, MerchantLoginLog
from .forms import (
    PhoneLoginForm, CustomerRegisterForm, CustomerProfileForm,
    MerchantRegisterForm, AddressForm, ForgetPasswordForm, UserAvatarForm,
)
from .user_utils import match_users_by_password, suggest_username


logger = logging.getLogger(__name__)


def _login_portal(request):
    return (request.GET.get('portal') or request.POST.get('portal') or '').strip()


def _render_login(request, form, portal='', role_choices=None, login_error='', login_mode='password', phone_role_choices=None):
    return render(request, 'registration/login.html', {
        'form': form,
        'portal': portal,
        'role_choices': role_choices or [],
        'login_error': login_error,
        'login_mode': login_mode,
        'phone_role_choices': phone_role_choices or [],
    })


def _get_client_ip(request):
    forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if forwarded_for:
        return forwarded_for.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR') or None


def _record_merchant_login(request, user, login_method='password'):
    if user.user_type not in ('merchant_admin', 'merchant_staff'):
        return
    try:
        merchant = None
        staff_profile = None
        role = None
        if user.user_type == 'merchant_admin':
            merchant = Merchant.objects.filter(admin_user=user).first()
        elif user.user_type == 'merchant_staff':
            try:
                staff_profile = user.staff_profile
            except StaffProfile.DoesNotExist:
                staff_profile = None
            if staff_profile:
                merchant = staff_profile.merchant
                role = staff_profile.role
        if not merchant:
            return
        MerchantLoginLog.objects.create(
            merchant=merchant,
            user=user,
            staff_profile=staff_profile,
            role=role,
            role_name=role.name if role else ('merchant_admin' if user.user_type == 'merchant_admin' else ''),
            role_label=(role.custom_name or role.get_name_display()) if role else '商户总管理员',
            login_method=login_method,
            ip_address=_get_client_ip(request),
            user_agent=(request.META.get('HTTP_USER_AGENT') or '')[:1000],
        )
    except Exception:
        logger.exception('failed to record merchant login log user_id=%s', getattr(user, 'id', None))


def index(request):
    """网站首页 - 根据登录状态和用户类型跳转"""
    if request.user.is_authenticated:
        return _redirect_by_user_type(request.user)
    # 未登录用户跳转到登录页
    return redirect('login')


@never_cache
@ensure_csrf_cookie
def user_login(request):
    """统一登录视图，根据用户类型跳转不同首页"""
    portal = _login_portal(request)
    try:
        canonical_redirect = redirect_to_canonical_host(request)
        if canonical_redirect:
            return canonical_redirect
        if request.user.is_authenticated:
            return _redirect_by_user_type(request.user)

        if request.method == 'POST':
            selected_user_id = request.POST.get('login_user_id')
            login_id = (request.POST.get('username') or '').strip()
            password = request.POST.get('password') or ''

            if selected_user_id and login_id and password:
                user = User.objects.filter(pk=selected_user_id).first()
                if user and user.check_password(password) and (user.phone == login_id or user.username == login_id):
                    form = PhoneLoginForm(request)
                    try:
                        form.confirm_login_allowed(user)
                    except Exception as e:
                        return _render_login(request, PhoneLoginForm(request), portal, login_error=str(e))
                    login_user(request, user)
                    _record_merchant_login(request, user, 'manual_choice')
                    messages.success(request, f'登录成功，{user.get_user_type_display()}')
                    return _redirect_by_user_type(user)
                messages.error(request, '登录身份选择无效，请重试')
                portal = _login_portal(request)

            form = PhoneLoginForm(request, data=request.POST, portal=portal or None)
            if form.is_valid():
                user = form.get_user()
                login_user(request, user)
                _record_merchant_login(request, user, 'password')
                messages.success(request, f'登录成功，{user.username or user.phone}')
                return _redirect_by_user_type(user)

            if form.role_choices:
                return _render_login(
                    request, form, portal, role_choices=form.role_choices,
                    login_error='请选择要登录的身份：',
                )

            error_msg = '手机号/用户名或密码错误'
            for err in form.non_field_errors():
                error_msg = err
                break
            messages.error(request, error_msg)
        else:
            form = PhoneLoginForm(request)

        return _render_login(
            request, form, portal,
            login_error=form.non_field_errors()[0] if request.method == 'POST' and not form.is_valid() and form.non_field_errors() else '',
        )
    except Exception:
        logger.exception('user_login failed for portal=%s method=%s', portal, request.method)
        messages.error(request, '登录暂时不可用，请稍后重试或联系客服。')
        return _render_login(request, PhoneLoginForm(request), portal)


def _redirect_by_user_type(user):
    """根据用户类型跳转到对应首页"""
    if user.user_type == 'customer':
        return redirect('customer_dashboard')
    elif user.user_type == 'merchant_admin':
        return redirect('merchant_dashboard')
    elif user.user_type == 'merchant_staff':
        return redirect('merchant_dashboard')
    elif user.user_type == 'platform_admin':
        return redirect('admin_dashboard')
    return redirect('/')


def user_logout(request):
    """退出登录"""
    logout(request)
    messages.info(request, '您已安全退出')
    return redirect('login')


@never_cache
@ensure_csrf_cookie
def customer_register(request):
    """终端用户注册"""
    canonical_redirect = redirect_to_canonical_host(request)
    if canonical_redirect:
        return canonical_redirect
    if request.user.is_authenticated:
        return redirect('customer_dashboard')
    if request.method == 'POST':
        form = CustomerRegisterForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                phone = form.cleaned_data['phone'].strip()
                username = suggest_username(phone, 'customer', phone)
                user = User.objects.create_user(
                    phone=phone,
                    username=username,
                    password=form.cleaned_data['password'],
                )
                user.user_type = 'customer'
                user.is_approved = False
                user.save(update_fields=['user_type', 'is_approved'])
                # 创建客户资料（省份用于定价档位；收货地址首次下单时再补）
                from utils.pricing_tiers import get_tier_by_province
                province = form.cleaned_data.get('province', '')
                CustomerProfile.objects.create(
                    user=user,
                    merchant=None,
                    invite_code='',
                    registration_status='pending',
                    company_name=form.cleaned_data.get('company_name', ''),
                    province=province,
                    city='',
                    real_name='',
                    pricing_tier=get_tier_by_province(province),
                )
            messages.success(
                request,
                '注册成功！请使用注册时的手机号或用户名登录。'
                '账号需总平台分配商家、并由商家审核定价通过后方可使用，请耐心等待或联系客服。',
            )
            return redirect(f"{reverse('login')}?portal=customer")
    else:
        form = CustomerRegisterForm()
    return render(request, 'accounts/customer_register.html', {'form': form})


@never_cache
@ensure_csrf_cookie
def merchant_register(request):
    """商家入驻申请"""
    canonical_redirect = redirect_to_canonical_host(request)
    if canonical_redirect:
        return canonical_redirect
    if request.user.is_authenticated:
        return redirect('merchant_dashboard')
    if request.method == 'POST':
        form = MerchantRegisterForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                merchant = form.save(commit=False)
                merchant.status = 'pending'
                merchant.save()
                # 创建商家管理员账号（username 防撞：同手机号可能已注册终端客户账号）
                admin_phone = form.cleaned_data['admin_phone']
                user = User.objects.create_user(
                    username=suggest_username(admin_phone, 'merchant_admin', admin_phone),
                    phone=admin_phone,
                    password=form.cleaned_data['admin_password'],
                    user_type='merchant_admin',
                    is_approved=False
                )
                admin_name = (form.cleaned_data.get('admin_name') or '').strip()
                if admin_name:
                    user.first_name = admin_name
                    user.save(update_fields=['first_name'])
                merchant.admin_user = user
                merchant.save()
                # 创建默认角色
                for role_name, role_label in Role.ROLE_NAME_CHOICES:
                    Role.objects.create(
                        merchant=merchant,
                        name=role_name,
                        custom_name=role_label,
                        permissions=Role.default_permissions_for(role_name),
                    )
            messages.success(request, '入驻申请已提交，请等待平台审核。')
            return redirect('login')
    else:
        form = MerchantRegisterForm()
    return render(request, 'accounts/merchant_register.html', {'form': form})


def _flush_user_sessions(user):
    """删除指定用户的全部服务端 Session，使旧登录态立即失效。"""
    from django.contrib.sessions.models import Session

    uid = str(user.pk)
    to_delete = []
    for session in Session.objects.all().iterator():
        try:
            data = session.get_decoded()
        except Exception:
            continue
        if str(data.get('_auth_user_id', '')) == uid:
            to_delete.append(session.pk)
    if to_delete:
        Session.objects.filter(pk__in=to_delete).delete()


def forget_password(request):
    """忘记密码（必须短信验证码）"""
    portal_hint = (request.GET.get('portal') or request.POST.get('account_type') or 'customer').strip()
    if portal_hint not in ('customer', 'merchant'):
        portal_hint = 'customer'

    if request.method == 'POST':
        form = ForgetPasswordForm(request.POST)
        if form.is_valid():
            phone = form.cleaned_data['phone']
            from apps.accounts.user_utils import find_users_by_login_id
            portal = form.cleaned_data.get('account_type', 'customer')
            user = find_users_by_login_id(phone, portal=portal).first()
            if not user:
                messages.error(request, '未找到对应账号')
            else:
                user.set_password(form.cleaned_data['new_password'])
                user.save()
                _flush_user_sessions(user)
                messages.success(request, '密码重置成功，请使用新密码登录。')
                return redirect(f"{reverse('login')}?portal={portal}")
    else:
        form = ForgetPasswordForm(initial={'account_type': portal_hint})
    return render(request, 'accounts/forget_password.html', {
        'form': form,
        'portal': portal_hint,
    })


# ==================== 终端用户个人中心 ====================

@login_required
def account_settings(request):
    """个人账号设置（头像等，全角色通用）"""
    if request.user.user_type == 'customer':
        return redirect('profile')

    if request.method == 'POST':
        if request.POST.get('action') == 'remove_avatar':
            if request.user.avatar:
                request.user.avatar.delete(save=False)
                request.user.avatar = None
                request.user.save(update_fields=['avatar'])
            messages.success(request, '头像已移除')
            return redirect('account_settings')

        form = UserAvatarForm(request.POST, request.FILES)
        if form.is_valid():
            avatar = form.cleaned_data.get('avatar')
            if avatar:
                if request.user.avatar:
                    request.user.avatar.delete(save=False)
                request.user.avatar = avatar
                request.user.save(update_fields=['avatar'])
                messages.success(request, '头像已更新')
            return redirect('account_settings')
    else:
        form = UserAvatarForm()

    return render(request, 'accounts/account_settings.html', {
        'form': form,
    })


@login_required
def profile(request):
    """个人中心"""
    if request.user.user_type != 'customer':
        messages.error(request, '无权访问')
        return redirect('/')
    profile_obj = request.user.customer_profile
    if request.method == 'POST':
        action = request.POST.get('action', 'save_profile')
        if action == 'remove_avatar':
            if request.user.avatar:
                request.user.avatar.delete(save=False)
                request.user.avatar = None
                request.user.save(update_fields=['avatar'])
            messages.success(request, '头像已移除')
            return redirect('profile')

        if action == 'save_avatar':
            avatar_form = UserAvatarForm(request.POST, request.FILES)
            if avatar_form.is_valid():
                avatar = avatar_form.cleaned_data.get('avatar')
                if avatar:
                    if request.user.avatar:
                        request.user.avatar.delete(save=False)
                    request.user.avatar = avatar
                    request.user.save(update_fields=['avatar'])
                    messages.success(request, '头像已更新')
                return redirect('profile')
            form = CustomerProfileForm(instance=profile_obj)
        else:
            form = CustomerProfileForm(request.POST, instance=profile_obj)
            avatar_form = UserAvatarForm()
            if form.is_valid():
                form.save()
                messages.success(request, '个人信息已更新')
                return redirect('profile')
    else:
        form = CustomerProfileForm(instance=profile_obj)
        avatar_form = UserAvatarForm()
    return render(request, 'customer/profile.html', {
        'form': form,
        'avatar_form': avatar_form,
        'profile': profile_obj,
    })


@login_required
def my_addresses(request):
    """地址管理列表"""
    if request.user.user_type != 'customer':
        messages.error(request, '无权访问')
        return redirect('/')
    profile = getattr(request.user, 'customer_profile', None)
    if profile and not profile.has_sub_permission('manage_addresses'):
        messages.error(request, '无权访问该功能，请联系主账号开通权限')
        return redirect('customer_dashboard')
    addresses = request.user.addresses.all()
    return render(request, 'customer/addresses.html', {'addresses': addresses})


@login_required
def address_add(request):
    """添加地址"""
    if request.user.user_type != 'customer':
        messages.error(request, '无权访问')
        return redirect('/')
    profile = getattr(request.user, 'customer_profile', None)
    if profile and not profile.has_sub_permission('manage_addresses'):
        messages.error(request, '无权访问该功能，请联系主账号开通权限')
        return redirect('customer_dashboard')
    if request.method == 'POST':
        form = AddressForm(request.POST)
        if form.is_valid():
            addr = form.save(commit=False)
            addr.user = request.user
            addr.save()
            messages.success(request, '地址添加成功')
            return redirect('my_addresses')
    else:
        form = AddressForm()
    return render(request, 'customer/address_form.html', {'form': form, 'title': '添加地址'})


@login_required
def address_edit(request, pk):
    """编辑地址"""
    if request.user.user_type != 'customer':
        messages.error(request, '无权访问')
        return redirect('/')
    profile = getattr(request.user, 'customer_profile', None)
    if profile and not profile.has_sub_permission('manage_addresses'):
        messages.error(request, '无权访问该功能，请联系主账号开通权限')
        return redirect('customer_dashboard')
    addr = get_object_or_404(Address, pk=pk, user=request.user)
    if request.method == 'POST':
        form = AddressForm(request.POST, instance=addr)
        if form.is_valid():
            form.save()
            messages.success(request, '地址修改成功')
            return redirect('my_addresses')
    else:
        form = AddressForm(instance=addr)
    return render(request, 'customer/address_form.html', {'form': form, 'title': '编辑地址'})


@login_required
@require_POST
def address_delete(request, pk):
    """删除地址"""
    if request.user.user_type != 'customer':
        messages.error(request, '无权访问')
        return redirect('/')
    profile = getattr(request.user, 'customer_profile', None)
    if profile and not profile.has_sub_permission('manage_addresses'):
        messages.error(request, '无权访问该功能，请联系主账号开通权限')
        return redirect('customer_dashboard')
    addr = get_object_or_404(Address, pk=pk, user=request.user)
    addr.delete()
    messages.success(request, '地址已删除')
    return redirect('my_addresses')


def api_regions(request):
    """AJAX：全国省/市/区县/乡镇街道级联数据（公开，供注册页等未登录场景使用）"""
    from utils.china_regions_loader import (
        list_provinces, list_cities, list_areas, list_streets,
    )
    level = request.GET.get('level', '').strip()
    try:
        if level == 'province':
            items = list_provinces()
        elif level == 'city':
            code = request.GET.get('province_code', '').strip()
            if not code:
                return JsonResponse({'success': False, 'error': '缺少 province_code'})
            items = list_cities(code)
        elif level == 'area':
            code = request.GET.get('city_code', '').strip()
            if not code:
                return JsonResponse({'success': False, 'error': '缺少 city_code'})
            items = list_areas(code)
        elif level == 'street':
            code = request.GET.get('area_code', '').strip()
            if not code:
                return JsonResponse({'success': False, 'error': '缺少 area_code'})
            items = list_streets(code)
        else:
            return JsonResponse({'success': False, 'error': '无效的 level'})
        return JsonResponse({'success': True, 'items': items})
    except Exception:
        return JsonResponse({'success': False, 'error': '区划数据加载失败，请稍后重试或选手动填写'})


# ==================== 手机号验证码登录 ====================

def api_send_verify_code(request):
    """AJAX：发送短信验证码"""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': '请使用POST请求'})
    phone = request.POST.get('phone', '').strip()
    if not phone or len(phone) != 11:
        return JsonResponse({'success': False, 'error': '请输入正确的11位手机号'})
    from utils.sms import send_verify_code
    success, msg = send_verify_code(phone)
    return JsonResponse({'success': success, 'message': msg})


def phone_code_login(request):
    """手机号验证码登录

    portal 为空时不限制身份（与密码登录一致）：商家/客户都能用验证码登录；
    同一手机号存在多个身份时，验证码通过后让用户选择登录身份
    （候选账号存 session，防止未通过验证码直接选身份登录）。
    """
    portal = (request.POST.get('portal') or request.GET.get('portal') or '').strip()

    if request.user.is_authenticated:
        return _redirect_by_user_type(request.user)

    if request.method == 'POST':
        from apps.accounts.user_utils import find_users_by_login_id

        # 多身份选择回跳：候选账号已通过验证码校验（存于 session）
        selected_id = (request.POST.get('login_user_id') or '').strip()
        candidates = request.session.get('phone_login_candidates') or {}
        candidate_ids = [str(pk) for pk in (candidates.get('user_ids') or [])]
        if selected_id and candidate_ids:
            if selected_id in candidate_ids:
                user = User.objects.filter(pk=selected_id).first()
                if user:
                    form = PhoneLoginForm(request)
                    try:
                        form.confirm_login_allowed(user)
                    except Exception as e:
                        messages.error(request, str(e))
                        return _render_login(request, PhoneLoginForm(request), portal, login_mode='phone')
                    request.session.pop('phone_login_candidates', None)
                    login_user(request, user)
                    _record_merchant_login(request, user, 'phone_code')
                    messages.success(request, f'登录成功，{user.username or user.phone}')
                    return _redirect_by_user_type(user)
            messages.error(request, '登录身份选择无效，请重新验证手机号')
            return _render_login(request, PhoneLoginForm(request), portal, login_mode='phone')

        phone = request.POST.get('phone', '').strip()
        code = request.POST.get('code', '').strip()

        if not phone or not code:
            messages.error(request, '请输入手机号和验证码')
            return _render_login(request, PhoneLoginForm(request), portal, login_mode='phone')

        from utils.sms import verify_sms_code
        if not verify_sms_code(phone, code):
            messages.error(request, '验证码错误或已过期')
            return _render_login(request, PhoneLoginForm(request), portal, login_mode='phone')

        users = list(find_users_by_login_id(phone, portal=portal or None))
        if not users:
            messages.error(request, '该手机号未注册对应身份')
            return _render_login(request, PhoneLoginForm(request), portal, login_mode='phone')

        if len(users) > 1:
            # 验证码已通过 → 记录候选账号，前端渲染身份选择按钮
            request.session['phone_login_candidates'] = {
                'phone': phone,
                'user_ids': [u.pk for u in users],
            }
            return _render_login(
                request, PhoneLoginForm(request), portal,
                login_mode='phone', phone_role_choices=users,
            )

        user = users[0]
        form = PhoneLoginForm(request)
        try:
            form.confirm_login_allowed(user)
        except Exception as e:
            messages.error(request, str(e))
            return _render_login(request, PhoneLoginForm(request), portal, login_mode='phone')

        login_user(request, user)
        _record_merchant_login(request, user, 'phone_code')
        messages.success(request, f'登录成功，{user.username or user.phone}')
        return _redirect_by_user_type(user)

    return _render_login(request, PhoneLoginForm(request), portal, login_mode='phone')
