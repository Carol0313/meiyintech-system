"""?????? create_plate_batch ?????"""
import json
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import CustomerProfile, Merchant
from apps.orders.models import Order, OrderItem
from utils.plate_batch import (
    build_rects_from_items,
    item_has_layout_source,
    item_has_plate_file,
    parse_layout_rect_id,
    select_best_plate_layout,
)

User = get_user_model()


class PlateLayoutEligibilityTest(TestCase):
    def setUp(self):
        self.client = Client()
        self.admin = User.objects.create_user(
            phone='13800000011',
            username='plate_admin',
            password='testpass123',
            user_type='merchant_admin',
            is_approved=True,
        )
        self.merchant = Merchant.objects.create(
            name='Plate Merchant',
            admin_user=self.admin,
            status='approved',
            invite_code='PLATE01',
        )
        self.customer = User.objects.create_user(
            phone='13900000011',
            username='plate_customer',
            password='testpass123',
            user_type='customer',
            is_approved=True,
        )
        CustomerProfile.objects.create(
            user=self.customer,
            merchant=self.merchant,
            registration_status='approved',
        )
        self.order = Order.objects.create(
            customer=self.customer,
            merchant=self.merchant,
            status='paid',
            total_amount=100,
            is_submitted=True,
        )
        self.client_file = SimpleUploadedFile('client.pdf', b'%PDF-1.4 client', content_type='application/pdf')
        self.plate_file = SimpleUploadedFile('plate.pdf', b'%PDF-1.4 plate', content_type='application/pdf')

    def test_item_without_plate_file_not_listed_on_pending_layout(self):
        item = OrderItem.objects.create(
            order=self.order,
            product_name='etching_concave',
            material='magnesium',
            thickness='2.0',
            length_mm=Decimal('100'),
            width_mm=Decimal('80'),
            quantity=1,
            file=self.client_file,
        )
        self.assertTrue(item_has_layout_source(item))
        self.assertFalse(item_has_plate_file(item))

        self.client.login(phone=self.admin.phone, password='testpass123')
        response = self.client.get(reverse('pending_layout_orders'))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, str(item.id))

    def test_create_manual_plate_batch_redirects_to_upload(self):
        item = OrderItem.objects.create(
            order=self.order,
            product_name='etching_concave',
            material='magnesium',
            thickness='2.0',
            length_mm=Decimal('100'),
            width_mm=Decimal('80'),
            quantity=1,
            plate_file=self.plate_file,
        )
        self.client.login(phone=self.admin.phone, password='testpass123')
        response = self.client.post(
            reverse('create_plate_batch'),
            {'item_ids': [str(item.id)], 'layout_mode': 'manual'},
        )
        self.assertEqual(response.status_code, 302)
        from apps.orders.models import PlateBatch
        batch = PlateBatch.objects.get(items__order_item=item)
        self.assertTrue(batch.layout_data.find('"source": "manual"') >= 0)
        self.assertEqual(response.url, reverse('plate_batch_detail', args=[batch.id]))

    def test_manual_upload_confirms_batch(self):
        from utils.plate_batch import create_manual_plate_batch_shell
        item = OrderItem.objects.create(
            order=self.order,
            product_name='etching_concave',
            material='magnesium',
            thickness='2.0',
            length_mm=Decimal('100'),
            width_mm=Decimal('80'),
            quantity=1,
            plate_file=self.plate_file,
        )
        batch = create_manual_plate_batch_shell(self.merchant, [item], designer=self.admin)
        pdf = SimpleUploadedFile('layout.pdf', b'%PDF-1.4 layout', content_type='application/pdf')
        self.client.login(phone=self.admin.phone, password='testpass123')
        response = self.client.post(
            reverse('plate_batch_detail', args=[batch.id]),
            {'action': 'upload_manual', 'manual_plate_file': pdf},
        )
        batch.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(batch.status, 'confirmed')
        self.assertTrue(batch.production_pdf)
        self.assertEqual(self.order.plate_status, 'confirmed')

    def test_confirm_and_dispatch_to_factory(self):
        from utils.plate_batch import create_manual_plate_batch_shell
        from apps.merchant_platform.models import Factory

        factory = Factory.objects.create(
            merchant=self.merchant,
            name='????',
            code='shanghai',
            is_active=True,
        )
        item = OrderItem.objects.create(
            order=self.order,
            product_name='etching_concave',
            material='magnesium',
            thickness='2.0',
            length_mm=Decimal('100'),
            width_mm=Decimal('80'),
            quantity=1,
            plate_file=self.plate_file,
        )
        batch = create_manual_plate_batch_shell(self.merchant, [item], designer=self.admin)
        pdf = SimpleUploadedFile('layout.pdf', b'%PDF-1.4 layout', content_type='application/pdf')
        self.client.login(phone=self.admin.phone, password='testpass123')
        response = self.client.post(
            reverse('plate_batch_detail', args=[batch.id]),
            {
                'action': 'upload_manual',
                'manual_plate_file': pdf,
                'factory_id': str(factory.id),
                'production_cycle': '24',
            },
        )
        batch.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(batch.status, 'in_production')
        self.assertEqual(batch.factory_id, factory.id)
        self.assertEqual(self.order.status, 'in_production')
        self.assertEqual(self.order.factory_id, factory.id)
        self.assertRedirects(response, reverse('factory_production_board'))

    def test_plate_batch_detail_get_auto_batch(self):
        """????????? GET ?? 500??????????????"""
        import json
        from unittest.mock import patch
        from apps.orders.models import PlateBatch, PlateBatchItem

        item = OrderItem.objects.create(
            order=self.order,
            product_name='etching_concave',
            material='magnesium',
            thickness='2.0',
            length_mm=Decimal('100'),
            width_mm=Decimal('80'),
            quantity=1,
            plate_file=self.plate_file,
        )
        layout = {
            'plate_width': 610,
            'plate_height': 914,
            'rectangles': [{
                'id': f'{item.id}_0',
                'x': 10, 'y': 10, 'width': 100, 'height': 80,
                'order_sn': self.order.sn,
            }],
        }
        batch = PlateBatch.objects.create(
            merchant=self.merchant,
            product_name='etching_concave',
            material='magnesium',
            thickness='2.0',
            plate_spec_name='610x914mm',
            plate_width=610,
            plate_height=914,
            layout_data=json.dumps(layout),
            usage_rate=0.9,
            status='auto_generated',
        )
        PlateBatchItem.objects.create(
            plate_batch=batch,
            order=self.order,
            order_item=item,
            x=10, y=10, width=100, height=80,
        )
        self.client.login(phone=self.admin.phone, password='testpass123')
        with patch('utils.plate_preview_effects.generate_effect_preview', side_effect=OSError('pdf missing')):
            response = self.client.get(reverse('plate_batch_detail', args=[batch.id]))
        self.assertEqual(response.status_code, 200)

    def test_create_plate_batch_rejects_missing_plate_file(self):
        item = OrderItem.objects.create(
            order=self.order,
            product_name='etching_concave',
            material='magnesium',
            thickness='2.0',
            length_mm=Decimal('100'),
            width_mm=Decimal('80'),
            quantity=1,
            file=self.client_file,
        )
        self.client.login(phone=self.admin.phone, password='testpass123')
        response = self.client.post(
            reverse('create_plate_batch'),
            {'item_ids': [str(item.id)]},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '\u5f85\u4e0a\u4f20\u5236\u7248')

    def test_build_rects_expands_each_red_box_with_quantity(self):
        boxes = [
            {'length_mm': 111.1, 'width_mm': 143.5, 'quantity': 1, 'pt_x': 10, 'pt_y': 20},
            {'length_mm': 392.4, 'width_mm': 264.6, 'quantity': 1, 'pt_x': 30, 'pt_y': 40},
            {'length_mm': 50.0, 'width_mm': 30.0, 'quantity': 2, 'pt_x': 50, 'pt_y': 60},
        ]
        item = OrderItem.objects.create(
            order=self.order,
            product_name='etching_concave',
            material='magnesium',
            thickness='2.0',
            length_mm=Decimal('392.4'),
            width_mm=Decimal('264.6'),
            quantity=1,
            plate_file=self.plate_file,
            red_box_data=json.dumps(boxes),
        )

        rects = build_rects_from_items([item], spacing_mm=0)

        self.assertEqual(len(rects), 4)
        self.assertEqual([r['box_index'] for r in rects], [0, 1, 2, 2])
        self.assertEqual([r['copy_index'] for r in rects], [0, 0, 0, 1])
        self.assertEqual([r['orig_width'] for r in rects], [111.1, 392.4, 50.0, 50.0])
        self.assertEqual(parse_layout_rect_id(rects[1]['id'])[1], 1)

    def test_auto_layout_selects_best_algorithm(self):
        def fake_pack(_rects, plate_specs=None, algorithm='maxrects'):
            if algorithm == 'maxrects':
                return [
                    {'placed': [{'id': 'a'}], 'unplaced': [], 'usage_rate': 70, 'spec': {'width': 1, 'height': 1}},
                    {'placed': [{'id': 'b'}], 'unplaced': [], 'usage_rate': 70, 'spec': {'width': 1, 'height': 1}},
                ]
            if algorithm == 'guillotine':
                return [{'placed': [{'id': 'a'}, {'id': 'b'}], 'unplaced': [], 'usage_rate': 65, 'spec': {'width': 1, 'height': 1}}]
            return [{'placed': [{'id': 'a'}, {'id': 'b'}], 'unplaced': [], 'usage_rate': 40, 'spec': {'width': 1, 'height': 1}}]

        with patch('utils.plate_batch.pack_rects_into_plates', side_effect=fake_pack):
            plates, algorithm = select_best_plate_layout([{'id': 'a'}, {'id': 'b'}])

        self.assertEqual(algorithm, 'guillotine')
        self.assertEqual(plates[0]['algorithm'], 'guillotine')
