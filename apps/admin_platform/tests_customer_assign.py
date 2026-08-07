# -*- coding: utf-8 -*-
"""Platform customer assignment (no invite-code registration)."""
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Address, CustomerProfile, Merchant, User


class CustomerRegisterNoInviteTest(TestCase):
    def setUp(self):
        self.client = Client()

    def test_register_without_invite_creates_unassigned_pending(self):
        response = self.client.post(reverse('customer_register'), {
            'phone': '13912345001',
            'password': 'pass1234',
            'password_confirm': 'pass1234',
            'company_name': 'Unassigned Co',
            'province': '上海',
            'agree_terms': True,
        })
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(phone='13912345001', user_type='customer')
        profile = user.customer_profile
        self.assertIsNone(profile.merchant_id)
        self.assertEqual(profile.registration_status, 'pending')
        self.assertFalse(user.is_approved)
        self.assertEqual(profile.province, '上海')
        self.assertEqual(profile.pricing_tier, 1)
        # 精简注册不再创建默认收货地址（首次下单时在「我的地址」补充）
        self.assertFalse(Address.objects.filter(user=user).exists())


class PlatformAssignCustomerTest(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            phone='13800000001',
            username='padmin1',
            password='pass1234',
            user_type='platform_admin',
            is_approved=True,
            is_staff=True,
        )
        self.merchant = Merchant.objects.create(
            name='Assign Target',
            status='approved',
            invite_code='MASSIGN1',
        )
        self.customer = User.objects.create_user(
            phone='13912345002',
            username='cust_assign',
            password='pass1234',
            user_type='customer',
            is_approved=False,
        )
        self.profile = CustomerProfile.objects.create(
            user=self.customer,
            merchant=None,
            company_name='Need Assign',
            registration_status='pending',
            province='上海',
        )
        self.client = Client()
        self.client.force_login(self.admin)

    def test_assign_customer_to_merchant(self):
        response = self.client.post(
            reverse('admin_customer_assign', args=[self.profile.id]),
            {'merchant_id': str(self.merchant.id)},
        )
        self.assertEqual(response.status_code, 302)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.merchant_id, self.merchant.id)
        self.assertEqual(self.profile.registration_status, 'pending')
        self.customer.refresh_from_db()
        self.assertFalse(self.customer.is_approved)

    def test_customers_list_shows_unassigned(self):
        response = self.client.get(reverse('admin_customers') + '?status=unassigned')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Need Assign')
