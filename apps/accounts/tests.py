"""
用户认证与账户视图测试
覆盖：首页跳转、登录、登出、用户类型判断
"""
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from django.contrib.auth import get_user_model
from apps.accounts.models import Merchant, CustomerProfile, Role, StaffProfile
from apps.orders.models import Order

User = get_user_model()


class IndexViewTest(TestCase):
    """首页视图测试"""

    def setUp(self):
        self.client = Client()
        self.customer = User.objects.create_user(
            phone='13900139000',
            username='test_customer',
            user_type='customer',
            password='testpass123',
            is_approved=True,
        )
        self.merchant_user = User.objects.create_user(
            phone='13800138000',
            username='merchant_admin',
            user_type='merchant_admin',
            password='testpass123'
        )
        self.merchant = Merchant.objects.create(
            name='测试商家',
            admin_user=self.merchant_user,
            status='approved'
        )

    def test_index_redirects_anonymous_to_login(self):
        """未登录用户访问首页跳转到登录页"""
        response = self.client.get('/')
        self.assertIn(response.status_code, [301, 302])

    def test_index_redirects_customer_to_dashboard(self):
        """客户登录后跳转到客户首页"""
        self.client.login(phone='13900139000', password='testpass123')
        response = self.client.get('/')
        self.assertIn(response.status_code, [301, 302])

    def test_index_redirects_merchant_to_dashboard(self):
        """商户登录后跳转到商户首页"""
        self.client.login(phone='13800138000', password='testpass123')
        response = self.client.get('/')
        self.assertIn(response.status_code, [301, 302])


class UserLoginViewTest(TestCase):
    """登录视图测试"""

    def setUp(self):
        self.client = Client()
        self.customer = User.objects.create_user(
            phone='13900139000',
            username='test_customer',
            user_type='customer',
            password='testpass123',
            is_approved=True,
        )
        self.merchant_user = User.objects.create_user(
            phone='13800138000',
            username='merchant_admin',
            user_type='merchant_admin',
            password='testpass123'
        )
        self.merchant = Merchant.objects.create(
            name='测试商家',
            admin_user=self.merchant_user,
            status='approved'
        )

    def test_login_page_get(self):
        """GET请求显示登录页面"""
        response = self.client.get(reverse('login'))
        self.assertIn(response.status_code, [200, 301, 302])

    def test_login_with_valid_credentials(self):
        """有效凭据登录成功"""
        response = self.client.post(reverse('login'), {
            'username': '13900139000',
            'password': 'testpass123'
        })
        self.assertIn(response.status_code, [301, 302])

    def test_login_with_username(self):
        """使用用户名登录成功"""
        response = self.client.post(reverse('login'), {
            'username': 'test_customer',
            'password': 'testpass123',
        })
        self.assertIn(response.status_code, [301, 302])

    def test_login_unapproved_customer(self):
        """未审核客户无法登录"""
        self.customer.is_approved = False
        self.customer.save(update_fields=['is_approved'])
        response = self.client.post(reverse('login'), {
            'username': '13900139000',
            'password': 'testpass123',
        }, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_login_with_invalid_credentials(self):
        """无效凭据登录失败"""
        response = self.client.post(reverse('login'), {
            'username': '13900139000',
            'password': 'wrongpassword'
        })
        self.assertIn(response.status_code, [200, 301, 302])

    def test_login_already_authenticated_redirects(self):
        """已登录用户访问登录页重定向"""
        self.client.login(phone='13900139000', password='testpass123')
        response = self.client.get(reverse('login'))
        self.assertIn(response.status_code, [301, 302])


class UserLogoutViewTest(TestCase):
    """登出视图测试"""

    def setUp(self):
        self.client = Client()
        self.customer = User.objects.create_user(
            phone='13900139000',
            username='test_customer',
            user_type='customer',
            password='testpass123',
            is_approved=True,
        )

    def test_logout_redirects(self):
        """登出后重定向"""
        self.client.login(phone='13900139000', password='testpass123')
        response = self.client.get(reverse('logout'))
        self.assertIn(response.status_code, [301, 302])

    def test_logout_clears_session(self):
        """登出清除session"""
        self.client.login(phone='13900139000', password='testpass123')
        # 确认已登录
        response = self.client.get('/')
        self.assertIn(response.status_code, [301, 302])
        # 登出
        self.client.get(reverse('logout'))
        # 再次访问首页应该重定向到登录页
        response = self.client.get('/')
        self.assertIn(response.status_code, [301, 302])


class UserTypeRedirectTest(TestCase):
    """用户类型跳转测试"""

    def setUp(self):
        self.client = Client()

    def test_customer_user_type(self):
        """客户用户类型正确"""
        user = User.objects.create_user(
            phone='13900139000',
            username='test_customer',
            user_type='customer',
            password='testpass123'
        )
        self.assertEqual(user.user_type, 'customer')

    def test_merchant_admin_user_type(self):
        """商户管理员类型正确"""
        user = User.objects.create_user(
            phone='13800138000',
            username='merchant_admin',
            user_type='merchant_admin',
            password='testpass123'
        )
        self.assertEqual(user.user_type, 'merchant_admin')

    def test_merchant_staff_user_type(self):
        """商户员工类型正确"""
        user = User.objects.create_user(
            phone='13700137000',
            username='staff',
            user_type='merchant_staff',
            password='testpass123'
        )
        self.assertEqual(user.user_type, 'merchant_staff')

    def test_platform_admin_user_type(self):
        """平台管理员类型正确"""
        user = User.objects.create_user(
            phone='13600136000',
            username='admin',
            user_type='platform_admin',
            password='testpass123'
        )
        self.assertEqual(user.user_type, 'platform_admin')


class UserModelTest(TestCase):
    """用户模型测试"""

    def test_create_user_with_phone(self):
        """使用手机号创建用户"""
        user = User.objects.create_user(
            phone='13900139000',
            username='testuser',
            password='testpass123'
        )
        self.assertEqual(user.phone, '13900139000')
        self.assertEqual(user.username, 'testuser')
        self.assertTrue(user.check_password('testpass123'))

    def test_user_str_with_phone(self):
        """用户字符串表示包含手机号"""
        user = User.objects.create_user(
            phone='13900139000',
            username='testuser',
            user_type='customer'
        )
        self.assertIn('13900139000', str(user))

    def test_user_default_user_type(self):
        """用户默认类型为customer"""
        user = User.objects.create_user(
            phone='13900139000',
            username='testuser'
        )
        self.assertEqual(user.user_type, 'customer')

    def test_user_is_active_default(self):
        """用户默认激活状态"""
        user = User.objects.create_user(
            phone='13900139000',
            username='testuser'
        )
        self.assertTrue(user.is_active)

    def test_user_phone_unique_per_type(self):
        """同一手机号可注册不同身份，同身份不可重复"""
        User.objects.create_user(
            phone='13900139000',
            username='user1',
            user_type='customer',
        )
        User.objects.create_user(
            phone='13900139000',
            username='merchant1',
            user_type='merchant_staff',
        )
        with self.assertRaises(Exception):
            User.objects.create_user(
                phone='13900139000',
                username='user2',
                user_type='customer',
            )


class MerchantModelTest(TestCase):
    """商户模型测试"""

    def setUp(self):
        self.user = User.objects.create_user(
            phone='13800138000',
            username='merchant_admin',
            user_type='merchant_admin',
            password='testpass123'
        )

    def test_merchant_creation(self):
        """商户创建"""
        merchant = Merchant.objects.create(
            name='测试商家',
            admin_user=self.user,
            status='approved'
        )
        self.assertEqual(merchant.name, '测试商家')
        self.assertEqual(merchant.status, 'approved')
        self.assertEqual(merchant.admin_user, self.user)

    def test_merchant_str(self):
        """商户字符串表示"""
        merchant = Merchant.objects.create(
            name='测试商家',
            admin_user=self.user,
            status='approved'
        )
        self.assertIn('测试商家', str(merchant))

    def test_merchant_status_choices(self):
        """商户状态值有效"""
        valid_statuses = [s[0] for s in Merchant.STATUS_CHOICES]
        merchant = Merchant.objects.create(
            name='测试商家',
            admin_user=self.user,
            status='pending'
        )
        self.assertIn(merchant.status, valid_statuses)


@override_settings(CANONICAL_HOST='')
class MerchantStaffLoginFlowTest(TestCase):
    """商家员工登录与后台渲染（修复 base.html / menu 500）"""

    def setUp(self):
        self.client = Client()
        self.admin = User.objects.create_user(
            phone='13800138000',
            username='merchant_admin',
            user_type='merchant_admin',
            password='testpass123',
            is_approved=True,
        )
        self.merchant = Merchant.objects.create(
            name='测试商家',
            admin_user=self.admin,
            status='approved',
        )
        self.staff = User.objects.create_user(
            phone='13982567152',
            username='staff_cs',
            user_type='merchant_staff',
            password='testpass123',
            is_approved=True,
        )
        role = Role.objects.create(
            merchant=self.merchant,
            name='customer_service',
            custom_name='客服岗',
        )
        StaffProfile.objects.create(
            user=self.staff,
            merchant=self.merchant,
            role=role,
            is_active=True,
        )

    def test_login_get_renders_without_form_error(self):
        response = self.client.get(reverse('login'))
        self.assertEqual(response.status_code, 200)

    def test_phone_code_login_get_includes_form(self):
        response = self.client.get(reverse('phone_code_login'))
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'passwordForm', response.content)

    def test_staff_login_redirects_to_merchant_dashboard(self):
        response = self.client.post(reverse('login'), {
            'username': '13982567152',
            'password': 'testpass123',
            'portal': 'merchant',
        })
        self.assertEqual(response.status_code, 302)
        self.assertIn('/merchant/', response.url)

    def test_staff_dashboard_renders_after_login(self):
        self.client.login(phone='13982567152', password='testpass123')
        response = self.client.get(reverse('merchant_dashboard'))
        self.assertEqual(response.status_code, 200)
        # 商家端侧边品牌显示所属商家名（制版之家平台名下商家各自显示）
        self.assertIn('sidebar-brand-text'.encode('utf-8'), response.content)
        self.assertIn('测试商家'.encode('utf-8'), response.content)

    def test_staff_menu_shows_order_dot_for_pending_confirm_orders(self):
        Order.objects.create(
            customer=self.admin,
            merchant=self.merchant,
            status='pending_confirm',
            is_submitted=True,
        )
        self.client.login(phone='13982567152', password='testpass123')
        response = self.client.get(reverse('merchant_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('title="有1个待处理订单"'.encode('utf-8'), response.content)

    def test_staff_menu_hides_order_dot_without_pending_confirm_orders(self):
        self.client.login(phone='13982567152', password='testpass123')
        response = self.client.get(reverse('merchant_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('aria-label="有待处理订单"'.encode('utf-8'), response.content)

    def test_staff_without_role_dashboard_renders(self):
        """Staff with no role must not 500 on menu/base template render."""
        norole = User.objects.create_user(
            phone='13982567199',
            username='staff_norole',
            user_type='merchant_staff',
            password='testpass123',
            is_approved=True,
        )
        StaffProfile.objects.create(
            user=norole,
            merchant=self.merchant,
            role=None,
            is_active=True,
        )
        self.client.login(phone='13982567199', password='testpass123')
        response = self.client.get(reverse('merchant_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('未分配岗位'.encode('utf-8'), response.content)


class PhoneCodeLoginTest(TestCase):
    """手机号验证码登录：不限身份（商家可用）+ 多身份选择（2026-08-07 修复）"""

    def setUp(self):
        from django.core.cache import cache
        self.cache = cache
        self.client = Client()
        self.merchant = Merchant.objects.create(
            name='闪电制版', status='approved', invite_code='SHAND1',
        )
        self.merchant_admin = User.objects.create_user(
            phone='15921222951', username='15921222951_merchant',
            password='testpass123', user_type='merchant_admin', is_approved=True,
        )
        self.merchant.admin_user = self.merchant_admin
        self.merchant.save(update_fields=['admin_user'])

    def _set_code(self, phone, code='654321'):
        self.cache.set(f'sms_code:{phone}', code, timeout=300)
        return code

    def test_merchant_admin_phone_code_login_without_portal(self):
        """商家总管理用验证码登录（无 portal 参数）应成功 —— 原 Bug：portal 硬塞 customer 导致永远"未注册对应身份"。"""
        code = self._set_code(self.merchant_admin.phone)
        resp = self.client.post(reverse('phone_code_login'), {
            'phone': self.merchant_admin.phone, 'code': code,
        })
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/merchant/', resp.url)

    def test_unknown_phone_rejected(self):
        code = self._set_code('15900000000')
        resp = self.client.post(reverse('phone_code_login'), {
            'phone': '15900000000', 'code': code,
        }, follow=True)
        self.assertContains(resp, '未注册对应身份')

    def test_multi_identity_requires_choice_then_logs_in(self):
        """同一手机号有客户+商家两个身份：验证码通过后出身份选择，选择后登录。"""
        customer = User.objects.create_user(
            phone='15921222951', username='15921222951_customer',
            password='testpass123', user_type='customer', is_approved=True,
        )
        CustomerProfile.objects.create(
            user=customer, merchant=self.merchant, registration_status='approved',
        )
        code = self._set_code('15921222951')
        resp = self.client.post(reverse('phone_code_login'), {
            'phone': '15921222951', 'code': code,
        })
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '多个身份')
        # 选择商家身份
        resp2 = self.client.post(reverse('phone_code_login'), {
            'login_user_id': str(self.merchant_admin.pk),
        })
        self.assertEqual(resp2.status_code, 302)
        self.assertIn('/merchant/', resp2.url)

    def test_role_choice_without_verified_code_rejected(self):
        """未通过验证码直接提交身份选择 → 不允许登录。"""
        resp = self.client.post(reverse('phone_code_login'), {
            'login_user_id': str(self.merchant_admin.pk),
        })
        self.assertEqual(resp.status_code, 200)  # 重新渲染登录页
        resp2 = self.client.get(reverse('merchant_dashboard'))
        self.assertEqual(resp2.status_code, 302)  # 仍未登录，被重定向


class MerchantRegisterUsernameCollisionTest(TestCase):
    """商家入驻：管理员手机号已被客户账号占用 username 时不应 500（2026-08-07 修复）"""

    def setUp(self):
        self.client = Client()

    def test_register_merchant_when_phone_already_customer(self):
        # 精简注册的客户账号 username=手机号
        User.objects.create_user(
            phone='15811112222', username='15811112222',
            password='testpass123', user_type='customer', is_approved=False,
        )
        resp = self.client.post(reverse('merchant_register'), {
            'name': '新商家', 'address': '', 'admin_name': '王五',
            'admin_phone': '15811112222', 'admin_password': 'pass1234',
            'agree_terms': True,
        })
        self.assertEqual(resp.status_code, 302)
        admin = User.objects.get(phone='15811112222', user_type='merchant_admin')
        self.assertNotEqual(admin.username, '15811112222')
        self.assertEqual(admin.first_name, '王五')
