"""
????????PyMuPDF??? OSS?

?????? plate_file > file
?????? preview_image???????> ? PDF ??????
"""

import logging
import os
import tempfile

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

logger = logging.getLogger(__name__)


def get_preview_item(order):
    """????????????????????"""
    items = list(order.items.all())
    for item in items:
        if item.plate_file:
            return item
    for item in items:
        if item.file:
            return item
    return items[0] if items else None


def _cached_preview_url(rel_name):
    if not rel_name:
        return None
    try:
        if default_storage.exists(rel_name):
            return default_storage.url(rel_name)
    except Exception:
        pass
    local = os.path.join(settings.MEDIA_ROOT, rel_name)
    if os.path.exists(local):
        return settings.MEDIA_URL + rel_name
    return None


def _save_preview_to_storage(tmp_path, rel_path):
    if default_storage.exists(rel_path):
        default_storage.delete(rel_path)
    with open(tmp_path, 'rb') as f:
        default_storage.save(rel_path, ContentFile(f.read()))
    return default_storage.url(rel_path)


def ensure_item_preview(item, dpi=150, save=True, force=False):
    """
    ??????????????? URL?
    force=True ????????
    """
    if not item:
        return None

    rel_path = f"previews/factory_{item.id}.png"

    if not force and item.preview_image and item.preview_image.name:
        url = _cached_preview_url(item.preview_image.name)
        if url:
            return url

    if not force:
        url = _cached_preview_url(rel_path)
        if url:
            if save and (not item.preview_image or item.preview_image.name != rel_path):
                item.preview_image = rel_path
                item.save(update_fields=['preview_image'])
            return url

    pdf_rel = None
    use_effect = False
    if item.plate_file:
        pdf_rel = item.plate_file.name
        use_effect = True
    elif item.file:
        pdf_rel = item.file.name

    if not pdf_rel:
        return None

    url = None
    if use_effect:
        url = _generate_effect_preview_to_storage(
            pdf_rel, rel_path,
            product_name=item.product_name,
            plate_type_key=getattr(item, 'plate_type', None),
            dpi=dpi,
        )
    else:
        from utils.pdf_processor import generate_pdf_preview
        url = generate_pdf_preview(pdf_rel, rel_path, dpi=dpi)

    if url and save:
        item.preview_image = rel_path
        item.save(update_fields=['preview_image'])
    return url


def _generate_effect_preview_to_storage(pdf_rel, output_rel, product_name, plate_type_key=None, dpi=150):
    """? OSS/?? PDF ??????????? default_storage?"""
    from utils.pdf_processor import _get_pdf_local_path, cleanup_temp_pdf_path
    from utils.plate_preview_effects import (
        apply_plate_effect, get_effect_type, remove_red_boxes_from_pdf,
    )
    import fitz
    from PIL import Image

    local_pdf = _get_pdf_local_path(pdf_rel)
    if not local_pdf:
        logger.warning('[order_preview] ???? PDF: %s', pdf_rel)
        return None

    tmp_png = None
    try:
        doc = fitz.open(local_pdf)
        if len(doc) == 0:
            doc.close()
            return None
        remove_red_boxes_from_pdf(doc)
        page = doc[0]
        zoom = dpi / 72
        mat = fitz.Matrix(zoom, zoom)
        pix = page.get_pixmap(matrix=mat)
        img = Image.frombytes('RGB', [pix.width, pix.height], pix.samples)
        doc.close()

        effect_type = get_effect_type(product_name, plate_type_key)
        result = apply_plate_effect(img, effect_type)
        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
            tmp_png = tmp.name
        result.save(tmp_png, 'PNG')
        return _save_preview_to_storage(tmp_png, output_rel)
    except Exception:
        logger.exception('[order_preview] ????????? item_pdf=%s', pdf_rel)
        return None
    finally:
        cleanup_temp_pdf_path(local_pdf, pdf_rel)
        if tmp_png and os.path.exists(tmp_png):
            try:
                os.unlink(tmp_png)
            except OSError:
                pass


def get_order_board_context(order, dpi=150):
    """
    ??????????? + ?? PDF ?????
    ?? dict: preview_url, production_pdf_url, plate_batch_id, item
    """
    from django.urls import reverse

    item = get_preview_item(order)
    preview_url = ensure_item_preview(item, dpi=dpi) if item else None

    production_pdf_url = None
    plate_batch_id = None
    layout_image_url = None

    batch = None
    if item and item.plate_batch_id:
        batch = item.plate_batch
    if not batch:
        for it in order.items.all():
            if it.plate_batch_id:
                batch = it.plate_batch
                break

    if batch:
        plate_batch_id = batch.id
        if batch.production_pdf:
            try:
                production_pdf_url = reverse(
                    'download_plate_batch_file',
                    args=[batch.id, 'production_pdf'],
                )
            except Exception:
                pass
        if batch.layout_image:
            try:
                layout_image_url = reverse(
                    'download_plate_batch_file',
                    args=[batch.id, 'layout_image'],
                )
            except Exception:
                pass

    return {
        'item': item,
        'preview_url': preview_url,
        'production_pdf_url': production_pdf_url,
        'layout_image_url': layout_image_url,
        'plate_batch_id': plate_batch_id,
    }


def ensure_batch_item_previews(batch, dpi=150):
    """????/???????????????????????"""
    items = set()
    for bi in batch.items.select_related('order_item').all():
        if bi.order_item:
            items.add(bi.order_item)
    for item in items:
        ensure_item_preview(item, dpi=dpi, force=True)


def customer_preview_rel_path(item):
    return f"customer_previews/{item.id}.png"


def customer_item_has_preview(item):
    if not item:
        return False
    if item.preview_image and item.preview_image.name and _cached_preview_url(item.preview_image.name):
        return True
    if _cached_preview_url(customer_preview_rel_path(item)):
        return True
    if item.file and item.file.name:
        from utils.pdf_processor import _get_pdf_local_path
        try:
            if default_storage.exists(item.file.name):
                return True
        except Exception:
            pass
        if _get_pdf_local_path(item.file.name):
            return True
    return False


def customer_item_file_exists(item):
    return customer_item_has_preview(item)


def ensure_customer_item_preview(item, dpi=150, force=False):
    if not item:
        return None

    if not force and item.preview_image and item.preview_image.name:
        if _cached_preview_url(item.preview_image.name):
            return item.preview_image.name

    rel_path = customer_preview_rel_path(item)
    if not force and _cached_preview_url(rel_path):
        return rel_path

    if not item.file or not item.file.name:
        return item.preview_image.name if item.preview_image and item.preview_image.name else None

    from utils.pdf_processor import generate_pdf_preview
    url = generate_pdf_preview(item.file.name, rel_path, dpi=dpi)
    if url:
        if not item.preview_image or item.preview_image.name != rel_path:
            item.preview_image = rel_path
            item.save(update_fields=['preview_image'])
        return rel_path
    return item.preview_image.name if item.preview_image and item.preview_image.name else None


def enrich_customer_order_items(order):
    from django.urls import reverse

    for item in order.items.all():
        storage_path = ensure_customer_item_preview(item, dpi=150)
        item.file_exists = customer_item_file_exists(item)
        item.preview_url = None
        if storage_path or customer_item_has_preview(item):
            try:
                item.preview_url = reverse(
                    'download_customer_preview',
                    args=[order.id, item.id],
                )
            except Exception:
                if storage_path:
                    item.preview_url = _cached_preview_url(storage_path)
        if not item.preview_url and item.preview_image:
            try:
                item.preview_url = item.preview_image.url
            except Exception:
                pass
    return order


def enrich_merchant_order_items(order):
    """商户订单详情：为明细附加预览图 URL（与客户端展示一致）。"""
    for item in order.items.all():
        item.preview_url = None
        if item.preview_image and item.preview_image.name:
            url = _cached_preview_url(item.preview_image.name)
            if url:
                item.preview_url = url
            else:
                try:
                    item.preview_url = item.preview_image.url
                except Exception:
                    pass
        if not item.preview_url and item.file:
            path = ensure_customer_item_preview(item, dpi=150)
            if path:
                item.preview_url = _cached_preview_url(path)
    return order


def stream_customer_item_preview(item, dpi=150):
    """?? (bytes, content_type) ? (None, None)?"""
    path = ensure_customer_item_preview(item, dpi=dpi)
    if not path:
        return None, None
    try:
        with default_storage.open(path, 'rb') as f:
            return f.read(), 'image/png'
    except Exception:
        local = os.path.join(settings.MEDIA_ROOT, path)
        if os.path.exists(local):
            with open(local, 'rb') as f:
                return f.read(), 'image/png'
    return None, None
