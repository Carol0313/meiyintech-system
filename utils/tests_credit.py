"""??????/?????"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.models import CustomerProfile, Merchant
from apps.orders.models import Order
from utils.credit import release_credit, retry_pending_payment_order, try_charge_credit

User = get_user_model()


class CreditTest(TestCase):
    def setUp(self):
        admin = User.objects.create_user(
            phone='13800000099',
            username='admin',
            password='testpass123',
            user_type='merchant_admin',
        )
        self.merchant = Merchant.objects.create(
            name='????',
            admin_user=admin,
            status='approved',
            invite_code='MCRED01',
        )
        self.user = User.objects.create_user(
            phone='13900009999',
            username='credit_user',
            password='testpass123',
            user_type='customer',
            is_approved=True,
        )
        self.profile = CustomerProfile.objects.create(
            user=self.user,
            merchant=self.merchant,
            credit_limit=Decimal('1000.00'),
            credit_used=Decimal('0.00'),
            registration_status='approved',
        )

    def test_charge_success(self):
        ok, msg = try_charge_credit(self.user, Decimal('200.00'))
        self.assertTrue(ok)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.credit_used, Decimal('200.00'))
        self.assertEqual(self.profile.credit_remaining, Decimal('800.00'))

    def test_charge_insufficient_credit(self):
        ok, msg = try_charge_credit(self.user, Decimal('1500.00'))
        self.assertFalse(ok)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.credit_used, Decimal('0.00'))

    def test_release_credit(self):
        try_charge_credit(self.user, Decimal('300.00'))
        release_credit(self.user, Decimal('100.00'))
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.credit_used, Decimal('200.00'))

    def test_charge_zero_amount_ok(self):
        ok, _ = try_charge_credit(self.user, Decimal('0'))
        self.assertTrue(ok)

    def test_retry_pending_payment_success(self):
        order = Order.objects.create(
            customer=self.user,
            merchant=self.merchant,
            status='pending_payment',
            total_amount=Decimal('200.00'),
            is_submitted=True,
        )
        ok, msg = retry_pending_payment_order(order, self.user)
        self.assertTrue(ok)
        order.refresh_from_db()
        self.assertEqual(order.status, 'paid')
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.credit_used, Decimal('200.00'))

    def test_retry_pending_payment_insufficient_credit(self):
        order = Order.objects.create(
            customer=self.user,
            merchant=self.merchant,
            status='pending_payment',
            total_amount=Decimal('1500.00'),
            is_submitted=True,
        )
        ok, msg = retry_pending_payment_order(order, self.user)
        self.assertFalse(ok)
        order.refresh_from_db()
        self.assertEqual(order.status, 'pending_payment')
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.credit_used, Decimal('0.00'))
