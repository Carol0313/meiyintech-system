from django.test import TestCase
from django.contrib.auth import get_user_model

from apps.accounts.models import Merchant
from apps.merchant_platform.models import Factory
from utils.default_factories import ensure_default_factories, DEFAULT_FACTORY_CODES

User = get_user_model()


class DefaultFactoriesTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            phone='13800138999',
            username='factory_admin',
            password='testpass123',
            user_type='merchant_admin',
            is_approved=True,
            is_active=True,
        )
        self.merchant = Merchant.objects.create(
            name='测试商家',
            admin_user=self.admin,
            status='approved',
            invite_code='TCODE1',
        )

    def test_ensure_creates_three_factories(self):
        created = ensure_default_factories(self.merchant)
        self.assertEqual(len(created), 3)
        codes = set(
            Factory.objects.filter(merchant=self.merchant).values_list('code', flat=True)
        )
        self.assertTrue(DEFAULT_FACTORY_CODES.issubset(codes))
        shanghai = Factory.objects.get(merchant=self.merchant, code='shanghai')
        self.assertEqual(shanghai.name, '上海工厂')
        self.assertIn('雕刻', shanghai.description)

    def test_ensure_is_idempotent(self):
        ensure_default_factories(self.merchant)
        shanghai = Factory.objects.get(merchant=self.merchant, code='shanghai')
        shanghai.description = '管理员已改'
        shanghai.name = '上海定制名'
        shanghai.save()
        again = ensure_default_factories(self.merchant)
        self.assertEqual(again, [])
        shanghai.refresh_from_db()
        self.assertEqual(shanghai.description, '管理员已改')
        self.assertEqual(shanghai.name, '上海定制名')
