"""?????????"""
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.models import Merchant, StaffProfile
from apps.merchant_platform.models import Factory
from utils.factory_access import get_staff_accessible_factories, staff_can_access_factory

User = get_user_model()


class FactoryAccessTest(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            phone='13800000001',
            username='merchant_admin',
            password='testpass123',
            user_type='merchant_admin',
        )
        self.merchant = Merchant.objects.create(
            name='????',
            admin_user=self.admin,
            status='approved',
            invite_code='MTEST01',
        )
        self.staff_user = User.objects.create_user(
            phone='13800000002',
            username='staff_nantong',
            password='testpass123',
            user_type='merchant_staff',
            is_approved=True,
        )
        self.staff = StaffProfile.objects.create(
            user=self.staff_user,
            merchant=self.merchant,
            is_active=True,
        )
        self.factory_gz = Factory.objects.create(
            merchant=self.merchant,
            name='???',
            code='guangzhou',
            is_active=True,
        )
        self.factory_nt = Factory.objects.create(
            merchant=self.merchant,
            name='???',
            code='nantong',
            is_active=True,
        )

    def test_admin_sees_all_active_factories(self):
        qs = get_staff_accessible_factories(self.admin, self.merchant)
        self.assertEqual(qs.count(), 2)

    def test_staff_without_restriction_sees_all(self):
        qs = get_staff_accessible_factories(self.staff_user, self.merchant)
        self.assertEqual(qs.count(), 2)

    def test_staff_with_allowed_factories_sees_subset(self):
        self.staff.allowed_factories.set([self.factory_nt])
        qs = get_staff_accessible_factories(self.staff_user, self.merchant)
        self.assertEqual(list(qs), [self.factory_nt])

    def test_staff_can_access_factory_respects_assignment(self):
        self.staff.allowed_factories.set([self.factory_nt])
        self.assertTrue(
            staff_can_access_factory(self.staff_user, self.factory_nt, self.merchant),
        )
        self.assertFalse(
            staff_can_access_factory(self.staff_user, self.factory_gz, self.merchant),
        )

    def test_admin_can_access_any_factory(self):
        self.assertTrue(
            staff_can_access_factory(self.admin, self.factory_gz, self.merchant),
        )

    def test_inactive_factory_not_accessible(self):
        self.factory_nt.is_active = False
        self.factory_nt.save(update_fields=['is_active'])
        self.staff.allowed_factories.set([self.factory_nt])
        self.assertFalse(
            staff_can_access_factory(self.staff_user, self.factory_nt, self.merchant),
        )
