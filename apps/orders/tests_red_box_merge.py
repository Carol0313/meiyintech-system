"""Tests for red box quantity merge and preservation."""
import json
from decimal import Decimal
from unittest.mock import patch, MagicMock

from django.test import TestCase
from django.contrib.auth import get_user_model

from apps.accounts.models import Merchant, CustomerProfile
from apps.orders.models import Order, OrderItem
from utils.red_box_merge import merge_red_box_quantities, boxes_dimension_match

User = get_user_model()


class RedBoxMergeTest(TestCase):
    def test_merge_keeps_customer_quantity_when_pdf_returns_one(self):
        existing = [
            {'length_mm': 53.32, 'width_mm': 78.32, 'quantity': 4},
            {'length_mm': 68.09, 'width_mm': 60.48, 'quantity': 1},
            {'length_mm': 59.99, 'width_mm': 48.26, 'quantity': 3},
        ]
        detected = [
            {'length_mm': 53.3, 'width_mm': 78.3, 'quantity': 1},
            {'length_mm': 68.1, 'width_mm': 60.5, 'quantity': 1},
            {'length_mm': 60.0, 'width_mm': 48.3, 'quantity': 1},
        ]
        merged = merge_red_box_quantities(existing, detected)
        self.assertEqual([b['quantity'] for b in merged], [4, 1, 3])

    def test_merge_upgrades_quantity_from_pdf_when_existing_is_one(self):
        existing = [
            {'length_mm': 53.32, 'width_mm': 78.32, 'quantity': 1},
        ]
        detected = [
            {'length_mm': 53.3, 'width_mm': 78.3, 'quantity': 4},
        ]
        merged = merge_red_box_quantities(existing, detected)
        self.assertEqual(merged[0]['quantity'], 4)

    def test_serialize_red_boxes_handles_decimal(self):
        from decimal import Decimal
        from utils.red_box_merge import serialize_red_boxes
        import json
        rows = serialize_red_boxes([
            {'length_mm': Decimal('53.32'), 'width_mm': Decimal('78.32'), 'quantity': 4},
        ])
        json.dumps(rows)  # must not raise
        self.assertEqual(rows[0]['quantity'], 4)

    def test_dimension_match_allows_swap(self):
        self.assertTrue(boxes_dimension_match(
            {'length_mm': 53.32, 'width_mm': 78.32},
            {'length_mm': 78.3, 'width_mm': 53.3},
        ))


class PlateLayoutPreserveRedBoxTest(TestCase):
    def setUp(self):
        self.merchant_user = User.objects.create_user(
            phone='13800138002', username='ma2', user_type='merchant_admin', password='x',
        )
        self.merchant = Merchant.objects.create(
            name='M2', admin_user=self.merchant_user, status='approved',
        )
        self.customer = User.objects.create_user(
            phone='13900139002', username='cu2', user_type='customer', password='x',
        )
        CustomerProfile.objects.create(user=self.customer, merchant=self.merchant)
        self.order = Order.objects.create(customer=self.customer, merchant=self.merchant)

    @patch('utils.plate_layout.auto_select_plate_spec_rectpack')
    def test_auto_layout_does_not_overwrite_existing_box_quantities(self, mock_layout):
        mock_layout.return_value = (None, None)
        boxes = [
            {'length_mm': 53.32, 'width_mm': 78.32, 'quantity': 4},
            {'length_mm': 68.09, 'width_mm': 60.48, 'quantity': 1},
            {'length_mm': 59.99, 'width_mm': 48.26, 'quantity': 3},
        ]
        item = OrderItem.objects.create(
            order=self.order,
            product_name='etching_convex',
            material='magnesium',
            thickness='2.0',
            length_mm=Decimal('53.32'),
            width_mm=Decimal('78.32'),
            quantity=1,
            unit_price=Decimal('5'),
            red_box_data=json.dumps(boxes),
        )
        with patch('utils.pdf_red_box.smart_extract_boxes_for_order') as mock_extract:
            mock_extract.return_value = {
                'boxes': [
                    {'length_mm': 53.3, 'width_mm': 78.3, 'quantity': 1},
                    {'length_mm': 68.1, 'width_mm': 60.5, 'quantity': 1},
                    {'length_mm': 60.0, 'width_mm': 48.3, 'quantity': 1},
                ],
            }
            from utils.plate_layout import auto_generate_plate_layout_for_order
            auto_generate_plate_layout_for_order(self.order)

        item.refresh_from_db()
        saved = json.loads(item.red_box_data)
        self.assertEqual([b['quantity'] for b in saved], [4, 1, 3])
