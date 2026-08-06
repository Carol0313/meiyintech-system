# -*- coding: utf-8 -*-
"""
?????????????????????
"""

import logging
import os
import uuid

import fitz
from django.conf import settings
from django.db import connection

from apps.orders.models import OrderUploadTask

logger = logging.getLogger(__name__)


def calculate_pdf_area(file_path, box_info=None):
    """?? PDF ?????????"""
    try:
        if box_info:
            return box_info['total_area_cm2']
        doc = fitz.open(file_path)
        page = doc[0]
        rect = page.rect
        width_mm = rect.width * 25.4 / 72
        height_mm = rect.height * 25.4 / 72
        area_cm2 = (width_mm * height_mm) / 100.0
        doc.close()
        return round(area_cm2, 1)
    except Exception:
        return 0


def get_pdf_page_dimensions(file_path):
    """?? PDF ?????????"""
    from utils.pdf_processor import _get_pdf_local_path

    local_path = _get_pdf_local_path(file_path)
    if not local_path:
        return None, None

    doc = None
    try:
        doc = fitz.open(local_path)
        page = doc[0]
        rect = page.rect
        pt_to_mm = 25.4 / 72.0
        width_mm = round(rect.width * pt_to_mm, 1)
        height_mm = round(rect.height * pt_to_mm, 1)
        return width_mm, height_mm
    except Exception:
        return None, None
    finally:
        if doc:
            doc.close()
        if local_path != file_path and not str(local_path).startswith(str(settings.MEDIA_ROOT)):
            try:
                os.unlink(local_path)
            except OSError:
                pass


def _preview_dpi_for_page(page):
    """?????????? DPI????????"""
    cap = getattr(settings, 'UPLOAD_PREVIEW_DPI', 72)
    max_side_pt = max(page.rect.width, page.rect.height)
    max_side_mm = max_side_pt * 25.4 / 72
    if max_side_mm <= 0:
        return min(cap, 72)
    # ??? 800px????? cap
    dynamic = int(800 * 25.4 / max_side_mm)
    return max(36, min(cap, dynamic))


def process_upload_task(task_id, already_processing=False):
    """
    ???? PDF ?????
    already_processing=True ??? pending?processing?????????
    """
    from utils.pdf_processor import _get_pdf_local_path, generate_pdf_preview
    from utils.pdf_red_box import smart_extract_boxes_for_order

    task = None
    local_path = None
    try:
        task = OrderUploadTask.objects.get(id=task_id)
        if not already_processing:
            task.status = 'processing'
            task.save(update_fields=['status', 'updated_at'])

        file_path = task.file_path
        local_path = _get_pdf_local_path(file_path)
        if not local_path:
            raise Exception('????????')

        pdf_w_mm, pdf_h_mm = get_pdf_page_dimensions(local_path)

        box_info = None
        try:
            box_info = smart_extract_boxes_for_order(local_path)
        except Exception:
            logger.exception('??????: %s', task_id)

        area = calculate_pdf_area(local_path, box_info)

        preview_url = None
        preview_path = f"order_files/{task.user_id}/previews/{uuid.uuid4().hex}.png"
        img_width, img_height = 0, 0
        target_dpi = getattr(settings, 'UPLOAD_PREVIEW_DPI', 72)
        box_previews = []
        merged_preview_path = None
        
        try:
            doc_tmp = fitz.open(local_path)
            page_tmp = doc_tmp[0]
            target_dpi = _preview_dpi_for_page(page_tmp)
            doc_tmp.close()

            preview_result = generate_pdf_preview(
                local_path, preview_path,
                dpi=target_dpi, black_only=True, return_size=True,
            )
            if preview_result:
                preview_url, img_width, img_height = preview_result
        except Exception:
            logger.exception('???????: %s', task_id)

        try:
            from utils.pdf_processor import extract_box_images, merge_box_images
            boxes_dir = f"order_files/{task.user_id}/box_previews/{uuid.uuid4().hex}"
            boxes_result = extract_box_images(
                local_path,
                boxes_dir,
                dpi=target_dpi,
                color_mode="binary",
                box_info=box_info,
            )

            if boxes_result and boxes_result.get('boxes'):
                for box in boxes_result['boxes']:
                    box_previews.append({
                        'index': box['index'],
                        'page': box['page'],
                        'x': box['x'],
                        'y': box['y'],
                        'width': box['width'],
                        'height': box['height'],
                        'width_mm': box['width_mm'],
                        'height_mm': box['height_mm'],
                        'area_mm2': box['area_mm2'],
                        'file_path': box['file_path'],
                    })

                merged_preview_path = f"order_files/{task.user_id}/previews/{uuid.uuid4().hex}_merged.png"
                box_images_for_merge = [
                    {'file_path': b['file_path']}
                    for b in box_previews
                ]
                merge_box_images(box_images_for_merge, merged_preview_path, max_cols=4)

            logger.info('框预览图生成成功: %d 个框, 任务: %s', len(box_previews), task_id)
        except Exception:
            logger.exception('框预览图生成失败: %s', task_id)

        boxes_pixel = []
        if box_info and box_info.get('boxes') and img_width > 0 and img_height > 0:
            doc = fitz.open(local_path)
            page = doc[0]
            page_pt_width = page.rect.width
            page_pt_height = page.rect.height
            doc.close()

            px_scale_x = img_width / page_pt_width if page_pt_width > 0 else 1
            px_scale_y = img_height / page_pt_height if page_pt_height > 0 else px_scale_x

            for idx_box, b in enumerate(box_info['boxes']):
                boxes_pixel.append({
                    'id': idx_box,
                    'x': round(b.get('x', 0) * px_scale_x, 2),
                    'y': round(b.get('y', 0) * px_scale_y, 2),
                    'width': round(b.get('width', b.get('length_mm', 0) * 72 / 25.4) * px_scale_x, 2),
                    'height': round(b.get('height', b.get('width_mm', 0) * 72 / 25.4) * px_scale_y, 2),
                    'length_mm': b.get('length_mm', 0),
                    'width_mm': b.get('width_mm', 0),
                    'quantity': b.get('quantity', 1),
                })

        result = {
            'success': True,
            'file_path': file_path,
            'file_name': task.original_name,
            'area': area,
            'pdf_width_mm': pdf_w_mm,
            'pdf_height_mm': pdf_h_mm,
            'preview_url': preview_path,
            'preview_path': preview_path,
            'merged_preview_path': merged_preview_path,
            'box_previews': box_previews,
            'box_count': box_info.get('box_count', 0) if box_info else 0,
            'first_length': box_info.get('first_length', 0) if box_info else 0,
            'first_width': box_info.get('first_width', 0) if box_info else 0,
            'first_quantity': box_info.get('first_quantity', 1) if box_info else 1,
            'boxes': boxes_pixel,
        }
        task.status = 'done'
        task.result = result
        task.save(update_fields=['status', 'result', 'updated_at'])

    except Exception as e:
        logger.exception('????????: %s', task_id)
        if task:
            task.status = 'failed'
            task.error = str(e)[:500]
            task.save(update_fields=['status', 'error', 'updated_at'])
    finally:
        if local_path and task and local_path != os.path.join(settings.MEDIA_ROOT, task.file_path):
            if not str(local_path).startswith(str(settings.MEDIA_ROOT)):
                try:
                    os.unlink(local_path)
                except OSError:
                    logger.warning('???? PDF ??', exc_info=True)
        connection.close()
