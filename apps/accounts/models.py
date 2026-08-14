"""
用户认证与角色体系模型
包含：统一用户表、终端用户资料、商家资料、商家员工资料、岗位角色
"""

import uuid
from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """统一用户表，扩展Django内置User，支持多角色体系"""
    USER_TYPE_CHOICES = [
        ('platform_admin', '总平台管理员'),
        ('merchant_admin', '商家管理员'),
        ('merchant_staff', '商家员工'),
        ('customer', '终端用户'),
    ]
    user_type = models.CharField('用户类型', max_length=20, choices=USER_TYPE_CHOICES, default='customer')
    phone = models.CharField('手机号', max_length=20, blank=True, null=True)
    avatar = models.ImageField('头像', upload_to='avatars/', blank=True, null=True)
    is_approved = models.BooleanField('是否审核通过', default=False)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    # 指定phone为登录字段
    USERNAME_FIELD = 'phone'
    REQUIRED_FIELDS = ['username']

    class Meta:
        verbose_name = '用户'
        verbose_name_plural = '用户'
        constraints = [
            models.UniqueConstraint(
                fields=['phone', 'user_type'],
                condition=models.Q(phone__isnull=False) & ~models.Q(phone=''),
                name='accounts_user_unique_phone_per_type',
            ),
        ]

    def __str__(self):
        return f"{self.phone or self.username} ({self.get_user_type_display()})"

    def get_profile(self):
        """获取用户的扩展资料对象"""
        if self.user_type == 'customer':
            return getattr(self, 'customer_profile', None)
        elif self.user_type in ('merchant_admin', 'merchant_staff'):
            return getattr(self, 'staff_profile', None)
        return None

    def get_effective_customer_profile(self):
        """获取实际业务用的 CustomerProfile（子账号返回父账号的）"""
        profile = getattr(self, 'customer_profile', None)
        if profile and not profile.is_main_account and profile.parent:
            return profile.parent
        return profile


class Merchant(models.Model):
    """商家（商户）资料"""
    STATUS_CHOICES = [
        ('pending', '待审核'),
        ('approved', '已通过'),
        ('rejected', '已拒绝'),
        ('frozen', '已冻结'),
    ]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField('商家名称', max_length=200)
    address = models.TextField('商家地址', blank=True)
    service_regions = models.TextField('服务区域（省份）', default='', blank=True)
    contact_phone = models.CharField('联系电话', max_length=20, blank=True)
    customer_service_wechat = models.CharField('客服微信号', max_length=50, blank=True)
    status = models.CharField('状态', max_length=20, choices=STATUS_CHOICES, default='pending')
    annual_fee_paid = models.BooleanField('开户服务费已支付', default=False)
    allow_platform_price_reference = models.BooleanField(
        '允许使用平台参考价',
        default=False,
        help_text='关闭后，商家端和客户下单不会回退显示平台默认价格，必须由商家给客户单独报价。',
    )
    invite_code = models.CharField('商家邀请码', max_length=20, unique=True, blank=True)
    max_sub_accounts = models.PositiveIntegerField('子账号上限', default=5)
    admin_user = models.OneToOneField(
        User, on_delete=models.CASCADE, related_name='managed_merchant',
        verbose_name='商家管理员', null=True, blank=True
    )
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '商家'
        verbose_name_plural = '商家'

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.invite_code:
            self.invite_code = self._generate_invite_code()
        super().save(*args, **kwargs)

    def _generate_invite_code(self):
        """生成唯一邀请码"""
        code = 'M' + uuid.uuid4().hex[:6].upper()
        while Merchant.objects.filter(invite_code=code).exists():
            code = 'M' + uuid.uuid4().hex[:6].upper()
        return code


SHIP_DEADLINE_CHOICES = [
    ('before_9', '9点前寄出'),
    ('before_6', '6点前寄出'),
    ('same_day', '当日'),
]

CUSTOMER_CATEGORY_CHOICES = [
    ('printing', '印刷'),
    ('oem', '代加工'),
]

INVOICE_TYPE_CHOICES = [
    ('', '不指定'),
    ('normal', '普票'),
    ('special', '专票'),
]


class CustomerProfile(models.Model):
    """终端用户（客户）扩展资料"""
    REGISTRATION_STATUS_CHOICES = [
        ('pending', '待审核'),
        ('approved', '已通过'),
        ('rejected', '已拒绝'),
    ]
    user = models.OneToOneField(
        User, on_delete=models.CASCADE, related_name='customer_profile',
        verbose_name='关联用户'
    )
    company_name = models.CharField('公司名称', max_length=200, blank=True)
    city = models.CharField('城市', max_length=100, blank=True)
    real_name = models.CharField('真实姓名', max_length=50, blank=True)
    merchant = models.ForeignKey(
        Merchant, on_delete=models.CASCADE, related_name='customers',
        verbose_name='关联商家', null=True, blank=True,
        help_text='注册后由总平台分配商家；未分配前为空',
    )
    credit_limit = models.DecimalField('信用额度', max_digits=12, decimal_places=1, default=0)
    credit_used = models.DecimalField('已用额度', max_digits=12, decimal_places=1, default=0)
    invite_code = models.CharField('注册时填写的邀请码', max_length=20, blank=True)
    registration_status = models.CharField(
        '注册审核状态', max_length=20, choices=REGISTRATION_STATUS_CHOICES, default='pending'
    )
    rejection_reason = models.TextField('拒绝原因', blank=True)
    province = models.CharField('所在省份', max_length=50, blank=True)
    pricing_tier = models.PositiveSmallIntegerField('价格档位', default=3)
    custom_prices = models.TextField('客户自定义报价', default='{}', blank=True)
    last_order_note = models.TextField('上次订单备注', blank=True)  # 用于一键带入
    default_ship_deadline = models.CharField(
        '默认寄送时间', max_length=20, choices=SHIP_DEADLINE_CHOICES, blank=True,
    )
    default_special_requests = models.TextField('默认特殊要求', blank=True)
    customer_category = models.CharField(
        '客户性质', max_length=20, choices=CUSTOMER_CATEGORY_CHOICES, blank=True,
    )
    need_invoice = models.BooleanField('是否需要开票', default=False)
    invoice_type = models.CharField(
        '发票类型', max_length=20, choices=INVOICE_TYPE_CHOICES, blank=True, default='',
    )
    invoice_title = models.CharField('开票抬头', max_length=200, blank=True)
    invoice_tax_no = models.CharField('税号', max_length=50, blank=True)
    invoice_address_phone = models.CharField('地址电话', max_length=200, blank=True)
    invoice_bank = models.CharField('开户行', max_length=200, blank=True)
    invoice_bank_account = models.CharField('账号', max_length=50, blank=True)
    is_main_account = models.BooleanField('是否主账号', default=True)
    parent = models.ForeignKey(
        'self', on_delete=models.CASCADE, null=True, blank=True,
        related_name='sub_accounts', verbose_name='所属主账号'
    )
    max_sub_accounts = models.PositiveIntegerField('子账号上限', default=10)
    # 子账号功能权限（主账号忽略此字段，视为全部可用）
    VALID_SUB_PERMISSIONS = {
        'place_order', 'view_orders', 'manage_addresses', 'frame_tool', 'view_statements',
        'view_prices',
    }
    SUB_PERMISSION_CHOICES = [
        ('place_order', '下单'),
        ('view_orders', '我的订单'),
        ('manage_addresses', '地址管理'),
        ('frame_tool', '画框小工具'),
        ('view_statements', '对账单'),
        ('view_prices', '查看价格'),
    ]
    permissions = models.JSONField('子账号权限', default=dict, blank=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '终端用户资料'
        verbose_name_plural = '终端用户资料'

    def __str__(self):
        return f"{self.real_name or self.user.phone} - {self.company_name}"

    @property
    def credit_remaining(self):
        """剩余信用额度"""
        from utils.money_units import q1
        return q1(self.credit_limit - self.credit_used)

    def has_sub_permission(self, code):
        """主账号始终有权限；子账号按 permissions 校验。"""
        if self.is_main_account:
            return True
        if not code or code not in self.VALID_SUB_PERMISSIONS:
            return False
        perms = self.permissions or {}
        return bool(perms.get(code))

    def set_sub_permissions(self, codes):
        """根据权限码列表写入 permissions（仅保留合法码）。"""
        valid = [c for c in (codes or []) if c in self.VALID_SUB_PERMISSIONS]
        self.permissions = {c: True for c in valid}

    @classmethod
    def default_sub_permissions(cls):
        """新建子账号默认权限（全部开启，保持与历史行为一致）。"""
        return {c: True for c in cls.VALID_SUB_PERMISSIONS}


class Role(models.Model):
    """岗位角色（商家员工角色，支持全局预设和商家自定义）"""
    ROLE_NAME_CHOICES = [
        ('customer_service', '客服岗'),
        ('designer', '设计岗'),
        ('finance', '财务岗'),
        ('production', '生产岗'),
        ('admin', '总管理员'),
    ]
    VALID_PERMISSIONS = {
        'order_view', 'order_audit', 'order_edit', 'order_delete', 'order_production', 'order_ship',
        'design_layout', 'member_manage', 'factory_manage', 'spec_manage',
        'subaccount_manage', 'finance_manage',
    }
    DEFAULT_PERMISSION_CODES = {
        'admin': VALID_PERMISSIONS,
        'customer_service': {
            'order_view', 'order_audit', 'order_edit', 'order_ship',
            'member_manage', 'design_layout',
        },
        'designer': {
            'order_view', 'design_layout', 'order_production',
        },
        'finance': {
            'order_view', 'finance_manage', 'member_manage',
        },
        'production': {
            'order_view', 'order_production', 'order_ship', 'factory_manage',
        },
    }
    merchant = models.ForeignKey(
        Merchant, on_delete=models.CASCADE, related_name='roles',
        verbose_name='所属商家', null=True, blank=True
    )
    name = models.CharField('角色名称', max_length=50, choices=ROLE_NAME_CHOICES)
    custom_name = models.CharField('自定义名称', max_length=50, blank=True)
    permissions = models.JSONField('权限配置', default=dict, blank=True)
    is_platform_preset = models.BooleanField('是否平台预设', default=False)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '岗位角色'
        verbose_name_plural = '岗位角色'
        unique_together = ['merchant', 'name']

    def __str__(self):
        prefix = '[平台]' if self.is_platform_preset else f'[{self.merchant}]'
        return f"{prefix} {self.get_name_display()}"

    def has_permission(self, code):
        """校验角色是否拥有指定权限码"""
        if not code or code not in self.VALID_PERMISSIONS:
            return False
        perms = self.permissions or {}
        if not isinstance(perms, dict):
            return False
        return bool(perms.get(code))

    def set_permissions(self, codes):
        """根据权限码列表设置权限，自动过滤非法 key"""
        valid = {c for c in (codes or []) if c in self.VALID_PERMISSIONS}
        self.permissions = {c: True for c in valid}

    @classmethod
    def default_permissions_for(cls, role_name):
        """Return the default permission dict for a role name."""
        return {
            code: True
            for code in cls.DEFAULT_PERMISSION_CODES.get(role_name, set())
            if code in cls.VALID_PERMISSIONS
        }


class StaffProfile(models.Model):
    """商家员工（含商家管理员）扩展资料"""
    user = models.OneToOneField(
        User, on_delete=models.CASCADE, related_name='staff_profile',
        verbose_name='关联用户'
    )
    merchant = models.ForeignKey(
        Merchant, on_delete=models.CASCADE, related_name='staff',
        verbose_name='所属商家'
    )
    role = models.ForeignKey(
        Role, on_delete=models.SET_NULL, related_name='staff',
        verbose_name='岗位角色', null=True, blank=True
    )
    allowed_factories = models.ManyToManyField(
        'merchant_platform.Factory', blank=True,
        related_name='authorized_staff', verbose_name='可访问工厂',
    )
    is_active = models.BooleanField('是否启用', default=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '员工资料'
        verbose_name_plural = '员工资料'

    def __str__(self):
        return f"{self.user.phone or self.user.username} - {self.merchant.name}"


class MerchantLoginLog(models.Model):
    """Successful login audit trail for merchant admins and staff."""
    LOGIN_METHOD_CHOICES = [
        ('password', '账号密码'),
        ('phone_code', '手机验证码'),
        ('manual_choice', '身份选择'),
    ]

    merchant = models.ForeignKey(
        Merchant, on_delete=models.CASCADE, related_name='login_logs',
        verbose_name='所属商家',
    )
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name='merchant_login_logs',
        verbose_name='登录用户',
    )
    staff_profile = models.ForeignKey(
        StaffProfile, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='login_logs', verbose_name='员工资料',
    )
    role = models.ForeignKey(
        Role, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='login_logs', verbose_name='岗位',
    )
    role_name = models.CharField('岗位编码', max_length=50, blank=True)
    role_label = models.CharField('岗位名称', max_length=50, blank=True)
    login_method = models.CharField(
        '登录方式', max_length=20, choices=LOGIN_METHOD_CHOICES, default='password',
    )
    ip_address = models.GenericIPAddressField('IP地址', null=True, blank=True)
    user_agent = models.TextField('设备信息', blank=True)
    created_at = models.DateTimeField('登录时间', auto_now_add=True)

    class Meta:
        verbose_name = '商户登录日志'
        verbose_name_plural = '商户登录日志'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['merchant', '-created_at']),
            models.Index(fields=['user', '-created_at']),
            models.Index(fields=['role_name', '-created_at']),
        ]

    def __str__(self):
        return f"{self.merchant} - {self.user} - {self.created_at:%Y-%m-%d %H:%M:%S}"


class Address(models.Model):
    """收货地址"""
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name='addresses',
        verbose_name='所属用户'
    )
    contact_name = models.CharField('联系人姓名', max_length=50)
    phone = models.CharField('联系电话', max_length=20)
    province = models.CharField('省份', max_length=50)
    city = models.CharField('城市', max_length=50)
    district = models.CharField('区县', max_length=50, blank=True)
    town = models.CharField('乡镇/街道', max_length=100, blank=True)
    village = models.CharField('村/社区', max_length=100, blank=True)
    detail = models.TextField('详细地址')
    is_default = models.BooleanField('默认地址', default=False)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '收货地址'
        verbose_name_plural = '收货地址'
        ordering = ['-is_default', '-created_at']

    def __str__(self):
        parts = [self.province, self.city, self.district, self.town, self.village, self.detail]
        return f"{self.contact_name} {self.phone} {''.join(p for p in parts if p)}"

    def save(self, *args, **kwargs):
        # 确保只有一个默认地址
        if self.is_default:
            Address.objects.filter(user=self.user).update(is_default=False)
        super().save(*args, **kwargs)
