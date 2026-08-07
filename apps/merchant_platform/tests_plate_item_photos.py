"""制版文件页统计卡片 + 按行成品照片上传/删除 的回归测试（2026-08-07）"""
import io
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import CustomerProfile, Merchant, StaffProfile
from apps.orders.models import Order, OrderItem, ProductionPhoto

User = get_user_model()


def _png_bytes(size=(32, 32), color=(200, 30, 30)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', size, color).save(buf, format='PNG')
    return buf.getvalue()


class PlateItemPhotoBase(TestCase):
    def setUp(self):
        self.client = Client()
        self.admin = User.objects.create_user(
            phone='13800000021', username='fp_admin',
            password='testpass123', user_type='merchant_admin', is_approved=True,
        )
        self.merchant = Merchant.objects.create(
            name='FP Merchant', admin_user=self.admin,
            status='approved', invite_code='FPTST1',
        )
        self.staff = User.objects.create_user(
            phone='13800000022', username='fp_staff',
            password='testpass123', user_type='merchant_staff', is_approved=True,
        )
        StaffProfile.objects.create(user=self.staff, merchant=self.merchant)
        self.customer = User.objects.create_user(
            phone='13900000021', username='fp_customer',
            password='testpass123', user_type='customer', is_approved=True,
        )
        CustomerProfile.objects.create(
            user=self.customer, merchant=self.merchant, registration_status='approved',
        )
        self.order = Order.objects.create(
            customer=self.customer, merchant=self.merchant,
            status='paid', total_amount=100, is_submitted=True,
        )
        self.item = OrderItem.objects.create(
            order=self.order, product_name='etching_convex', material='magnesium',
            thickness='2.0', length_mm=Decimal('100'), width_mm=Decimal('80'),
            quantity=1, area=Decimal('81.0'),
            file=SimpleUploadedFile('client.pdf', b'%PDF-1.4 client', content_type='application/pdf'),
            plate_file=SimpleUploadedFile('plate.pdf', b'%PDF-1.4 plate', content_type='application/pdf'),
        )

    def _login_admin(self):
        self.client.login(phone=self.admin.phone, password='testpass123')

    def _upload_photo(self, item_id, name='p.png'):
        return self.client.post(reverse('upload_plate_item_photo'), {
            'item_id': str(item_id),
            'photo': SimpleUploadedFile(name, _png_bytes(), content_type='image/png'),
        })


class PlateItemPhotoUploadTest(PlateItemPhotoBase):
    def test_upload_success_creates_finished_photo_and_compresses(self):
        self._login_admin()
        resp = self._upload_photo(self.item.id)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data['success'], data)
        self.assertEqual(data['count'], 1)
        self.assertTrue(data['completed'])
        photo = ProductionPhoto.objects.get(order_item=self.item)
        self.assertEqual(photo.photo_type, 'finished')
        self.assertEqual(photo.order, self.order)
        self.assertTrue(photo.image.name.endswith('.jpg'))  # 服务端压缩后统一 JPEG

    def test_upload_rejects_non_image(self):
        self._login_admin()
        resp = self.client.post(reverse('upload_plate_item_photo'), {
            'item_id': str(self.item.id),
            'photo': SimpleUploadedFile('evil.pdf', b'%PDF-1.4 not-image', content_type='application/pdf'),
        })
        self.assertFalse(resp.json()['success'])
        self.assertEqual(ProductionPhoto.objects.filter(order_item=self.item).count(), 0)

    def test_upload_rejects_beyond_max_3(self):
        self._login_admin()
        for i in range(3):
            resp = self._upload_photo(self.item.id, name=f'p{i}.png')
            self.assertTrue(resp.json()['success'])
        resp = self._upload_photo(self.item.id, name='p4.png')
        data = resp.json()
        self.assertFalse(data['success'])
        self.assertIn('最多', data['error'])
        self.assertEqual(ProductionPhoto.objects.filter(order_item=self.item).count(), 3)

    def test_upload_other_merchants_item_returns_404(self):
        other_admin = User.objects.create_user(
            phone='13800000023', username='fp_admin2',
            password='testpass123', user_type='merchant_admin', is_approved=True,
        )
        other_merchant = Merchant.objects.create(
            name='Other', admin_user=other_admin, status='approved', invite_code='OTHER1',
        )
        other_customer = User.objects.create_user(
            phone='13900000022', username='fp_customer2',
            password='testpass123', user_type='customer', is_approved=True,
        )
        CustomerProfile.objects.create(
            user=other_customer, merchant=other_merchant, registration_status='approved',
        )
        other_order = Order.objects.create(
            customer=other_customer, merchant=other_merchant,
            status='paid', total_amount=1, is_submitted=True,
        )
        other_item = OrderItem.objects.create(
            order=other_order, product_name='etching_convex', material='magnesium',
            thickness='2.0', length_mm=Decimal('50'), width_mm=Decimal('50'),
            quantity=1, area=Decimal('26.0'),
        )
        self._login_admin()
        resp = self._upload_photo(other_item.id)
        self.assertEqual(resp.status_code, 404)


class PlateItemPhotoDeleteTest(PlateItemPhotoBase):
    def setUp(self):
        super().setUp()
        self._login_admin()
        self._upload_photo(self.item.id)
        self.photo = ProductionPhoto.objects.get(order_item=self.item)
        self.client.logout()

    def test_uploader_can_delete(self):
        self._login_admin()
        resp = self.client.post(reverse('delete_plate_item_photo', args=[self.photo.id]))
        self.assertTrue(resp.json()['success'])
        self.assertEqual(resp.json()['count'], 0)
        self.assertEqual(ProductionPhoto.objects.filter(order_item=self.item).count(), 0)

    def test_non_uploader_staff_cannot_delete(self):
        self.client.login(phone=self.staff.phone, password='testpass123')
        resp = self.client.post(reverse('delete_plate_item_photo', args=[self.photo.id]))
        self.assertFalse(resp.json()['success'])
        self.assertEqual(ProductionPhoto.objects.filter(order_item=self.item).count(), 1)


class PlatePageStatsTest(PlateItemPhotoBase):
    def _get(self, query=''):
        self._login_admin()
        return self.client.get(reverse('pending_plate_orders') + query)

    def test_stats_counts_and_context(self):
        # 上传 1 张照片 -> 累计完成 1 块版 / 1 单
        self._login_admin()
        self._upload_photo(self.item.id)
        self.client.logout()

        resp = self._get()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['today_order_count'], 1)
        self.assertEqual(resp.context['finished_item_count'], 1)
        self.assertEqual(resp.context['finished_order_count'], 1)
        # 默认本月范围；OrderItem.save() 会按 (长+5mm版边)×(宽+5mm版边) 重算面积：
        # (105×85)/100 = 89.3 cm²
        self.assertEqual(resp.context['area_range'], 'month')
        self.assertEqual(resp.context['total_area_cm2'], Decimal('89.3'))
        # 行数据带照片
        row = resp.context['order_items_data'][0]
        self.assertTrue(row['completed'])
        self.assertEqual(row['photo_count'], 1)

    def test_area_range_filters(self):
        # 老订单：去年创建
        old_order = Order.objects.create(
            customer=self.customer, merchant=self.merchant,
            status='paid', total_amount=1, is_submitted=True,
        )
        OrderItem.objects.create(
            order=old_order, product_name='etching_convex', material='magnesium',
            thickness='2.0', length_mm=Decimal('200'), width_mm=Decimal('100'),
            quantity=1, area=Decimal('202.0'),
        )
        old_order.created_at = timezone.now() - timedelta(days=400)
        old_order.save(update_fields=['created_at'])

        resp = self._get('?area_range=month')
        # (105×85)/100 = 89.3（本月单；老单 200×100 -> (205×105)/100 = 215.3 不计入）
        self.assertEqual(resp.context['total_area_cm2'], Decimal('89.3'))
        resp = self._get('?area_range=all')
        self.assertEqual(resp.context['total_area_cm2'], Decimal('304.6'))

    def test_most_urgent_picks_earliest_incomplete_urgent_order(self):
        # 加急单A（更早）与加急单B（更晚），普通单不参选
        urgent_a = Order.objects.create(
            customer=self.customer, merchant=self.merchant,
            status='paid', total_amount=1, is_submitted=True, urgent=True,
        )
        OrderItem.objects.create(
            order=urgent_a, product_name='etching_convex', material='magnesium',
            thickness='2.0', length_mm=Decimal('10'), width_mm=Decimal('10'),
            quantity=1, area=Decimal('1.0'),
            plate_file=SimpleUploadedFile('pa.pdf', b'%PDF-1.4 a', content_type='application/pdf'),
        )
        urgent_b = Order.objects.create(
            customer=self.customer, merchant=self.merchant,
            status='paid', total_amount=1, is_submitted=True, urgent=True,
        )
        OrderItem.objects.create(
            order=urgent_b, product_name='etching_convex', material='magnesium',
            thickness='2.0', length_mm=Decimal('10'), width_mm=Decimal('10'),
            quantity=1, area=Decimal('1.0'),
            plate_file=SimpleUploadedFile('pb.pdf', b'%PDF-1.4 b', content_type='application/pdf'),
        )
        urgent_a.created_at = timezone.now() - timedelta(days=5)
        urgent_a.save(update_fields=['created_at'])
        urgent_b.created_at = timezone.now() - timedelta(days=1)
        urgent_b.save(update_fields=['created_at'])

        resp = self._get()
        self.assertEqual(resp.context['most_urgent_order'].id, urgent_a.id)
        self.assertEqual(resp.context['urgent_open_count'], 2)

        # A 的版传了成品照片 -> 最紧急变为 B
        ProductionPhoto.objects.create(
            order=urgent_a, order_item=urgent_a.items.first(),
            photo_type='finished', uploaded_by=self.admin,
            image=SimpleUploadedFile('done.jpg', _png_bytes(), content_type='image/jpeg'),
        )
        resp = self._get()
        self.assertEqual(resp.context['most_urgent_order'].id, urgent_b.id)
        self.assertEqual(resp.context['urgent_open_count'], 1)

    def test_no_urgent_orders_shows_none(self):
        resp = self._get()
        self.assertIsNone(resp.context['most_urgent_order'])
        self.assertEqual(resp.context['urgent_open_count'], 0)
