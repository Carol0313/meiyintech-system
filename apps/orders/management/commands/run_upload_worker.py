"""
Run the upload processing worker.

The web process only creates OrderUploadTask rows. This command is intended to
run as an independent systemd service so PDF recognition/preview generation
does not block Gunicorn request workers.
"""
import signal
import time
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.orders.models import OrderUploadTask
from utils.upload_tasks import process_upload_task


class Command(BaseCommand):
    help = '运行 PDF 上传识别/预览后台 worker'

    def add_arguments(self, parser):
        parser.add_argument('--sleep', type=float, default=2.0, help='空队列时休眠秒数，默认 2 秒')
        parser.add_argument('--once', action='store_true', help='只处理当前已有任务后退出')
        parser.add_argument('--stale-minutes', type=int, default=10, help='processing 超过多少分钟视为卡住，默认 10 分钟')

    def handle(self, *args, **options):
        self._stopping = False
        signal.signal(signal.SIGTERM, self._stop)
        signal.signal(signal.SIGINT, self._stop)

        sleep_seconds = max(options['sleep'], 0.5)
        once = options['once']
        stale_minutes = options['stale_minutes']

        self.stdout.write(self.style.SUCCESS('upload worker started'))
        self._reset_stale_tasks(stale_minutes)

        while not self._stopping:
            task = self._claim_next_task()
            if not task:
                if once:
                    break
                time.sleep(sleep_seconds)
                self._reset_stale_tasks(stale_minutes)
                continue

            self.stdout.write(f'processing upload task {task.id} ({task.original_name})')
            process_upload_task(task.id, already_processing=True)

        self.stdout.write(self.style.WARNING('upload worker stopped'))

    def _stop(self, signum, frame):
        self._stopping = True

    def _reset_stale_tasks(self, stale_minutes):
        deadline = timezone.now() - timedelta(minutes=stale_minutes)
        count = OrderUploadTask.objects.filter(
            status='processing',
            updated_at__lt=deadline,
        ).update(status='pending', updated_at=timezone.now())
        if count:
            self.stdout.write(self.style.WARNING(f'requeued {count} stale upload task(s)'))

    def _claim_next_task(self):
        with transaction.atomic():
            task = (
                OrderUploadTask.objects
                .select_for_update(skip_locked=True)
                .filter(status='pending')
                .order_by('created_at')
                .first()
            )
            if not task:
                return None
            task.status = 'processing'
            task.save(update_fields=['status', 'updated_at'])
            return task
