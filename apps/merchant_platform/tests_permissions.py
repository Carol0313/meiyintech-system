"""Merchant RBAC permission tests for member/factory/download views."""
import io
import zipfile
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import CustomerProfile, Merchant, Role, StaffProfile
from apps.merchant_platform.models import Factory
from apps.orders.models import CommunicationLog, Order, OrderItem

User = get_user_model()


class MerchantPermissionTestBase(TestCase):
    def setUp(self):
        self.client = Client()
        self.admin = User.objects.create_user(
            phone='13800000001',
            username='merchant_admin',
            password='testpass123',
            user_type='merchant_admin',
            is_approved=True,
        )
        self.merchant = Merchant.objects.create(
            name='Test Merchant',
            admin_user=self.admin,
            status='approved',
            invite_code='MTEST01',
        )
        self.customer_user = User.objects.create_user(
            phone='13900000001',
            username='customer1',
            password='testpass123',
            user_type='customer',
            is_approved=True,
        )
        self.customer_profile = CustomerProfile.objects.create(
            user=self.customer_user,
            merchant=self.merchant,
            registration_status='approved',
        )
        self.factory_gz = Factory.objects.create(
            merchant=self.merchant,
            name='GZ Factory',
            code='guangzhou',
            is_active=True,
        )
        self.factory_nt = Factory.objects.create(
            merchant=self.merchant,
            name='NT Factory',
            code='nantong',
            is_active=True,
        )
        self.order = Order.objects.create(
            customer=self.customer_user,
            merchant=self.merchant,
            status='in_production',
            total_amount=100,
            factory=self.factory_gz,
            is_submitted=True,
        )
        self.order_item = OrderItem.objects.create(
            order=self.order,
            product_name='etching_concave',
            material='magnesium',
            thickness='1.5',
            length_mm=Decimal('100'),
            width_mm=Decimal('80'),
            quantity=1,
            unit_price=100,
            subtotal=100,
            file=SimpleUploadedFile('test.pdf', b'%PDF-1.4 test', content_type='application/pdf'),
        )

    _staff_phone_seq = 8800000000

    def _create_staff(self, role_name, permissions=None, allowed_factories=None):
        MerchantPermissionTestBase._staff_phone_seq += 1
        phone = str(MerchantPermissionTestBase._staff_phone_seq)
        user = User.objects.create_user(
            phone=phone,
            username=f'staff_{role_name}',
            password='testpass123',
            user_type='merchant_staff',
            is_approved=True,
        )
        role = Role.objects.create(
            merchant=self.merchant,
            name=role_name,
            permissions={code: True for code in (permissions or [])},
        )
        profile = StaffProfile.objects.create(
            user=user,
            merchant=self.merchant,
            role=role,
            is_active=True,
        )
        if allowed_factories is not None:
            profile.allowed_factories.set(allowed_factories)
        return user


class MemberViewPermissionTest(MerchantPermissionTestBase):
    def test_finance_staff_can_access_member_list(self):
        staff = self._create_staff('finance', permissions=['finance_manage', 'member_manage'])
        self.client.login(phone=staff.phone, password='testpass123')
        response = self.client.get(reverse('member_list'))
        self.assertEqual(response.status_code, 200)

    def test_designer_staff_denied_member_list(self):
        staff = self._create_staff('designer', permissions=['design_layout', 'order_production'])
        self.client.login(phone=staff.phone, password='testpass123')
        response = self.client.get(reverse('member_list'))
        self.assertRedirects(response, reverse('merchant_dashboard'))

    def test_designer_staff_denied_member_pricing(self):
        staff = self._create_staff('designer', permissions=['design_layout'])
        self.client.login(phone=staff.phone, password='testpass123')
        response = self.client.get(reverse('member_pricing', args=[self.customer_profile.pk]))
        self.assertRedirects(response, reverse('merchant_dashboard'))

    def test_admin_can_access_member_profile_settings(self):
        self.client.login(phone=self.admin.phone, password='testpass123')
        response = self.client.get(reverse('member_profile_settings', args=[self.customer_profile.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '客户要求')
        self.assertContains(response, '默认特殊要求')

    def test_merchant_order_detail_with_multi_box_red_boxes(self):
        """打开含多红框订单详情不应 500（含 PDF 数量刷新）。"""
        import json
        from unittest.mock import patch

        boxes = [
            {'length_mm': 53.32, 'width_mm': 78.32, 'quantity': 4},
            {'length_mm': 68.09, 'width_mm': 60.48, 'quantity': 1},
            {'length_mm': 59.99, 'width_mm': 48.26, 'quantity': 3},
        ]
        self.order_item.red_box_data = json.dumps(boxes)
        self.order_item.save(update_fields=['red_box_data'])

        fake_extract = {
            'boxes': [
                {'length_mm': 53.3, 'width_mm': 78.3, 'quantity': 4},
            ],
        }
        with patch('utils.pdf_red_box.smart_extract_boxes_for_order', return_value=fake_extract), \
                patch('utils.pdf_processor._get_pdf_local_path', return_value='/tmp/fake.pdf'), \
                patch('utils.pdf_processor.cleanup_temp_pdf_path'):
            self.client.login(phone=self.admin.phone, password='testpass123')
            response = self.client.get(reverse('merchant_order_detail', args=[self.order.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '框1')

class PendingPaymentReleaseTest(MerchantPermissionTestBase):
    def setUp(self):
        super().setUp()
        self.customer_profile.credit_limit = Decimal('1000.00')
        self.customer_profile.credit_used = Decimal('0.00')
        self.customer_profile.save(update_fields=['credit_limit', 'credit_used'])
        self.pending_order = Order.objects.create(
            customer=self.customer_user,
            merchant=self.merchant,
            status='pending_payment',
            total_amount=Decimal('200.00'),
            factory=self.factory_gz,
            is_submitted=True,
        )

    def test_order_detail_shows_retry_credit_panel(self):
        finance = self._create_staff('finance', permissions=['finance_manage', 'order_view'])
        self.client.login(phone=finance.phone, password='testpass123')
        response = self.client.get(reverse('merchant_order_detail', args=[self.pending_order.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '重新扣款并进入生产')
        self.assertContains(response, '剩余额度')

    def test_retry_credit_payment_marks_paid_when_credit_available(self):
        finance = self._create_staff('finance', permissions=['finance_manage', 'order_view'])
        self.client.login(phone=finance.phone, password='testpass123')
        response = self.client.post(
            reverse('merchant_order_detail', args=[self.pending_order.id]),
            {'action': 'retry_credit_payment'},
        )
        self.assertRedirects(response, reverse('merchant_order_detail', args=[self.pending_order.id]))
        self.pending_order.refresh_from_db()
        self.assertEqual(self.pending_order.status, 'paid')
        self.customer_profile.refresh_from_db()
        self.assertEqual(self.customer_profile.credit_used, Decimal('200.00'))


class OrderCommunicationTest(MerchantPermissionTestBase):
    def test_merchant_staff_can_add_order_message(self):
        staff = self._create_staff('customer_service', permissions=['order_view'])
        self.client.login(phone=staff.phone, password='testpass123')

        response = self.client.post(
            reverse('merchant_order_detail', args=[self.order.id]),
            {'action': 'communicate', 'content': '已按电话沟通调整深度'},
        )

        self.assertRedirects(response, reverse('merchant_order_detail', args=[self.order.id]))
        message = CommunicationLog.objects.get(order=self.order)
        self.assertEqual(message.sender, staff)
        self.assertEqual(message.content, '已按电话沟通调整深度')

    def test_customer_can_reply_order_message(self):
        self.client.login(phone=self.customer_user.phone, password='testpass123')

        response = self.client.post(
            reverse('add_order_message', args=[self.order.id]),
            {'content': '确认按新的深度生产'},
        )

        self.assertRedirects(response, reverse('order_detail', args=[self.order.id]))
        message = CommunicationLog.objects.get(order=self.order)
        self.assertEqual(message.sender, self.customer_user)
        self.assertEqual(message.content, '确认按新的深度生产')

    def test_order_edit_creates_customer_visible_message(self):
        staff = self._create_staff('customer_service', permissions=['order_edit'])
        self.client.login(phone=staff.phone, password='testpass123')

        response = self.client.post(
            reverse('merchant_order_detail', args=[self.order.id]),
            {
                'action': 'update_order_info',
                'special_requests': '按电话沟通后的新版要求',
                'customer_message': '请客户确认新的加工要求。',
            },
        )

        self.assertRedirects(response, reverse('merchant_order_detail', args=[self.order.id]))
        message = CommunicationLog.objects.get(order=self.order)
        self.assertEqual(message.sender, staff)
        self.assertIn('订单信息已调整：订单备注', message.content)
        self.assertIn('请客户确认新的加工要求。', message.content)


class FactoryViewPermissionTest(MerchantPermissionTestBase):
    def test_production_staff_can_access_factory_list(self):
        staff = self._create_staff('production', permissions=['factory_manage', 'order_production'])
        self.client.login(phone=staff.phone, password='testpass123')
        response = self.client.get(reverse('factory_list'))
        self.assertEqual(response.status_code, 200)

    def test_cs_staff_denied_factory_list(self):
        staff = self._create_staff('customer_service', permissions=['order_view', 'member_manage'])
        self.client.login(phone=staff.phone, password='testpass123')
        response = self.client.get(reverse('factory_list'))
        self.assertRedirects(response, reverse('merchant_dashboard'))

    def test_restricted_staff_denied_other_factory_detail(self):
        staff = self._create_staff(
            'production',
            permissions=['factory_manage', 'order_production'],
            allowed_factories=[self.factory_nt],
        )
        self.client.login(phone=staff.phone, password='testpass123')
        response = self.client.get(reverse('factory_detail', args=[self.factory_gz.pk]))
        self.assertRedirects(response, reverse('factory_list'))

    def test_restricted_staff_can_access_allowed_factory_detail(self):
        staff = self._create_staff(
            'production',
            permissions=['factory_manage', 'order_production'],
            allowed_factories=[self.factory_nt],
        )
        self.client.login(phone=staff.phone, password='testpass123')
        response = self.client.get(reverse('factory_detail', args=[self.factory_nt.pk]))
        self.assertEqual(response.status_code, 200)


class DownloadViewPermissionTest(MerchantPermissionTestBase):
    def test_download_order_files_zips_all_source_files(self):
        self.order.status = 'paid'
        self.order.customer_service_processed_at = None
        self.order.save(update_fields=['status', 'customer_service_processed_at'])
        self.order_item.original_file_name = 'first.pdf'
        self.order_item.save(update_fields=['original_file_name'])
        OrderItem.objects.create(
            order=self.order,
            product_name='etching_concave',
            material='magnesium',
            thickness='1.5',
            length_mm=Decimal('60'),
            width_mm=Decimal('40'),
            quantity=1,
            unit_price=100,
            subtotal=100,
            original_file_name='second.pdf',
            file=SimpleUploadedFile('second.pdf', b'%PDF-1.4 second', content_type='application/pdf'),
        )

        staff = self._create_staff('customer_service', permissions=['order_view'])
        self.client.login(phone=staff.phone, password='testpass123')
        response = self.client.get(reverse('download_order_files', args=[self.order.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Content-Type'], 'application/zip')
        content = b''.join(response.streaming_content)
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            names = zf.namelist()
            self.assertEqual({name.split('_', 1)[1] for name in names}, {'first.pdf', 'second.pdf'})
            first_name = next(name for name in names if name.endswith('first.pdf'))
            second_name = next(name for name in names if name.endswith('second.pdf'))
            self.assertIn(b'%PDF-1.4 test', zf.read(first_name))
            self.assertIn(b'%PDF-1.4 second', zf.read(second_name))
        self.order.refresh_from_db()
        self.assertIsNotNone(self.order.customer_service_processed_at)

    def test_cs_staff_can_download_order_file(self):
        self.order.status = 'paid'
        self.order.customer_service_processed_at = None
        self.order.save(update_fields=['status', 'customer_service_processed_at'])
        staff = self._create_staff('customer_service', permissions=['order_view'])
        self.client.login(phone=staff.phone, password='testpass123')
        url = reverse('download_order_file', args=[self.order.pk, self.order_item.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.order.refresh_from_db()
        self.assertIsNotNone(self.order.customer_service_processed_at)

    def test_finance_staff_denied_download_order_file(self):
        staff = self._create_staff('finance', permissions=['finance_manage', 'member_manage'])
        self.client.login(phone=staff.phone, password='testpass123')
        url = reverse('download_order_file', args=[self.order.pk, self.order_item.pk])
        response = self.client.get(url)
        self.assertRedirects(response, reverse('merchant_dashboard'))

    def test_restricted_staff_denied_download_other_factory_order(self):
        staff = self._create_staff(
            'production',
            permissions=['order_production'],
            allowed_factories=[self.factory_nt],
        )
        self.client.login(phone=staff.phone, password='testpass123')
        url = reverse('download_order_file', args=[self.order.pk, self.order_item.pk])
        response = self.client.get(url)
        self.assertRedirects(response, reverse('merchant_dashboard'))

    def test_restricted_staff_can_download_allowed_factory_order(self):
        staff = self._create_staff(
            'production',
            permissions=['order_production'],
            allowed_factories=[self.factory_gz],
        )
        self.client.login(phone=staff.phone, password='testpass123')
        url = reverse('download_order_file', args=[self.order.pk, self.order_item.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
