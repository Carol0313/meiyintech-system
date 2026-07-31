"""
认证与账户相关表单
"""

from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.utils.safestring import mark_safe
from .models import User, CustomerProfile, Merchant, Address
from .user_utils import (
    match_users_by_password,
    phone_taken_for_type,
    suggest_username,
    safe_get_related,
)
from utils.merchant_context import resolve_merchant_for_user


def _terms_label():
    """注册页协议勾选框 label，包含用户协议和隐私政策链接"""
    return mark_safe(
        '我已阅读并同意'
        '<a href="/terms/" target="_blank">《用户协议》</a>'
        '、'
        '<a href="/privacy/" target="_blank">《隐私政策》</a>'
        '及'
        '<a href="/disclaimer/" target="_blank">《免责声明》</a>'
    )


class PhoneLoginForm(AuthenticationForm):
    """手机号或用户名登录表单"""
    error_messages = {
        'invalid_login': '手机号/用户名或密码错误，请检查后重试。',
        'inactive': '账号已被禁用，请联系管理员。',
    }
    username = forms.CharField(
        label='手机号或用户名',
        max_length=150,
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': '请输入注册时的手机号或用户名',
        }),
    )
    password = forms.CharField(
        label='密码',
        widget=forms.PasswordInput(attrs={'class': 'form-control', 'placeholder': '请输入密码'})
    )

    def __init__(self, *args, portal=None, **kwargs):
        self.portal = (portal or '').strip()
        self.role_choices = []
        super().__init__(*args, **kwargs)

    def clean(self):
        login_id = (self.cleaned_data.get('username') or '').strip()
        password = self.cleaned_data.get('password')

        if login_id and password:
            matched = match_users_by_password(login_id, password, portal=self.portal or None)
            if not matched:
                raise self.get_invalid_login_error()
            if len(matched) > 1:
                self.role_choices = matched
                raise forms.ValidationError(
                    '该手机号对应多个身份，请选择要登录的账号类型。',
                    code='multi_role',
                )
            user = matched[0]
            if not user.phone:
                raise forms.ValidationError(
                    '该账号未绑定手机号，请联系商家管理员处理。',
                    code='no_phone',
                )
            self.user_cache = user
            self.confirm_login_allowed(self.user_cache)

        return self.cleaned_data

    def confirm_login_allowed(self, user):
        """统一登录准入校验：未激活、未审核、商户被冻结均不允许登录"""
        if not user.is_active:
            raise forms.ValidationError(
                '账号已被禁用，请联系管理员。', code='inactive'
            )
        if not user.is_approved:
            raise forms.ValidationError(
                '账号尚未开通。请等待总平台分配商家，并由商家管理员在【客户管理】中审核定价通过后再登录，'
                '或联系平台/商家客服。',
                code='unapproved',
            )
        # 商户管理员/员工需校验商户状态
        if user.user_type in ('merchant_admin', 'merchant_staff'):
            merchant = resolve_merchant_for_user(user)
            if user.user_type == 'merchant_staff':
                profile = safe_get_related(user, 'staff_profile')
                if not profile or not profile.is_active:
                    raise forms.ValidationError(
                        '员工账号未启用或未关联商家，请联系管理员。',
                        code='no_staff_profile',
                    )
            if not merchant:
                raise forms.ValidationError(
                    '账号未关联有效商家，请联系平台管理员。', code='no_merchant'
                )
            if merchant.status != 'approved':
                raise forms.ValidationError(
                    '商家未通过审核或已被冻结，暂无法登录。', code='merchant_not_approved'
                )


class CustomerRegisterForm(forms.ModelForm):
    """终端用户注册表单（无需商家邀请码；须填写收货地址，便于首次下单）"""
    password = forms.CharField(
        label='密码', min_length=6,
        widget=forms.PasswordInput(attrs={'class': 'form-control'})
    )
    password_confirm = forms.CharField(
        label='确认密码',
        widget=forms.PasswordInput(attrs={'class': 'form-control'})
    )
    company_name = forms.CharField(
        label='公司名称', max_length=200,
        widget=forms.TextInput(attrs={'class': 'form-control'})
    )
    real_name = forms.CharField(
        label='真实姓名', max_length=50,
        widget=forms.TextInput(attrs={'class': 'form-control'})
    )
    # 收货地址（必填）→ 注册后写入 Address，并同步到客户资料省市
    ship_contact_name = forms.CharField(
        label='收货联系人', max_length=50,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': '收货人姓名'}),
    )
    ship_phone = forms.CharField(
        label='收货电话', max_length=20,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': '收货联系电话'}),
    )
    ship_province = forms.CharField(
        label='收货省份', max_length=50,
        widget=forms.HiddenInput(attrs={'id': 'id_ship_province'}),
    )
    ship_city = forms.CharField(
        label='收货城市', max_length=50,
        widget=forms.HiddenInput(attrs={'id': 'id_ship_city'}),
    )
    ship_district = forms.CharField(
        label='收货区县', max_length=50,
        widget=forms.HiddenInput(attrs={'id': 'id_ship_district'}),
    )
    ship_detail = forms.CharField(
        label='详细地址',
        widget=forms.Textarea(attrs={
            'class': 'form-control', 'rows': 2,
            'placeholder': '街道、门牌号、楼栋楼层等',
        }),
    )
    agree_terms = forms.BooleanField(
        label=_terms_label(),
        required=True,
        error_messages={'required': '请阅读并同意用户协议、隐私政策及免责声明'},
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'})
    )

    class Meta:
        model = User
        fields = ['phone', 'username']
        widgets = {
            'phone': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '请输入手机号'}),
            'username': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '登录用户名'}),
        }

    def clean_password_confirm(self):
        pwd = self.cleaned_data.get('password')
        pwd2 = self.cleaned_data.get('password_confirm')
        if pwd and pwd2 and pwd != pwd2:
            raise forms.ValidationError('两次输入的密码不一致')
        return pwd2

    def clean_phone(self):
        phone = (self.cleaned_data.get('phone') or '').strip()
        if not phone or len(phone) != 11 or not phone.isdigit():
            raise forms.ValidationError('请输入11位手机号')
        if phone_taken_for_type(phone, 'customer'):
            raise forms.ValidationError('该手机号已注册终端客户账号，请直接登录或使用其他手机号')
        return phone

    def clean_ship_phone(self):
        phone = (self.cleaned_data.get('ship_phone') or '').strip()
        if not phone:
            raise forms.ValidationError('请填写收货电话')
        return phone

    def clean(self):
        cleaned = super().clean()
        for key, label in (
            ('ship_province', '省份'),
            ('ship_city', '城市'),
            ('ship_district', '区县'),
            ('ship_detail', '详细地址'),
        ):
            val = (cleaned.get(key) or '').strip()
            cleaned[key] = val
            if not val:
                self.add_error(key, f'请填写收货{label}')
        return cleaned


class UserAvatarForm(forms.Form):
    """用户头像上传"""
    avatar = forms.ImageField(
        label='上传头像',
        required=False,
        widget=forms.FileInput(attrs={
            'class': 'form-control',
            'accept': 'image/jpeg,image/png,image/webp,image/gif',
        }),
    )

    def clean_avatar(self):
        avatar = self.cleaned_data.get('avatar')
        if not avatar:
            return avatar
        if avatar.size > 2 * 1024 * 1024:
            raise forms.ValidationError('头像不能超过 2MB')
        content_type = (avatar.content_type or '').lower()
        if content_type and not content_type.startswith('image/'):
            raise forms.ValidationError('请上传图片文件（JPG/PNG/WebP）')
        return avatar


class CustomerProfileForm(forms.ModelForm):
    """终端用户资料修改表单"""
    class Meta:
        model = CustomerProfile
        fields = ['company_name', 'city', 'real_name']
        widgets = {
            'company_name': forms.TextInput(attrs={'class': 'form-control'}),
            'city': forms.TextInput(attrs={'class': 'form-control'}),
            'real_name': forms.TextInput(attrs={'class': 'form-control'}),
        }


class MerchantRegisterForm(forms.ModelForm):
    """商家入驻申请表单"""
    admin_phone = forms.CharField(
        label='管理员手机号', max_length=20,
        widget=forms.TextInput(attrs={'class': 'form-control'})
    )
    admin_password = forms.CharField(
        label='管理员密码', min_length=6,
        widget=forms.PasswordInput(attrs={'class': 'form-control'})
    )
    agree_terms = forms.BooleanField(
        label=_terms_label(),
        required=True,
        error_messages={'required': '请阅读并同意用户协议、隐私政策及免责声明'},
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'})
    )

    class Meta:
        model = Merchant
        fields = ['name', 'address', 'service_regions', 'contact_phone', 'customer_service_wechat']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control'}),
            'address': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'service_regions': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '如：上海,江苏,浙江'}),
            'contact_phone': forms.TextInput(attrs={'class': 'form-control'}),
            'customer_service_wechat': forms.TextInput(attrs={'class': 'form-control'}),
        }

    def clean_admin_phone(self):
        phone = self.cleaned_data.get('admin_phone')
        if phone_taken_for_type(phone, 'merchant_admin'):
            raise forms.ValidationError('该手机号已注册商家管理员账号')
        return phone


class AddressForm(forms.ModelForm):
    """收货地址表单（省 / 市 / 区县 + 详细地址）"""
    class Meta:
        model = Address
        fields = [
            'contact_name', 'phone', 'province', 'city', 'district',
            'town', 'village', 'detail', 'is_default',
        ]
        widgets = {
            'contact_name': forms.TextInput(attrs={'class': 'form-control'}),
            'phone': forms.TextInput(attrs={'class': 'form-control'}),
            'province': forms.HiddenInput(attrs={'id': 'id_province'}),
            'city': forms.HiddenInput(attrs={'id': 'id_city'}),
            'district': forms.HiddenInput(attrs={'id': 'id_district'}),
            'town': forms.HiddenInput(attrs={'id': 'id_town'}),
            'village': forms.HiddenInput(attrs={'id': 'id_village'}),
            'detail': forms.Textarea(attrs={
                'class': 'form-control', 'rows': 2,
                'placeholder': '街道、门牌号、楼栋楼层等',
            }),
            'is_default': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def clean(self):
        cleaned = super().clean()
        cleaned['town'] = ''
        cleaned['village'] = ''
        return cleaned


class ForgetPasswordForm(forms.Form):
    """忘记密码表单（需短信验证码）"""
    ACCOUNT_TYPE_CHOICES = [
        ('customer', '终端客户'),
        ('merchant', '商家/员工'),
    ]
    account_type = forms.ChoiceField(
        label='账号类型',
        choices=ACCOUNT_TYPE_CHOICES,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    phone = forms.CharField(label='手机号', max_length=20, widget=forms.TextInput(attrs={'class': 'form-control'}))
    verify_code = forms.CharField(
        label='短信验证码', max_length=6,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': '6位验证码'}),
    )
    new_password = forms.CharField(label='新密码', min_length=6, widget=forms.PasswordInput(attrs={'class': 'form-control'}))
    new_password_confirm = forms.CharField(label='确认新密码', widget=forms.PasswordInput(attrs={'class': 'form-control'}))

    def clean_phone(self):
        phone = self.cleaned_data.get('phone')
        account_type = self.cleaned_data.get('account_type', 'customer')
        from apps.accounts.user_utils import find_users_by_login_id
        portal = account_type if account_type in ('customer', 'merchant') else 'customer'
        if not find_users_by_login_id(phone, portal=portal).exists():
            raise forms.ValidationError('该手机号未注册此类型账号')
        return phone

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('new_password') != cleaned.get('new_password_confirm'):
            raise forms.ValidationError('两次输入的密码不一致')
        phone = cleaned.get('phone')
        code = cleaned.get('verify_code')
        if phone and code:
            from utils.sms import verify_sms_code
            if not verify_sms_code(phone, code):
                raise forms.ValidationError('验证码错误或已过期')
        return cleaned
