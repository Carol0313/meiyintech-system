from django.test import TestCase, Client, override_settings
from django.contrib.auth import get_user_model
from django.urls import reverse

from apps.accounts.models import Merchant
from apps.merchant_platform.models import Factory
from utils.default_factories import ensure_default_factories, DEFAULT_FACTORY_CODES

User = get_user_model()


@override_settings(SECURE_SSL_REDIRECT=False)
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
        self.client = Client()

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

    def test_factory_list_does_not_auto_create_or_recreate(self):
        """打开工厂列表不再自动预置；删除后刷新也不再重建。"""
        self.assertTrue(self.client.login(phone='13800138999', password='testpass123'))
        resp = self.client.get(reverse('factory_list'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Factory.objects.filter(merchant=self.merchant).count(), 0)

        ensure_default_factories(self.merchant)
        shanghai = Factory.objects.get(merchant=self.merchant, code='shanghai')
        del_resp = self.client.post(reverse('factory_delete', args=[shanghai.pk]))
        self.assertEqual(del_resp.status_code, 302)
        self.assertFalse(
            Factory.objects.filter(merchant=self.merchant, code='shanghai').exists()
        )
        resp = self.client.get(reverse('factory_list'))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(
            Factory.objects.filter(merchant=self.merchant, code='shanghai').exists()
        )
