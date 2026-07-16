# -*- coding: utf-8 -*-
"""
?????????????????????? Gunicorn?
"""

import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from apps.orders.models import OrderUploadTask
from utils.upload_tasks import process_upload_task

logger = logging.getLogger(__name__)

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='upload_dispatch')
_dispatch_lock = threading.Lock()
SLOT_PREFIX = 'upload:slot:'
SLOT_TTL = 600


def _max_concurrent():
    return getattr(settings, 'UPLOAD_MAX_CONCURRENT', 2)


def _use_redis_slots():
    backend = settings.CACHES.get('default', {}).get('BACKEND', '')
    return 'redis' in backend.lower()


def _count_processing():
    return OrderUploadTask.objects.filter(status='processing').count()


def _acquire_slot(task_id):
    """? worker ???????? Redis ???? DB ???"""
    max_c = _max_concurrent()
    if _use_redis_slots():
        for i in range(max_c):
            key = f'{SLOT_PREFIX}{i}'
            if cache.add(key, str(task_id), SLOT_TTL):
                return i
        return None
    if _count_processing() >= max_c:
        return None
    return -1  # ? Redis??? DB ????????


def _release_slot(slot):
    if slot is None or slot < 0:
        return
    cache.delete(f'{SLOT_PREFIX}{slot}')


def _claim_pending_task():
    """?????? pending ???"""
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


def _run_upload_task(task_id, slot):
    try:
        process_upload_task(task_id, already_processing=True)
    except Exception:
        logger.exception('????????: %s', task_id)
    finally:
        _release_slot(slot)
        schedule_upload_tasks()


def schedule_upload_tasks():
    """??????????? worker??????????"""
    with _dispatch_lock:
        max_c = _max_concurrent()
        started = 0
        while started < max_c:
            if _use_redis_slots():
                active = sum(
                    1 for i in range(max_c)
                    if cache.get(f'{SLOT_PREFIX}{i}') is not None
                )
                if active >= max_c:
                    break
            elif _count_processing() >= max_c:
                break

            task = _claim_pending_task()
            if not task:
                break

            slot = _acquire_slot(task.id)
            if slot is None:
                # ??????? pending ?????
                OrderUploadTask.objects.filter(pk=task.pk, status='processing').update(
                    status='pending',
                    updated_at=timezone.now(),
                )
                break

            _executor.submit(_run_upload_task, task.id, slot)
            started += 1

        if started:
            logger.info('??? %s ???????', started)


def queue_upload_task(task_id):
    """Queue a task and optionally dispatch it from the web process."""
    if not getattr(settings, 'UPLOAD_PROCESS_IN_WEB', False):
        logger.info('upload task queued for background worker: %s', task_id)
        return
    schedule_upload_tasks()
