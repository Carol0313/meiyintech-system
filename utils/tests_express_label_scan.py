from django.test import SimpleTestCase

from utils.express_label_scan import normalize_sf_tracking


class ExpressLabelScanTest(SimpleTestCase):
    def test_sf_prefix(self):
        self.assertEqual(normalize_sf_tracking('SF1234567890123'), 'SF1234567890123')

    def test_sf_with_spaces(self):
        self.assertEqual(normalize_sf_tracking('SF 1234567890123'), 'SF1234567890123')

    def test_digits_only(self):
        self.assertEqual(normalize_sf_tracking('123456789012'), 'SF123456789012')

    def test_invalid(self):
        self.assertIsNone(normalize_sf_tracking('hello'))
