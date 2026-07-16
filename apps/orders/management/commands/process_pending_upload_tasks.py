"""
处理处于 pending / 卡住的 processing 状态的上传任务。
可手动执行，也可配置 cron 定时调度（建议每 2 分钟）。
管理命令在当前进程同步执行，不依赖 Web 线程池。
"""
from django.core.management.base import BaseCommand
from django.utils import timezone
from datetime import timedelta

from apps.orders.models import OrderUploadTask
from utils.upload_queue import schedule_upload_tasks


class Command(BaseCommand):
    help = '处理 pending 或卡住的上传任务（同步执行，适用于 cron）'

    def handle(self, *args, **options):
        now = timezone.now()

        pending_tasks = OrderUploadTask.objects.filter(
            status='pending',
            updated_at__lt=now - timedelta(minutes=2),
        )

        stuck_tasks = OrderUploadTask.objects.filter(
            status='processing',
            updated_at__lt=now - timedelta(minutes=5),
        )

        total = pending_tasks.count() + stuck_tasks.count()
        if total == 0:
            self.stdout.write(self.style.SUCCESS('没有需要处理的上传任务'))
            return

        for task in pending_tasks:
            self.stdout.write(f'排队 pending 任务: {task.id} ({task.original_name})')

        for task in stuck_tasks:
            task.status = 'pending'
            task.save(update_fields=['status', 'updated_at'])
            self.stdout.write(f'重启卡住任务: {task.id} ({task.original_name})')

        schedule_upload_tasks()

        self.stdout.write(self.style.SUCCESS(f'共处理 {total} 个任务'))
