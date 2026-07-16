import tempfile
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import CustomerProfile, User, Merchant
from apps.orders.models import OrderUploadTask


@override_settings(
    MEDIA_ROOT=tempfile.mkdtemp(),
    DEFAULT_FILE_STORAGE='django.core.files.storage.FileSystemStorage',
)
class BatchUploadFilesViewTests(TestCase):
    def setUp(self):
        self.merchant = Merchant.objects.create(
            name='测试商家',
            status='approved',
            invite_code='TESTINVITE',
        )
        self.user = User.objects.create_user(
            username='customer_test',
            phone='13800138001',
            password='testpass123',
            user_type='customer',
            is_active=True,
            is_approved=True,
        )
        CustomerProfile.objects.create(
            user=self.user,
            merchant=self.merchant,
            registration_status='approved',
        )
        self.client.force_login(self.user)

    @patch('apps.customer_platform.views._process_upload_task')
    def test_batch_upload_processes_immediately_and_returns_file_results(self, mock_process):
        pdf_file = SimpleUploadedFile('demo.pdf', b'%PDF-1.4\n', content_type='application/pdf')

        def fake_process(task_id, already_processing=False):
            task = OrderUploadTask.objects.get(id=task_id)
            task.status = 'done'
            task.result = {
                'success': True,
                'file_path': task.file_path,
                'file_name': task.original_name,
                'area': 12.3,
                'pdf_width_mm': 100,
                'pdf_height_mm': 200,
                'preview_url': 'previews/demo.png',
                'preview_path': 'previews/demo.png',
                'box_count': 1,
                'first_length': 10,
                'first_width': 20,
                'first_quantity': 3,
                'boxes': [],
            }
            task.save(update_fields=['status', 'result', 'updated_at'])

        mock_process.side_effect = fake_process

        response = self.client.post(reverse('batch_upload_files'), {'pdf_files': [pdf_file]})

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['success'])
        self.assertIn('files', data)
        self.assertEqual(len(data['files']), 1)
        self.assertTrue(data['files'][0]['success'])
        self.assertEqual(data['files'][0]['status'], 'done')
        self.assertEqual(data['files'][0]['first_quantity'], 3)

        task = OrderUploadTask.objects.get(original_name='demo.pdf')
        self.assertEqual(task.status, 'done')
        self.assertNotEqual(task.status, 'pending')
