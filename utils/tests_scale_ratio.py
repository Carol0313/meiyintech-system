# -*- coding: utf-8 -*-
"""scale_ratio ??????????"""

from decimal import Decimal
from django.test import SimpleTestCase

from utils.scale_ratio import sanitize_scale_ratio, PRESET_SCALE_100, PRESET_SCALE_9975


class ScaleRatioSanitizeTest(SimpleTestCase):
    def test_presets_allowed(self):
        self.assertEqual(sanitize_scale_ratio(100), PRESET_SCALE_100)
        self.assertEqual(sanitize_scale_ratio('99.75'), PRESET_SCALE_9975)

    def test_custom_in_range(self):
        self.assertEqual(sanitize_scale_ratio('99.5'), Decimal('99.500'))

    def test_reject_undercharge_attempt(self):
        self.assertEqual(sanitize_scale_ratio(50), PRESET_SCALE_100)
        self.assertEqual(sanitize_scale_ratio(98.9), PRESET_SCALE_100)
        self.assertEqual(sanitize_scale_ratio(150), PRESET_SCALE_100)

    def test_invalid_value_defaults_to_100(self):
        self.assertEqual(sanitize_scale_ratio('bad'), PRESET_SCALE_100)
