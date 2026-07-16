"""
Delivery fee module tests: province normalization, factory selection, fee calculation.
"""
from django.test import TestCase
from decimal import Decimal
from utils.delivery_fee import (
    _normalize_province, select_factory, select_factory_for_order,
    calculate_delivery_fee, estimate_weight_kg_from_spec_groups,
    FACTORIES, SF_EXPRESS_RATE, GUANGZHOU_DEST_MAP, NANTONG_DEST_MAP
)

_CAT_CARVING = '\u96d5\u523b\u7248'
_CAT_ETCHING = '\u8150\u8680\u7248'


class NormalizeProvinceTest(TestCase):
    """Province name normalization tests."""

    def test_remove_shi_suffix(self):
        self.assertEqual(_normalize_province('\u4e0a\u6d77\u5e02'), '\u4e0a\u6d77')
        self.assertEqual(_normalize_province('\u5317\u4eac\u5e02'), '\u5317\u4eac')
        self.assertEqual(_normalize_province('\u5e7f\u5dde\u5e02'), '\u5e7f\u5dde')

    def test_remove_sheng_suffix(self):
        self.assertEqual(_normalize_province('\u5e7f\u4e1c\u7701'), '\u5e7f\u4e1c')
        self.assertEqual(_normalize_province('\u6c5f\u82cf\u7701'), '\u6c5f\u82cf')

    def test_autonomous_region(self):
        self.assertEqual(_normalize_province('\u5185\u8499\u53e4\u81ea\u6cbb\u533a'), '\u5185\u8499\u53e4')
        self.assertEqual(_normalize_province('\u5e7f\u897f\u58ee\u65cf\u81ea\u6cbb\u533a'), '\u5e7f\u897f')
        self.assertEqual(_normalize_province('\u897f\u85cf\u81ea\u6cbb\u533a'), '\u897f\u85cf')
        self.assertEqual(_normalize_province('\u5b81\u590f\u56de\u65cf\u81ea\u6cbb\u533a'), '\u5b81\u590f')
        self.assertEqual(_normalize_province('\u65b0\u7586\u7ef4\u543e\u5c14\u81ea\u6cbb\u533a'), '\u65b0\u7586')

    def test_special_administrative(self):
        self.assertEqual(_normalize_province('\u9999\u6e2f\u7279\u522b\u884c\u653f\u533a'), '\u9999\u6e2f')
        self.assertEqual(_normalize_province('\u6fb3\u95e8\u7279\u522b\u884c\u653f\u533a'), '\u6fb3\u95e8')

    def test_already_clean(self):
        self.assertEqual(_normalize_province('\u5e7f\u4e1c'), '\u5e7f\u4e1c')
        self.assertEqual(_normalize_province('\u6c5f\u82cf'), '\u6c5f\u82cf')
        self.assertEqual(_normalize_province('\u4e0a\u6d77'), '\u4e0a\u6d77')

    def test_empty_and_none(self):
        self.assertEqual(_normalize_province(''), '')
        self.assertEqual(_normalize_province(None), '')

    def test_whitespace(self):
        self.assertEqual(_normalize_province(' \u4e0a\u6d77\u5e02 '), '\u4e0a\u6d77')

    def test_mixed_with_english(self):
        self.assertEqual(_normalize_province('\u4e0a\u6d77\u5e02 \u2014 Shanghai Shi'), '\u4e0a\u6d77')
        self.assertEqual(_normalize_province('\u4e0a\u6d77\u5e02-Shanghai Shi'), '\u4e0a\u6d77')
        self.assertEqual(_normalize_province('Shanghai \u4e0a\u6d77'), '\u4e0a\u6d77')
        self.assertEqual(_normalize_province('Guangdong \u5e7f\u4e1c\u7701'), '\u5e7f\u4e1c')
        self.assertEqual(_normalize_province('Beijing \u5317\u4eac\u5e02'), '\u5317\u4eac')

    def test_resolve_from_city_when_province_empty(self):
        from utils.delivery_fee import _resolve_customer_province
        self.assertEqual(_resolve_customer_province('', '\u4e0a\u6d77\u5e02\u95f5\u884c\u533a'), '\u4e0a\u6d77')
        self.assertEqual(_resolve_customer_province('', '\u4e0a\u6d77'), '\u4e0a\u6d77')


class SelectFactoryTest(TestCase):
    """Factory selection tests."""

    def test_guangzhou_coverage(self):
        for province in ['\u5e7f\u4e1c', '\u5e7f\u897f', '\u798f\u5efa', '\u6c5f\u897f', '\u6e56\u5357', '\u6d77\u5357']:
            self.assertEqual(select_factory(province), 'guangzhou', f'{province} -> guangzhou')

    def test_nantong_coverage(self):
        for province in ['\u6c5f\u82cf', '\u6d59\u6c5f', '\u4e0a\u6d77', '\u5b89\u5fbd', '\u5c71\u4e1c']:
            self.assertEqual(select_factory(province), 'nantong', f'{province} -> nantong')

    def test_guangdong_jiangsu_direct(self):
        self.assertEqual(select_factory('\u5e7f\u4e1c'), 'guangzhou')
        self.assertEqual(select_factory('\u6c5f\u82cf'), 'nantong')

    def test_cost_comparison(self):
        self.assertEqual(select_factory('\u4e91\u5357'), 'guangzhou')
        self.assertEqual(select_factory('\u9ed1\u9f99\u6c5f'), 'guangzhou')

    def test_with_shi_suffix(self):
        self.assertEqual(select_factory('\u4e0a\u6d77\u5e02'), 'nantong')
        self.assertEqual(select_factory('\u5e7f\u5dde\u5e02'), 'guangzhou')

    def test_empty_province_infer_from_city(self):
        self.assertEqual(select_factory('', '\u4e0a\u6d77\u5e02\u95f5\u884c\u533a'), 'nantong')

    def test_minhang_district_only(self):
        from utils.delivery_fee import resolve_address_province, calculate_delivery_fee
        prov = resolve_address_province(province='', city='', district='\u95f5\u884c\u533a')
        self.assertEqual(prov, '\u4e0a\u6d77')
        fee = calculate_delivery_fee('', '', product_categories=['\u8150\u8680\u7248'], customer_district='\u95f5\u884c\u533a')
        self.assertEqual(fee['factory'], 'nantong')

    def test_unknown_province(self):
        result = select_factory('\u672a\u77e5\u7701\u4efd')
        self.assertIn(result, ['guangzhou', 'nantong'])


class SelectFactoryForOrderTest(TestCase):
    """Factory selection by product category."""

    def test_carving_uses_shanghai(self):
        self.assertEqual(
            select_factory_for_order('\u4e0a\u6d77', '\u95f5\u884c\u533a', [_CAT_CARVING]),
            'shanghai',
        )

    def test_carving_product_name_prefix(self):
        self.assertEqual(
            select_factory_for_order(
                '\u4e0a\u6d77', '\u95f5\u884c\u533a', [],
                spec_groups=[{'product_name': 'carving_flat_gold'}],
            ),
            'shanghai',
        )

    def test_etching_uses_region_factory(self):
        self.assertEqual(
            select_factory_for_order('\u5e7f\u4e1c', '\u5e7f\u5dde', [_CAT_ETCHING]),
            'guangzhou',
        )
        self.assertEqual(
            select_factory_for_order('\u6c5f\u82cf', '\u5357\u901a', [_CAT_ETCHING]),
            'nantong',
        )

    def test_mixed_order_prefers_shanghai(self):
        self.assertEqual(
            select_factory_for_order('\u5e7f\u4e1c', '\u5e7f\u5dde', [_CAT_ETCHING, _CAT_CARVING]),
            'shanghai',
        )


class EstimateWeightTest(TestCase):
    """Weight estimation tests."""

    def test_weight_from_boxes(self):
        groups = [{
            'thickness': '2.0',
            'files': [{
                'boxes': [
                    {'length_mm': 100, 'width_mm': 100, 'quantity': 4},
                    {'length_mm': 50, 'width_mm': 50, 'quantity': 2},
                ],
            }],
        }]
        w = estimate_weight_kg_from_spec_groups(groups)
        self.assertGreaterEqual(w, 1.0)


class CalculateDeliveryFeeTest(TestCase):
    """Delivery fee calculation tests."""

    def test_shanghai_factory_carving(self):
        fee = calculate_delivery_fee(
            '\u4e0a\u6d77', '\u4e0a\u6d77\u5e02', weight_kg=1.2,
            factory='shanghai', product_categories=[_CAT_CARVING],
        )
        self.assertEqual(fee['factory'], 'shanghai')
        self.assertEqual(fee['factory_name'], '\u4e0a\u6d77\u5de5\u5382')
        self.assertEqual(fee['chargeable_weight_kg'], 2.0)
        self.assertGreater(fee['estimated_fee'], fee['first_kg_fee'])

    def test_guangzhou_to_guangdong(self):
        fee = calculate_delivery_fee('\u5e7f\u4e1c', 'guangzhou')
        self.assertEqual(fee['first_kg'], 13)
        self.assertEqual(fee['extra_kg'], 2)

    def test_nantong_to_jiangsu(self):
        fee = calculate_delivery_fee('\u6c5f\u82cf', 'nantong')
        self.assertEqual(fee['first_kg'], 13)
        self.assertEqual(fee['extra_kg'], 2)

    def test_guangzhou_to_shanghai(self):
        fee = calculate_delivery_fee('\u4e0a\u6d77', 'guangzhou')
        self.assertEqual(fee['first_kg'], 14)
        self.assertEqual(fee['extra_kg'], 2)

    def test_nantong_to_beijing(self):
        fee = calculate_delivery_fee('\u5317\u4eac', factory='nantong')
        self.assertEqual(fee['first_kg'], 20)
        self.assertEqual(fee['extra_kg'], 8)

    def test_guangzhou_to_xinjiang(self):
        fee = calculate_delivery_fee('\u65b0\u7586', factory='guangzhou')
        self.assertEqual(fee['first_kg'], 26)
        self.assertEqual(fee['extra_kg'], 18)

    def test_invalid_factory(self):
        fee = calculate_delivery_fee('\u5e7f\u4e1c', 'invalid_factory')
        self.assertIn('first_kg', fee)
        self.assertIn('extra_kg', fee)

    def test_fee_structure(self):
        fee = calculate_delivery_fee('\u5e7f\u4e1c', factory='guangzhou')
        self.assertIn('first_kg', fee)
        self.assertIn('extra_kg', fee)
        self.assertIn('estimated_fee', fee)
        self.assertIn('first_kg_fee', fee)
        self.assertIn('extra_kg_fee', fee)
        self.assertIsInstance(fee['first_kg'], Decimal)
        self.assertIsInstance(fee['extra_kg'], Decimal)
        self.assertGreater(fee['first_kg'], 0)
        self.assertGreaterEqual(fee['extra_kg'], 0)
