# -*- coding: utf-8 -*-
"""Legal pages and registration agree_terms tests."""
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.forms import CustomerRegisterForm, MerchantRegisterForm
from apps.accounts.models import Merchant

# Unicode escapes avoid encoding corruption on Windows editors/shells.
_TERMS = '\u7528\u6237\u534f\u8bae'      # ????
_PRIVACY = '\u9690\u79c1\u653f\u7b56'    # ????
_DISCLAIMER = '\u514d\u8d23\u58f0\u660e'  # ????
_SHANGHAI = '\u4e0a\u6d77'               # ??


class LegalPagesTest(TestCase):
    def setUp(self):
        self.client = Client()

    def test_terms_page_ok(self):
        response = self.client.get(reverse('terms_of_service'), follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, _TERMS)

    def test_privacy_page_ok(self):
        response = self.client.get(reverse('privacy_policy'), follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, _PRIVACY)

    def test_disclaimer_page_ok(self):
        response = self.client.get(reverse('disclaimer'), follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, _DISCLAIMER)


class RegistrationAgreeTermsTest(TestCase):
    def setUp(self):
        self.merchant = Merchant.objects.create(
            name='Test Merchant',
            status='approved',
            invite_code='MREG001',
        )

    def _customer_form_data(self, **overrides):
        data = {
            'phone': '13900001111',
            'username': 'cust1',
            'password': 'pass1234',
            'password_confirm': 'pass1234',
            'invite_code': 'MREG001',
            'company_name': 'Test Co',
            'province': _SHANGHAI,
            'city': _SHANGHAI,
            'real_name': 'Zhang',
            'agree_terms': True,
        }
        data.update(overrides)
        return data

    def test_customer_register_requires_agree_terms(self):
        form = CustomerRegisterForm(data=self._customer_form_data(agree_terms=False))
        self.assertFalse(form.is_valid())
        self.assertIn('agree_terms', form.errors)

    def test_customer_register_valid_with_agree_terms(self):
        form = CustomerRegisterForm(data=self._customer_form_data(
            phone='13900001112',
            username='cust2',
        ))
        self.assertTrue(form.is_valid(), form.errors)

    def test_merchant_register_requires_agree_terms(self):
        form = MerchantRegisterForm(data={
            'name': 'New Merchant',
            'address': _SHANGHAI,
            'service_regions': _SHANGHAI,
            'contact_phone': '021-12345678',
            'admin_phone': '13800001111',
            'admin_password': 'pass1234',
            'agree_terms': False,
        })
        self.assertFalse(form.is_valid())
        self.assertIn('agree_terms', form.errors)
