# -*- coding: utf-8 -*-
"""
智能拼版导出结果落库：每个板页生成一个 PlateBatch（含确认图/生产 PDF），
并按文件名尽最大努力自动关联订单与生产工厂：

- 订单：文件名中出现平台订单号（客户缩写-YYYYMMDD-NNN）即关联；
  命中订单后再按 original_file_name / 上传文件名匹配订单明细；
- 工厂：文件名首段（- 之前）为 广州/南通/佛山/上海 时映射到工厂 code，
  仅当整批件都指向同一家工厂时才自动赋值；
- 关联不上的件：PlateBatchItem.order/order_item 留空，source_filename 记下来源文件名。

所有匹配都是 best-effort：绝不因为关联失败而阻断导出落库。
"""

import json
import logging
import os
import re

from django.core.files import File

from apps.orders.models import Order, PlateBatch, PlateBatchItem

logger = logging.getLogger(__name__)

SN_RE = re.compile(r'([0-9A-Za-z一-龥]+-\d{8}-\d{3})')

# 文件名首段（客服指定工厂）→ Factory.code
FACTORY_PREFIX_CODES = {
    '广州': 'guangzhou',
    '南通': 'nantong',
    '佛山': 'foshan',
    '上海': 'shanghai',
}


def match_order_for_filename(merchant, filename):
    """文件名含平台订单号则返回对应 Order（限本商家），否则 None。"""
    m = SN_RE.search(filename or '')
    if not m:
        return None
    return Order.objects.filter(merchant=merchant, sn=m.group(1)).first()


def match_order_item(order, filename):
    """在订单内匹配明细：原始文件名 ⊂ 上传文件名 优先，其次上传文件名，再次唯一明细兜底。"""
    if not order:
        return None
    items = list(order.items.all())
    if not items:
        return None
    base = os.path.basename(filename or '')
    for it in items:
        orig = (getattr(it, 'original_file_name', '') or '').strip()
        if orig and orig in base:
            return it
    for it in items:
        fn = os.path.basename(it.file.name) if it.file else ''
        if fn and fn in base:
            return it
    if len(items) == 1:
        return items[0]
    return None


def match_factory_for_filenames(merchant, filenames):
    """整批文件名首段都指向同一家工厂时返回该 Factory，否则 None。"""
    codes = set()
    for fn in filenames:
        head = re.split(r'[-_—\s]', os.path.basename(fn or ''))[0]
        code = FACTORY_PREFIX_CODES.get(head)
        if code:
            codes.add(code)
    if len(codes) == 1:
        return merchant.factories.filter(code=codes.pop(), is_active=True).first()
    return None


def _uniform(values):
    vals = {str(v).strip() for v in values if str(v or '').strip()}
    return vals.pop() if len(vals) == 1 else ''


def _save_field_file(field, src_path, name):
    with open(src_path, 'rb') as f:
        field.save(name, File(f), save=False)


def create_batches_from_export(merchant, user, board, pieces_meta, export_result,
                               piece_infos=None):
    """
    导出成功后落库。board 为 nest_all 结果中某一板材规格的字典，
    export_result 为 export_all 的返回。piece_infos: [{piece_id, thickness, note}]。
    返回 [PlateBatch, ...]（每个板页一个批次）。
    """
    infos = {p.get('piece_id'): p for p in (piece_infos or [])}
    filenames = [m.get('name', '') for m in pieces_meta.values()]
    factory = match_factory_for_filenames(merchant, filenames)
    bw, bh = float(board.get('board_w', 0)), float(board.get('board_h', 0))

    batches = []
    for bin_idx, layout in enumerate(board.get('layouts', [])):
        if not layout:
            continue
        pdf = (export_result.get('pdfs') or [None] * 999)[bin_idx]
        confirm = (export_result.get('confirms') or [None] * 999)[bin_idx]
        if not pdf:
            continue

        used_area = sum(float(it['w']) * float(it['h']) for it in layout)
        usage = round(used_area / (bw * bh) * 100, 1) if bw * bh else None

        # 订单/明细匹配（同一来源文件只查一次）
        order_cache = {}
        rectangles, items_kw = [], []
        for it in layout:
            meta = pieces_meta.get(it['piece_id']) or {}
            fname = meta.get('name', '')
            if fname not in order_cache:
                order = match_order_for_filename(merchant, fname)
                order_cache[fname] = (order, match_order_item(order, fname))
            order, order_item = order_cache[fname]
            info = infos.get(it['piece_id']) or {}
            seq = meta.get('seq', '?')
            rid = '%s_%s' % (order_item.id if order_item else it['piece_id'],
                             it.get('copy', 1))
            rectangles.append({
                'id': rid,
                'x': round(float(it['x']), 2),
                'y': round(float(it['y']), 2),
                'width': round(float(it['w']), 2),
                'height': round(float(it['h']), 2),
                'rotation': 90 if it.get('rotated') else 0,
                'label': order.sn if order else fname,
                'order_sn': order.sn if order else '',
                'customer_phone': '',
                'piece_name': fname,
                'piece_seq': '#%s-%s' % (seq, it.get('copy', 1)),
                'note': info.get('note', ''),
            })
            items_kw.append({
                'order': order, 'order_item': order_item, 'source_filename': fname,
                'x': it['x'], 'y': it['y'], 'width': it['w'], 'height': it['h'],
                'rotation': 90 if it.get('rotated') else 0,
            })

        layout_data = {
            'plate_width': bw,
            'plate_height': bh,
            'plate_spec_name': board.get('spec', ''),
            'placed_count': len(layout),
            'usage_rate': usage,
            'algorithm': 'maxrects',
            'source': 'smart_nest_online',
            'page_w_mm': pdf.get('page_w_mm'),
            'page_h_mm': pdf.get('page_h_mm'),
            'rectangles': rectangles,
        }

        batch = PlateBatch(
            merchant=merchant,
            factory=factory,
            product_name='',
            material=_uniform((infos.get(pid) or {}).get('material')
                              for pid in {it['piece_id'] for it in layout}),
            thickness=_uniform((infos.get(pid) or {}).get('thickness')
                               for pid in {it['piece_id'] for it in layout}),
            plate_spec_name=board.get('spec', ''),
            plate_width=bw,
            plate_height=bh,
            layout_data=json.dumps(layout_data, ensure_ascii=False),
            usage_rate=usage,
            status='auto_generated',
            designer=user if getattr(user, 'is_authenticated', False) else None,
            designer_note='智能拼版在线工具导出',
        )
        if confirm and os.path.isfile(confirm.get('path', '')):
            _save_field_file(batch.layout_image, confirm['path'], confirm['name'])
        if os.path.isfile(pdf.get('path', '')):
            _save_field_file(batch.production_pdf, pdf['path'], pdf['name'])
        batch.save()

        for kw in items_kw:
            PlateBatchItem.objects.create(plate_batch=batch, **kw)
            oi = kw.get('order_item')
            if oi is not None:
                oi.plate_batch = batch
                oi.save(update_fields=['plate_batch'])
        batches.append(batch)

    return batches
