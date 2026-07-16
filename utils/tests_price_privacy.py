import json
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import CustomerProfile, Merchant
from apps.orders.models import Order, OrderItem
from apps.products.models import ProductSpec
from utils.member_pricing_layout import build_member_pricing_context
from utils.order_spec_catalog import build_order_spec_data
from utils.pricing_tiers import get_customer_price


User = get_user_model()


class MerchantPriceReferencePrivacyTest(TestCase):
    def setUp(self):
        self.merchant_user = User.objects.create_user(
            phone='wxprint01',
            username='wxprint01',
            user_type='merchant_admin',
            password='admin123',
            is_approved=True,
        )
        self.merchant = Merchant.objects.create(
            name='External Merchant',
            admin_user=self.merchant_user,
            status='approved',
        )
        self.customer_user = User.objects.create_user(
            phone='wxprint02',
            username='wxprint02',
            user_type='customer',
            password='admin123',
            is_approved=True,
        )
        self.profile = CustomerProfile.objects.create(
            user=self.customer_user,
            merchant=self.merchant,
            company_name='External Customer',
            pricing_tier=3,
            custom_prices='{}',
        )

    def test_hidden_platform_reference_returns_zero_without_customer_quote(self):
        price = get_customer_price(
            self.profile,
            'etching_concave',
            'magnesium',
            '2.0',
        )

        self.assertEqual(price, Decimal('0'))

    def test_customer_quote_still_takes_priority(self):
        self.profile.custom_prices = json.dumps({
            'etching_concave_magnesium_2.0': '8.88',
        })
        self.profile.save(update_fields=['custom_prices'])

        price = get_customer_price(
            self.profile,
            'etching_concave',
            'magnesium',
            '2.0',
        )

        self.assertEqual(price, Decimal('8.88'))

    def test_allowed_merchant_can_still_use_platform_reference(self):
        self.merchant.allow_platform_price_reference = True
        self.merchant.save(update_fields=['allow_platform_price_reference'])
        self.profile.refresh_from_db()

        price = get_customer_price(
            self.profile,
            'etching_concave',
            'magnesium',
            '2.0',
        )

        self.assertGreater(price, Decimal('0'))

    def test_member_pricing_context_does_not_prefill_reference(self):
        pricing = build_member_pricing_context(self.profile)

        self.assertFalse(pricing['show_platform_reference'])
        self.assertEqual(pricing['etching']['columns'][0]['current_price'], '')

    def test_order_spec_catalog_marks_unquoted_specs(self):
        ProductSpec.objects.create(
            product_name='etching_concave',
            material='magnesium',
            thickness='2.0',
            is_platform_preset=True,
            is_active=True,
        )

        spec_data = build_order_spec_data(self.profile)
        thicknesses = next(
            product['materials']['magnesium']['thicknesses']
            for category in spec_data.values()
            for product in category['products'].values()
            if 'magnesium' in product['materials']
        )
        spec = thicknesses[0]

        self.assertEqual(spec['price'], '0')
        self.assertFalse(spec['has_price'])
        self.assertEqual(spec['price_label'], '待商家报价')

    def test_unquoted_order_audit_requires_then_refreshes_customer_quote(self):
        self.client.login(phone='wxprint01', password='admin123')
        order = Order.objects.create(
            customer=self.customer_user,
            merchant=self.merchant,
            status='pending_confirm',
            is_submitted=True,
        )
        item = OrderItem.objects.create(
            order=order,
            product_name='etching_concave',
            material='magnesium',
            thickness='2.0',
            length_mm=Decimal('100'),
            width_mm=Decimal('50'),
            quantity=1,
            unit_price=Decimal('0'),
        )
        order.update_total()

        url = reverse('merchant_order_detail', args=[order.pk])
        response = self.client.post(url, {'action': 'audit'})

        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.status, 'pending_confirm')

        self.profile.custom_prices = json.dumps({
            'etching_concave_magnesium_2.0': '8.88',
        })
        self.profile.save(update_fields=['custom_prices'])

        response = self.client.post(url, {'action': 'audit'})

        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual(order.status, 'design_confirmed')
        self.assertEqual(item.unit_price, Decimal('8.88'))
        self.assertGreater(order.total_amount, Decimal('0'))
