"""?????????"""
from types import SimpleNamespace

from django.test import SimpleTestCase

from utils.order_edit_policy import get_merchant_edit_policy


class OrderEditPolicyTest(SimpleTestCase):
    def _order(self, status, production_started_at=None):
        return SimpleNamespace(
            status=status,
            production_started_at=production_started_at,
        )

    def test_cancelled_order_not_editable(self):
        policy = get_merchant_edit_policy(self._order('cancelled'))
        self.assertFalse(policy.can_edit_any)
        self.assertFalse(policy.can_cancel)

    def test_in_production_allows_notes_and_depth_only(self):
        policy = get_merchant_edit_policy(self._order('in_production'))
        self.assertTrue(policy.can_edit_order_notes)
        self.assertTrue(policy.can_edit_depth)
        self.assertFalse(policy.can_cancel)
        self.assertFalse(policy.can_edit_delivery)

    def test_processing_allows_full_edit_before_production(self):
        policy = get_merchant_edit_policy(self._order('paid'))
        self.assertTrue(policy.can_cancel)
        self.assertTrue(policy.can_edit_delivery)
        self.assertTrue(policy.can_edit_urgent)

    def test_processing_disallows_cancel_after_production_started(self):
        from django.utils import timezone
        policy = get_merchant_edit_policy(
            self._order('paid', production_started_at=timezone.now()),
        )
        self.assertFalse(policy.can_cancel)
        self.assertTrue(policy.can_edit_delivery)

    def test_shipped_only_notes(self):
        policy = get_merchant_edit_policy(self._order('shipped'))
        self.assertTrue(policy.can_edit_order_notes)
        self.assertFalse(policy.can_edit_depth)
        self.assertFalse(policy.can_cancel)
