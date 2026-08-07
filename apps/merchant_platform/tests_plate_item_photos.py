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


# ============ 2026-08-07 第二批：未处理新口径 / 解除关联 / 手动分切截图 / 待上传行 ============

class UnprocessedRuleTest(PlateItemPhotoBase):
    """订单管理列表"未处理"徽章新口径：有源文件但未关联制版文件 = 未处理。"""

    def _item_without_plate(self):
        return OrderItem.objects.create(
            order=self.order, product_name='etching_convex', material='magnesium',
            thickness='2.0', length_mm=Decimal('60'), width_mm=Decimal('40'),
            quantity=1,
            file=SimpleUploadedFile('c2.pdf', b'%PDF-1.4 c2', content_type='application/pdf'),
        )

    def test_item_without_plate_marks_unprocessed(self):
        from apps.merchant_platform.views import _order_is_unprocessed, _unprocessed_order_ids
        # setUp 明细已有关联制版文件 -> 已处理
        order = Order.objects.get(pk=self.order.pk)
        self.assertFalse(_order_is_unprocessed(order))
        # 新增一条有源文件但没制版文件的明细 -> 未处理
        self._item_without_plate()
        order = Order.objects.get(pk=self.order.pk)
        self.assertTrue(_order_is_unprocessed(order))
        self.assertIn(self.order.id, list(_unprocessed_order_ids(self.merchant)))

    def test_all_items_linked_marks_processed(self):
        from apps.merchant_platform.views import _unprocessed_order_ids
        self.assertNotIn(self.order.id, list(_unprocessed_order_ids(self.merchant)))

    def test_status_out_of_cs_range_not_unprocessed(self):
        from apps.merchant_platform.views import _order_is_unprocessed, _unprocessed_order_ids
        self._item_without_plate()
        self.order.status = 'shipped'
        self.order.save(update_fields=['status'])
        order = Order.objects.get(pk=self.order.pk)
        self.assertFalse(_order_is_unprocessed(order))
        self.assertNotIn(self.order.id, list(_unprocessed_order_ids(self.merchant)))


class UnlinkPlateFileTest(PlateItemPhotoBase):
    """总管理员解除制版文件关联（需完整订单号二次确认）。"""

    def setUp(self):
        super().setUp()
        # 该行先传 1 张成品照片 + 1 张手动分切截图
        self._login_admin()
        self._upload_photo(self.item.id)
        self.item.cut_screenshot = SimpleUploadedFile(
            'shot.png', _png_bytes(), content_type='image/png',
        )
        self.item.save(update_fields=['cut_screenshot'])
        self.client.logout()

    def _url(self):
        return reverse('unlink_plate_file', args=[self.order.id, self.item.id])

    def test_admin_unlink_with_correct_sn(self):
        self._login_admin()
        resp = self.client.post(self._url(), {'confirm_sn': self.order.sn})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['success'], resp.json())
        self.item.refresh_from_db()
        self.assertFalse(bool(self.item.plate_file))
        self.assertIsNone(self.item.plate_file_uploaded_at)
        self.assertFalse(bool(self.item.cut_screenshot))
        self.assertEqual(ProductionPhoto.objects.filter(order_item=self.item).count(), 0)
        # 订单本身保留
        self.assertTrue(Order.objects.filter(pk=self.order.pk).exists())

    def test_wrong_sn_rejected(self):
        self._login_admin()
        resp = self.client.post(self._url(), {'confirm_sn': 'WRONG-SN'})
        self.assertFalse(resp.json()['success'])
        self.item.refresh_from_db()
        self.assertTrue(bool(self.item.plate_file))
        self.assertEqual(ProductionPhoto.objects.filter(order_item=self.item).count(), 1)

    def test_staff_forbidden(self):
        self.client.login(phone=self.staff.phone, password='testpass123')
        resp = self.client.post(self._url(), {'confirm_sn': self.order.sn})
        self.assertEqual(resp.status_code, 403)
        self.item.refresh_from_db()
        self.assertTrue(bool(self.item.plate_file))


class CutScreenshotUploadTest(PlateItemPhotoBase):
    """分切截图手动上传/替换。"""

    def _upload(self, name='s.png'):
        return self.client.post(reverse('upload_cut_screenshot'), {
            'item_id': str(self.item.id),
            'photo': SimpleUploadedFile(name, _png_bytes(), content_type='image/png'),
        })

    def test_upload_success(self):
        self._login_admin()
        resp = self._upload()
        data = resp.json()
        self.assertTrue(data['success'], data)
        self.assertIn('url', data)
        self.item.refresh_from_db()
        self.assertTrue(self.item.cut_screenshot.name.endswith('.jpg'))

    def test_upload_replaces_old(self):
        self._login_admin()
        self._upload('a.png')
        self.item.refresh_from_db()
        first_name = self.item.cut_screenshot.name
        self._upload('b.png')
        self.item.refresh_from_db()
        self.assertNotEqual(first_name, self.item.cut_screenshot.name)

    def test_non_image_rejected(self):
        self._login_admin()
        resp = self.client.post(reverse('upload_cut_screenshot'), {
            'item_id': str(self.item.id),
            'photo': SimpleUploadedFile('x.pdf', b'%PDF-1.4 x', content_type='application/pdf'),
        })
        self.assertFalse(resp.json()['success'])
        self.item.refresh_from_db()
        self.assertFalse(bool(self.item.cut_screenshot))


class PendingRowsTest(PlateItemPhotoBase):
    """制版文件页：待上传行排在前面，每行手动上传即关联。"""

    def test_pending_row_listed_and_manually_linked(self):
        # 新增一条有源文件、无制版文件的明细
        item2 = OrderItem.objects.create(
            order=self.order, product_name='etching_convex', material='magnesium',
            thickness='2.0', length_mm=Decimal('60'), width_mm=Decimal('40'),
            quantity=1,
            file=SimpleUploadedFile('c2.pdf', b'%PDF-1.4 c2', content_type='application/pdf'),
        )
        self._login_admin()
        resp = self.client.get(reverse('pending_plate_orders'))
        self.assertEqual(resp.status_code, 200)
        rows = resp.context['order_items_data']
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['state'], 'pending')          # 待上传排前
        self.assertEqual(rows[0]['item'].id, item2.id)
        self.assertEqual(rows[1]['state'], 'uploaded')
        self.assertEqual(resp.context['pending_count'], 1)

        # 通过每行上传接口手动关联
        resp = self.client.post(reverse('upload_plate_file'), {
            'item_id': str(item2.id),
            'plate_file': SimpleUploadedFile('plate2.pdf', b'%PDF-1.4 p2', content_type='application/pdf'),
        })
        self.assertTrue(resp.json()['success'], resp.json())
        item2.refresh_from_db()
        self.assertTrue(bool(item2.plate_file))


class DeletePlateOrderTest(PlateItemPhotoBase):
    """总管理员真删除订单（需完整订单号二次确认；已支付及以后状态禁删）。"""

    def _url(self):
        return reverse('delete_plate_order', args=[self.order.id])

    def _make_deletable(self):
        self.order.status = 'pending_confirm'
        self.order.save(update_fields=['status'])

    def test_admin_delete_with_correct_sn(self):
        self._login_admin()
        self._make_deletable()
        resp = self.client.post(self._url(), {'confirm_sn': self.order.sn})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['success'], resp.json())
        self.assertFalse(Order.objects.filter(pk=self.order.pk).exists())
        self.assertEqual(OrderItem.objects.filter(order_id=self.order.pk).count(), 0)

    def test_paid_order_blocked(self):
        self._login_admin()
        # setUp 订单状态为 paid -> 禁删
        resp = self.client.post(self._url(), {'confirm_sn': self.order.sn})
        self.assertFalse(resp.json()['success'])
        self.assertTrue(Order.objects.filter(pk=self.order.pk).exists())

    def test_wrong_sn_rejected(self):
        self._login_admin()
        self._make_deletable()
        resp = self.client.post(self._url(), {'confirm_sn': 'WRONG-SN'})
        self.assertFalse(resp.json()['success'])
        self.assertTrue(Order.objects.filter(pk=self.order.pk).exists())

    def test_staff_forbidden(self):
        self.client.login(phone=self.staff.phone, password='testpass123')
        self._make_deletable()
        resp = self.client.post(self._url(), {'confirm_sn': self.order.sn})
        self.assertEqual(resp.status_code, 403)
        self.assertTrue(Order.objects.filter(pk=self.order.pk).exists())


class PendingPlateOrdersPaginationTest(PlateItemPhotoBase):
    """制版文件页分页（每页 20 行）。"""

    def test_page_one_shows_at_most_20_rows(self):
        self._login_admin()
        for i in range(25):
            o = Order.objects.create(
                customer=self.customer, merchant=self.merchant,
                status='pending_confirm', total_amount=10, is_submitted=True,
            )
            OrderItem.objects.create(
                order=o, product_name='etching_convex', material='magnesium',
                thickness='2.0', length_mm=Decimal('50'), width_mm=Decimal('40'),
                quantity=1, area=Decimal('20.0'),
                file=SimpleUploadedFile(f'c{i}.pdf', b'%PDF-1.4 c', content_type='application/pdf'),
            )
        resp = self.client.get(reverse('pending_plate_orders'))
        self.assertEqual(resp.status_code, 200)
        page_obj = resp.context['page_obj']
        self.assertEqual(len(page_obj.object_list), 20)
        self.assertEqual(page_obj.paginator.num_pages, 2)
        resp2 = self.client.get(reverse('pending_plate_orders') + '?page=2')
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(len(resp2.context['page_obj'].object_list), 6)
