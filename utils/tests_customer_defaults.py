"""????????????"""
from types import SimpleNamespace

from django.test import SimpleTestCase

from utils.customer_defaults import (
    apply_customer_defaults_to_order,
    get_place_order_default_note,
    resolve_special_requests,
)


class CustomerDefaultsTest(SimpleTestCase):
    def _profile(self, **kwargs):
        defaults = {
            'default_special_requests': '????????',
            'default_ship_deadline': 'before_9',
            'customer_category': 'printing',
            'last_order_note': '????',
        }
        defaults.update(kwargs)
        return SimpleNamespace(**defaults)

    def test_resolve_prefers_posted_over_profile(self):
        profile = self._profile()
        self.assertEqual(
            resolve_special_requests(profile, '  ??????  '),
            '??????',
        )

    def test_resolve_falls_back_to_profile_default(self):
        profile = self._profile()
        self.assertEqual(resolve_special_requests(profile, ''), '????????')

    def test_apply_customer_defaults_to_order(self):
        profile = self._profile()
        order = SimpleNamespace(special_requests='', ship_deadline='', customer_category='')
        apply_customer_defaults_to_order(order, profile)
        self.assertEqual(order.special_requests, '????????')
        self.assertEqual(order.ship_deadline, 'before_9')
        self.assertEqual(order.customer_category, 'printing')

    def test_apply_allows_order_level_override(self):
        profile = self._profile()
        order = SimpleNamespace(special_requests='', ship_deadline='', customer_category='')
        apply_customer_defaults_to_order(
            order, profile, posted_special_requests='????',
        )
        self.assertEqual(order.special_requests, '????')
        self.assertEqual(order.ship_deadline, 'before_9')

    def test_place_order_note_prefers_profile_default(self):
        profile = self._profile(default_special_requests='????', last_order_note='??')
        self.assertEqual(get_place_order_default_note(profile), '????')

    def test_place_order_note_falls_back_to_last_order(self):
        profile = self._profile(default_special_requests='', last_order_note='??')
        self.assertEqual(get_place_order_default_note(profile), '??')
