"""
跨订单拼版算法 + 拼版效果图生成

核心功能：
1. 按 (product_name, material, thickness) 分组聚合待拼版订单
2. 使用 rectpack 算法将多个订单的 items 拼到一张/多张物理大版上
3. 生成高清拼版效果图（Pillow）
4. 保存 PlateBatch / PlateBatchItem 记录
"""

import json
import logging
import os
import math
import random
from io import BytesIO
from decimal import Decimal
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from PIL import Image, ImageDraw, ImageFont
import fitz  # PyMuPDF

logger = logging.getLogger(__name__)

from apps.orders.models import OrderItem, PlateBatch, PlateBatchItem
from utils.plate_type_rules import PLATE_SPECS, get_spacing_mm

AUTO_LAYOUT_ALGORITHMS = ('maxrects', 'guillotine', 'skyline')


def parse_layout_rect_id(rect_id):
    """
    解析拼版矩形 ID。

    新格式: <order_item_uuid>_<box_index>_<copy_index>
    旧格式: <order_item_uuid>_<box_index>
    """
    parts = str(rect_id or '').split('_')
    order_item_id = parts[0] if parts else ''
    box_index = 0
    copy_index = 0
    if len(parts) >= 2:
        try:
            box_index = int(parts[1])
        except (TypeError, ValueError):
            box_index = 0
    if len(parts) >= 3:
        try:
            copy_index = int(parts[2])
        except (TypeError, ValueError):
            copy_index = 0
    return order_item_id, box_index, copy_index


def _detect_packed_rotation(orig, pack_w, pack_h, tol=1.5):
    """根据 packer 输出尺寸判断是否旋转 90°。"""
    in_w = float(orig['width'])
    in_h = float(orig['height'])
    if abs(pack_w - in_w) <= tol and abs(pack_h - in_h) <= tol:
        return 0
    if abs(pack_w - in_h) <= tol and abs(pack_h - in_w) <= tol:
        return 90
    return 0


def _make_placed_rect(packer_rect, orig, bin_index=0):
    """将 rectpack 输出转为内部 placed 结构（含旋转检测）。"""
    pack_w = round(float(packer_rect.width), 2)
    pack_h = round(float(packer_rect.height), 2)
    rotation = _detect_packed_rotation(orig, pack_w, pack_h)
    return {
        'id': packer_rect.rid,
        'x': round(float(packer_rect.x), 2),
        'y': round(float(packer_rect.y), 2),
        'width': pack_w,
        'height': pack_h,
        'orig_width': orig['orig_width'],
        'orig_height': orig['orig_height'],
        'rotation': rotation,
        'label': orig['label'],
        'original_item': orig['original_item'],
        'order_sn': orig['order_sn'],
        'customer_phone': orig['customer_phone'],
        'product_display': orig['product_display'],
        'box_index': orig.get('box_index', 0),
        'copy_index': orig.get('copy_index', 0),
        'bin_index': bin_index,
    }


def _layout_rectangles_from_placed(placed):
    """layout_data.rectangles 序列化结构。"""
    return [
        {
            'id': r['id'],
            'x': r['x'],
            'y': r['y'],
            'width': r['orig_width'],
            'height': r['orig_height'],
            'rotation': r.get('rotation', 0),
            'label': r['label'],
            'order_sn': r['order_sn'],
            'customer_phone': str(r['customer_phone']),
            'box_index': r.get('box_index', 0),
            'copy_index': r.get('copy_index', 0),
        }
        for r in placed
    ]


def _validate_no_overlap(placed, plate_w, plate_h, label=''):
    """记录重叠/越界（不阻断流程，便于排查假拼版）。"""
    issues = []
    for i, a in enumerate(placed):
        ax2 = a['x'] + a['orig_width']
        ay2 = a['y'] + a['orig_height']
        if a['x'] < -0.01 or a['y'] < -0.01 or ax2 > plate_w + 0.5 or ay2 > plate_h + 0.5:
            issues.append(f"{a['id']} 越界")
        for b in placed[i + 1:]:
            bx2 = b['x'] + b['orig_width']
            by2 = b['y'] + b['orig_height']
            if a['x'] < bx2 and b['x'] < ax2 and a['y'] < by2 and b['y'] < ay2:
                issues.append(f"{a['id']} 与 {b['id']} 重叠")
    if issues:
        logger.warning('[拼版] %s 布局校验: %s', label, '; '.join(issues[:5]))
    return not issues


def item_has_plate_file(item):
    """订单项是否已上传制版文件（待拼版手动流程必需）。"""
    return bool(item.plate_file and item.plate_file.name)


def item_has_layout_source(item, require_plate_file=False):
    """订单项是否有可用于拼版的 PDF（制版文件优先，可回退客户原文件）。"""
    if item_has_plate_file(item):
        return True
    if require_plate_file:
        return False
    return bool(item.file and item.file.name)


def get_items_for_plate_batching(merchant, status_filter=None):
    """
    获取商户下所有待拼版的 OrderItem
    按 (product_name, material, thickness) 分组
    
    返回: dict[(product_name, material, thickness), [OrderItem, ...]]
    """
    from apps.orders.models import Order

    if status_filter is None:
        status_filter = ['design_confirmed', 'paid']

    # 只取已提交、状态符合、且未确认拼版的订单
    orders = merchant.orders.filter(
        status__in=status_filter,
        is_submitted=True,
    ).exclude(
        plate_status='confirmed'
    ).prefetch_related('items')

    groups = {}
    for order in orders:
        for item in order.items.all():
            # 必须有有效尺寸
            if not item.length_mm or not item.width_mm:
                continue
            if float(item.length_mm) <= 0 or float(item.width_mm) <= 0:
                continue
            # 已属于某个确认的拼版批次，跳过
            if item.plate_batch and item.plate_batch.status == 'confirmed':
                continue
            # 必须有可拼版的 PDF 文件
            if not item_has_layout_source(item):
                continue
            key = (item.product_name, item.material, item.thickness)
            groups.setdefault(key, []).append(item)

    return groups


def _positive_float(value, default=0):
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


def _positive_int(value, default=1):
    try:
        parsed = int(float(value))
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


def _reasonable_box_size(box_w, box_h, max_plate_dim=1100):
    """红框尺寸必须能落在常规板材范围内。"""
    return 0 < box_w <= max_plate_dim and 0 < box_h <= max_plate_dim


def build_rects_from_items(item_list, spacing_mm=10):
    """
    从 OrderItem 列表构建 rectpack 需要的矩形列表
    如果 quantity > 1，会展开为多个矩形
    
    返回: [{id, width, height, label, original_item, order_sn, customer_phone}, ...]
    """
    rects = []
    for item in item_list:
        user_length = _positive_float(item.length_mm)
        user_width = _positive_float(item.width_mm)
        rect_units = []

        if item.red_box_data:
            try:
                boxes = json.loads(item.red_box_data)
                if isinstance(boxes, list) and len(boxes) > 0:
                    for box_index, rb in enumerate(boxes):
                        rb_w = _positive_float(rb.get('length_mm') or rb.get('width'))
                        rb_h = _positive_float(rb.get('width_mm') or rb.get('height'))
                        if not _reasonable_box_size(rb_w, rb_h):
                            logger.warning(
                                '[拼版] 跳过异常红框 %s %.1f×%.1f，订单 %s',
                                box_index, rb_w, rb_h, item.order.sn,
                            )
                            continue
                        rect_units.append({
                            'box_index': box_index,
                            'length': rb_w,
                            'width': rb_h,
                            'quantity': _positive_int(rb.get('quantity'), 1),
                        })
            except (json.JSONDecodeError, TypeError):
                pass

        if not rect_units:
            rect_units.append({
                'box_index': 0,
                'length': user_length,
                'width': user_width,
                'quantity': _positive_int(item.quantity, 1),
            })

        for unit in rect_units:
            length = unit['length']
            width = unit['width']
            if length <= 0 or width <= 0:
                continue

            # 加上间距后的有效尺寸
            eff_w = length + spacing_mm
            eff_h = width + spacing_mm

            for copy_index in range(unit['quantity']):
                rects.append({
                    'id': f"{item.id}_{unit['box_index']}_{copy_index}",
                    'width': eff_w,
                    'height': eff_h,
                    'orig_width': length,
                    'orig_height': width,
                    'box_index': unit['box_index'],
                    'copy_index': copy_index,
                    'label': f"{item.order.sn}",
                    'original_item': item,
                    'order_sn': item.order.sn,
                    'customer_phone': item.order.customer.phone if item.order.customer else '',
                    'product_display': item.get_product_name_display(),
                })
    return rects


def pack_rects_into_plates(rects, plate_specs=None, algorithm='maxrects'):
    """
    将矩形列表拼到板材上，自动选择最优板材规格。
    如果一张放不下，会生成多张版（多个 bin）。
    
    返回: [
        {
            'spec': {'name': '610×914mm', 'width': 610, 'height': 914},
            'placed': [{'id', 'x', 'y', 'width', 'height', ...}, ...],
            'unplaced': [...],
            'usage_rate': float,
        },
        ...
    ]
    """
    from utils.rectpack import newPacker, PackingMode
    from utils.rectpack.maxrects import MaxRectsBssf
    from utils.rectpack.guillotine import GuillotineBssfSas
    from utils.rectpack.skyline import SkylineMwf

    if not rects:
        return []

    if plate_specs is None:
        plate_specs = PLATE_SPECS

    algo_map = {
        'maxrects': MaxRectsBssf,
        'guillotine': GuillotineBssfSas,
        'skyline': SkylineMwf,
    }
    pack_algo = algo_map.get(algorithm, MaxRectsBssf)

    # 排序：按面积从大到小
    sorted_rects = sorted(rects, key=lambda r: r['width'] * r['height'], reverse=True)

    best_result = None
    best_spec = None
    best_usage = -1

    # 策略1：尝试所有板材规格，选利用率最高且能放下全部的
    for spec in plate_specs:
        packer = newPacker(mode=PackingMode.Offline, pack_algo=pack_algo, rotation=True)
        # 先加一个大版 bin
        packer.add_bin(spec['width'], spec['height'])
        for r in sorted_rects:
            packer.add_rect(r['width'], r['height'], r['id'])
        packer.pack()

        # 统计
        placed = []
        unplaced_ids = set(r['id'] for r in sorted_rects)
        total_area = spec['width'] * spec['height']
        used_area = 0
        num_bins_used = 0

        for abin in packer:
            num_bins_used += 1
            for rect in abin:
                rid = rect.rid
                unplaced_ids.discard(rid)
                orig = next((r for r in sorted_rects if r['id'] == rid), None)
                if orig:
                    placed.append(_make_placed_rect(rect, orig, num_bins_used - 1))
                    used_area += orig['orig_width'] * orig['orig_height']

        usage_rate = round((used_area / (total_area * num_bins_used)) * 100, 2) if num_bins_used > 0 else 0

        if not unplaced_ids:
            # 全部放下了
            if usage_rate > best_usage:
                best_usage = usage_rate
                best_spec = spec
                best_result = {
                    'spec': spec,
                    'placed': placed,
                    'unplaced': [],
                    'usage_rate': usage_rate,
                    'num_bins': num_bins_used,
                }

    if best_result:
        _validate_no_overlap(best_result['placed'], best_result['spec']['width'], best_result['spec']['height'], 'strategy1')
        return [best_result]

    # 策略2：如果单规格单 bin 放不下，尝试多 bin（同规格）
    # 尝试每个规格，用尽可能多的 bin 放下所有矩形
    best_multi = None
    best_multi_bins = float('inf')
    best_multi_usage = -1

    for spec in plate_specs:
        packer = newPacker(mode=PackingMode.Offline, pack_algo=pack_algo, rotation=True)
        # 先加足够多 bin（最多 len(rects) 个，理论上限）
        for _ in range(len(rects)):
            packer.add_bin(spec['width'], spec['height'])
        for r in sorted_rects:
            packer.add_rect(r['width'], r['height'], r['id'])
        packer.pack()

        placed = []
        unplaced_ids = set(r['id'] for r in sorted_rects)
        total_area = spec['width'] * spec['height']
        used_area = 0
        num_bins_used = 0

        for abin in packer:
            if not list(abin):
                continue
            num_bins_used += 1
            for rect in abin:
                rid = rect.rid
                unplaced_ids.discard(rid)
                orig = next((r for r in sorted_rects if r['id'] == rid), None)
                if orig:
                    placed.append(_make_placed_rect(rect, orig, num_bins_used - 1))
                    used_area += orig['orig_width'] * orig['orig_height']

        if not unplaced_ids:
            usage_rate = round((used_area / (total_area * num_bins_used)) * 100, 2) if num_bins_used > 0 else 0
            if num_bins_used < best_multi_bins or (num_bins_used == best_multi_bins and usage_rate > best_multi_usage):
                best_multi_bins = num_bins_used
                best_multi_usage = usage_rate
                # 按 bin_index 分组
                bins = {}
                for p in placed:
                    bins.setdefault(p['bin_index'], []).append(p)
                best_multi = []
                for idx in sorted(bins.keys()):
                    bin_placed = bins[idx]
                    bin_used_area = sum(b['orig_width'] * b['orig_height'] for b in bin_placed)
                    bin_usage = round((bin_used_area / total_area) * 100, 2)
                    _validate_no_overlap(bin_placed, spec['width'], spec['height'], f'strategy2-bin{idx}')
                    best_multi.append({
                        'spec': spec,
                        'placed': bin_placed,
                        'unplaced': [],
                        'usage_rate': bin_usage,
                        'num_bins': 1,
                    })

    if best_multi:
        return best_multi

    # 策略3：实在放不下，返回能放最多的（按单 bin 每个规格尝试）
    best_fallback = None
    best_fallback_count = 0
    for spec in plate_specs:
        packer = newPacker(mode=PackingMode.Offline, pack_algo=pack_algo, rotation=True)
        packer.add_bin(spec['width'], spec['height'])
        for r in sorted_rects:
            packer.add_rect(r['width'], r['height'], r['id'])
        packer.pack()

        placed = []
        unplaced = []
        unplaced_ids = set(r['id'] for r in sorted_rects)
        total_area = spec['width'] * spec['height']
        used_area = 0

        for abin in packer:
            for rect in abin:
                rid = rect.rid
                unplaced_ids.discard(rid)
                orig = next((r for r in sorted_rects if r['id'] == rid), None)
                if orig:
                    placed.append(_make_placed_rect(rect, orig, 0))
                    used_area += orig['orig_width'] * orig['orig_height']

        for r in sorted_rects:
            if r['id'] in unplaced_ids:
                unplaced.append(r)

        count = len(placed)
        usage_rate = round((used_area / total_area) * 100, 2) if total_area > 0 else 0
        if count > best_fallback_count:
            best_fallback_count = count
            _validate_no_overlap(placed, spec['width'], spec['height'], 'strategy3-fallback')
            best_fallback = {
                'spec': spec,
                'placed': placed,
                'unplaced': unplaced,
                'usage_rate': usage_rate,
                'num_bins': 1,
            }

    return [best_fallback] if best_fallback else []


def _layout_sort_key(plates):
    placed_plates = [p for p in plates if p and p.get('placed')]
    if not placed_plates:
        return (10**9, 10**9, 0)
    unplaced_count = sum(len(p.get('unplaced', [])) for p in placed_plates)
    plate_count = len(placed_plates)
    avg_usage = sum(float(p.get('usage_rate') or 0) for p in placed_plates) / plate_count
    return (unplaced_count, plate_count, -avg_usage)


def select_best_plate_layout(rects, plate_specs=None, algorithms=AUTO_LAYOUT_ALGORITHMS):
    """
    三算法择优：优先全部放下，其次版张数少，最后利用率高。

    返回 (plates, algorithm)。plates 内会标记 algorithm，便于记录和排查。
    """
    best_plates = []
    best_algorithm = None
    best_key = None

    for algorithm in algorithms:
        plates = pack_rects_into_plates(rects, plate_specs=plate_specs, algorithm=algorithm)
        if not plates:
            continue
        key = _layout_sort_key(plates)
        if best_key is None or key < best_key:
            best_key = key
            best_plates = plates
            best_algorithm = algorithm

    for plate in best_plates:
        plate['algorithm'] = best_algorithm
    return best_plates, best_algorithm


def _load_customer_preview(rect, scale, temp_dir, use_plate_file=False):
    """
    为单个矩形加载客户文件并生成带版类效果的预览图（按红框裁剪）。
    返回处理后的 PIL Image 或 None
    """
    item = rect.get('original_item')
    if not item:
        return None

    rid = rect.get('id', '')
    if 'box_index' in rect:
        box_index = _positive_int(rect.get('box_index'), 0)
    else:
        _order_item_id, box_index, _copy_index = parse_layout_rect_id(rid)

    file_fields = []
    if use_plate_file and item.plate_file:
        file_fields.append(item.plate_file)
    if item.file:
        file_fields.append(item.file)
    if not use_plate_file and item.plate_file and item.plate_file not in file_fields:
        file_fields.append(item.plate_file)
    if not file_fields:
        return None

    from utils.pdf_processor import _get_pdf_local_path, cleanup_temp_pdf_path
    from utils.plate_pdf import _get_red_box_clip_rect

    rotation = int(rect.get('rotation', 0) or 0)
    target_w = rect['orig_width'] * scale
    target_h = rect['orig_height'] * scale
    if rotation in (90, 270):
        target_w, target_h = target_h, target_w

    for file_field in file_fields:
        rel_name = file_field.name
        file_path = _get_pdf_local_path(rel_name)
        if not file_path:
            continue

        try:
            doc = fitz.open(file_path)
            if len(doc) == 0:
                doc.close()
                continue
            page = doc[0]
            clip_rect = _get_red_box_clip_rect(item, box_index)

            render_dpi = min(300, max(150, int(max(target_w, target_h) / 2)))
            zoom = render_dpi / 72
            mat = fitz.Matrix(zoom, zoom)
            if clip_rect is not None:
                pix = page.get_pixmap(matrix=mat, clip=clip_rect)
            else:
                pix = page.get_pixmap(matrix=mat)
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            doc.close()

            if rotation:
                img = img.rotate(-rotation, expand=True)

            if abs(img.width - target_w) > 2 or abs(img.height - target_h) > 2:
                img = img.resize((max(1, int(target_w)), max(1, int(target_h))), Image.LANCZOS)

            from utils.plate_preview_effects import apply_plate_effect, get_effect_type
            effect_type = get_effect_type(item.product_name, getattr(item, 'plate_type', None))
            img = apply_plate_effect(img, effect_type)
            return img
        except Exception as e:
            logger.warning('[generate_plate_image] 加载预览失败 %s (%s): %s', rect.get('order_sn'), rel_name, e)
        finally:
            cleanup_temp_pdf_path(file_path, rel_name)

    return None


def generate_plate_image(plate_result, output_filename=None, dpi=150, use_plate_file=False):
    """
    生成拼版效果图（Pillow）
    改进版：每个矩形位置直接嵌入客户文件的实际内容，并根据版类应用视觉效果

    参数:
        plate_result: pack_rects_into_plates 返回的单个 plate dict
        output_filename: 输出文件名（不含路径），如 'plate_xxx.png'
        dpi: 输出分辨率
        use_plate_file: 是否优先使用制版文件

    返回:
        (image_path_relative, image_url) 或 (None, None)
    """
    spec = plate_result['spec']
    placed = plate_result['placed']
    usage_rate = plate_result.get('usage_rate', 0)

    pw = spec['width']
    ph = spec['height']

    # 画布尺寸：固定宽度 1600px，高度按比例（提高分辨率让细节更清晰）
    CANVAS_W = 1600
    scale = CANVAS_W / pw
    CANVAS_H = int(ph * scale)

    # 创建画布（浅灰色，模拟金属板材）
    img = Image.new('RGB', (CANVAS_W, CANVAS_H), (235, 235, 235))
    draw = ImageDraw.Draw(img)

    # 画板材外框 + 裁切标记（四角小L形）
    draw.rectangle([0, 0, CANVAS_W - 1, CANVAS_H - 1], outline=(60, 60, 60), width=2)
    mark_len = int(5 * scale)  # 5mm裁切标记
    draw.line([(0, 0), (mark_len, 0)], fill=(60, 60, 60), width=1)
    draw.line([(0, 0), (0, mark_len)], fill=(60, 60, 60), width=1)
    draw.line([(CANVAS_W - 1, 0), (CANVAS_W - 1 - mark_len, 0)], fill=(60, 60, 60), width=1)
    draw.line([(CANVAS_W - 1, 0), (CANVAS_W - 1, mark_len)], fill=(60, 60, 60), width=1)
    draw.line([(0, CANVAS_H - 1), (mark_len, CANVAS_H - 1)], fill=(60, 60, 60), width=1)
    draw.line([(0, CANVAS_H - 1), (0, CANVAS_H - 1 - mark_len)], fill=(60, 60, 60), width=1)
    draw.line([(CANVAS_W - 1, CANVAS_H - 1), (CANVAS_W - 1 - mark_len, CANVAS_H - 1)], fill=(60, 60, 60), width=1)
    draw.line([(CANVAS_W - 1, CANVAS_H - 1), (CANVAS_W - 1, CANVAS_H - 1 - mark_len)], fill=(60, 60, 60), width=1)

    # 字体
    font_paths = [
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "C:/Windows/Fonts/ARIALUNI.ttf",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/SimsunExtG.ttf",
        "arial.ttf",
    ]
    font_path = None
    for fp in font_paths:
        if os.path.exists(fp):
            font_path = fp
            break
    try:
        if font_path:
            font_small = ImageFont.truetype(font_path, 12)
            font_large = ImageFont.truetype(font_path, 18)
        else:
            raise Exception("No font found")
    except Exception:
        font_small = ImageFont.load_default()
        font_large = ImageFont.load_default()

    # 为每个订单分配颜色（用于文字标注背景）
    order_colors = {}
    color_pool = [
        (255, 100, 100), (100, 180, 255), (100, 220, 100), (255, 180, 60),
        (200, 100, 255), (60, 200, 200), (255, 120, 200), (180, 180, 60),
    ]
    random.shuffle(color_pool)
    color_idx = 0

    def get_order_color(order_sn):
        nonlocal color_idx
        if order_sn not in order_colors:
            order_colors[order_sn] = color_pool[color_idx % len(color_pool)]
            color_idx += 1
        return order_colors[order_sn]

    # 画每个矩形：先画内容图，再画边框和标注
    for rect in placed:
        rx = rect['x'] * scale
        ry = rect['y'] * scale
        rw = rect['orig_width'] * scale
        rh = rect['orig_height'] * scale

        # 尝试嵌入客户文件的实际内容（带版类效果）
        preview_img = _load_customer_preview(rect, scale, None, use_plate_file=use_plate_file)
        if preview_img:
            # 贴入处理后的预览图
            paste_x = int(rx)
            paste_y = int(ry)
            paste_w = min(int(rw), CANVAS_W - paste_x)
            paste_h = min(int(rh), CANVAS_H - paste_y)
            if paste_w > 0 and paste_h > 0:
                # 确保尺寸匹配
                if preview_img.width != paste_w or preview_img.height != paste_h:
                    preview_img = preview_img.resize((paste_w, paste_h), Image.LANCZOS)
                img.paste(preview_img, (paste_x, paste_y))
        else:
            # 无文件时回退到彩色色块
            color = get_order_color(rect['order_sn'])
            draw.rectangle([rx, ry, rx + rw, ry + rh], fill=color, outline=(50, 50, 50), width=1)

        # 始终画边框（让边界清晰）
        draw.rectangle([rx, ry, rx + rw, ry + rh], outline=(40, 40, 40), width=1)

        # 标注文字（半透明背景条上）
        label = rect['order_sn']
        info = f"{rect['orig_width']:.0f}×{rect['orig_height']:.0f}"

        if rw > 50 and rh > 30:
            # 顶部订单号标签
            try:
                bbox = draw.textbbox((0, 0), label, font=font_small)
                tw = bbox[2] - bbox[0] + 6
                th = bbox[3] - bbox[1] + 4
            except Exception:
                tw, th = len(label) * 7 + 6, 16

            # 左上角：订单号（白底黑字）
            draw.rectangle([rx + 1, ry + 1, rx + tw, ry + th], fill=(255, 255, 255, 200))
            draw.text((rx + 3, ry + 2), label, fill=(20, 20, 20), font=font_small)

            # 右下角：尺寸
            if rw > 80 and rh > 40:
                try:
                    bbox2 = draw.textbbox((0, 0), info, font=font_small)
                    tw2 = bbox2[2] - bbox2[0] + 6
                    th2 = bbox2[3] - bbox2[1] + 4
                except Exception:
                    tw2, th2 = len(info) * 7 + 6, 16
                draw.rectangle([rx + rw - tw2 - 1, ry + rh - th2 - 1, rx + rw - 1, ry + rh - 1],
                               fill=(255, 255, 255, 180))
                draw.text((rx + rw - tw2 + 2, ry + rh - th2 + 1), info, fill=(60, 60, 60), font=font_small)

    # 标题栏
    title_h = 40
    title_img = Image.new('RGB', (CANVAS_W, title_h), (30, 30, 30))
    title_draw = ImageDraw.Draw(title_img)
    # 获取版类信息（如果所有矩形同版类）
    effect_labels = set()
    for rect in placed:
        item = rect.get('original_item')
        if item:
            from utils.plate_preview_effects import get_effect_name
            effect_labels.add(get_effect_name(item.product_name, getattr(item, 'plate_type', None)))
    effect_str = f" | 版类效果: {', '.join(effect_labels)}" if effect_labels else ""
    title_text = f"拼版图  {spec['name']}  |  利用率: {usage_rate:.1f}%  |  共 {len(placed)} 件{effect_str}"
    title_draw.text((12, 10), title_text, fill=(255, 255, 255), font=font_large)

    # 合并
    final_img = Image.new('RGB', (CANVAS_W, title_h + CANVAS_H), (30, 30, 30))
    final_img.paste(title_img, (0, 0))
    final_img.paste(img, (0, title_h))

    # 保存
    if output_filename is None:
        import uuid
        output_filename = f"batch_{uuid.uuid4().hex[:12]}.png"

    rel_path = f"plate_layouts/{output_filename}"
    abs_path = os.path.join(settings.MEDIA_ROOT, rel_path)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    final_img.save(abs_path, "PNG")

    try:
        if default_storage.exists(rel_path):
            default_storage.delete(rel_path)
        with open(abs_path, 'rb') as f:
            default_storage.save(rel_path, ContentFile(f.read()))
    except Exception:
        pass

    url = default_storage.url(rel_path) if hasattr(default_storage, 'url') else f"{settings.MEDIA_URL}{rel_path}"
    return rel_path, url


def batch_is_manual_layout(batch):
    """是否为线下手动拼版批次（非系统自动排版）。"""
    if not batch or not batch.layout_data:
        return False
    try:
        data = json.loads(batch.layout_data)
        return data.get('source') == 'manual'
    except (json.JSONDecodeError, TypeError):
        return False


def create_manual_plate_batch_shell(merchant, item_list, designer=None, note=''):
    """
    创建手动拼版批次壳：仅关联订单项，不运行自动拼版算法。
    设计师在线下完成拼版后，在批次详情页上传 production PDF。
    """
    from apps.orders.models import PlateBatch, PlateBatchItem

    items = list(item_list)
    if not items:
        return None

    first = items[0]
    layout_data = {
        'source': 'manual',
        'placed_count': len(items),
        'plate_spec_name': '手动拼版',
    }
    batch = PlateBatch.objects.create(
        merchant=merchant,
        product_name=first.product_name,
        material=first.material,
        thickness=first.thickness,
        plate_spec_name='手动拼版',
        plate_width=0,
        plate_height=0,
        layout_data=json.dumps(layout_data, ensure_ascii=False),
        usage_rate=None,
        status='auto_generated',
        designer=designer,
        designer_note=note or '线下手动拼版，待上传生产 PDF',
    )

    for item in items:
        PlateBatchItem.objects.create(
            plate_batch=batch,
            order=item.order,
            order_item=item,
            x=0,
            y=0,
            width=float(item.length_mm or 0),
            height=float(item.width_mm or 0),
            rotation=0,
        )
        item.plate_batch = batch
        item.save(update_fields=['plate_batch'])

    return batch


def save_manual_production_pdf(batch, uploaded_file, user=None, note='', confirm_batch=True):
    """
    保存手动上传的拼版生产 PDF。
    confirm_batch=True 且批次待确认时，自动将批次与关联订单标记为已确认拼版。
    返回受影响的 Order 集合。
    """
    ext = os.path.splitext(uploaded_file.name)[1].lower()
    if ext != '.pdf':
        raise ValueError('仅支持 PDF 格式文件')

    filename = f"plate_layouts/{batch.id.hex}_manual.pdf"
    path = default_storage.save(filename, uploaded_file)

    batch.production_pdf = path
    if note:
        batch.designer_note = note
    if user:
        batch.designer = user

    affected_orders = set()
    should_confirm = confirm_batch and batch.status == 'auto_generated'
    if should_confirm:
        batch.status = 'confirmed'

    batch.save()

    if should_confirm:
        for bi in batch.items.select_related('order_item__order').all():
            order = bi.order_item.order
            order.plate_status = 'confirmed'
            order.save(update_fields=['plate_status'])
            affected_orders.add(order)

    return affected_orders


def dispatch_plate_batch_to_factory(batch, factory, operator, production_cycle=24):
    """
    将拼版批次关联订单下发到指定工厂，批次进入「生产中」。
    返回 (已下发订单列表, 跳过的订单列表)。
    """
    from django.utils import timezone
    from utils.order_factory import apply_factory_to_order

    cycle = int(production_cycle or 24)
    now = timezone.now()
    dispatched = []
    skipped = []
    seen_order_ids = set()

    for bi in batch.items.select_related('order_item__order').all():
        order = bi.order_item.order
        if order.id in seen_order_ids:
            continue
        seen_order_ids.add(order.id)

        if order.plate_status != 'confirmed':
            order.plate_status = 'confirmed'
            order.save(update_fields=['plate_status'])

        if order.status == 'in_production':
            if order.factory_id == factory.id:
                dispatched.append(order)
            else:
                skipped.append(order)
            continue

        if order.status not in ('paid', 'design_confirmed'):
            skipped.append(order)
            continue

        order.production_cycle = cycle
        order.factory_notified_at = now
        apply_factory_to_order(order, factory, save=False)
        order.save(update_fields=[
            'production_cycle', 'factory_notified_at', 'factory',
            'delivery_factory', 'delivery_fee', 'total_amount', 'updated_at',
        ])
        order.transition_status(
            'in_production',
            operator=operator,
            remark=f'拼版批次 {batch.id.hex[:8]} 下发至{factory.name}',
        )
        dispatched.append(order)

    batch.status = 'in_production'
    batch.factory = factory
    batch.save(update_fields=['status', 'factory', 'updated_at'])
    return dispatched, skipped


def persist_plate_batch(merchant, product_name, material, thickness, plate, algorithm='maxrects', use_plate_file=False):
    """
    将 pack_rects_into_plates 的单张版结果写入 PlateBatch / PlateBatchItem。
    返回 PlateBatch 实例。
    """
    spec = plate['spec']
    placed = plate['placed']
    if not placed:
        return None

    layout_data = {
        'plate_width': spec['width'],
        'plate_height': spec['height'],
        'plate_spec_name': spec['name'],
        'placed_count': len(placed),
        'usage_rate': plate.get('usage_rate', 0),
        'algorithm': algorithm,
        'rectangles': _layout_rectangles_from_placed(placed),
    }

    _validate_no_overlap(placed, spec['width'], spec['height'], f'persist-{product_name}')

    import uuid
    img_filename = f"batch_{uuid.uuid4().hex[:12]}.png"
    img_rel_path, _img_url = generate_plate_image(plate, output_filename=img_filename, use_plate_file=use_plate_file)

    batch = PlateBatch.objects.create(
        merchant=merchant,
        product_name=product_name,
        material=material,
        thickness=thickness,
        plate_spec_name=spec['name'],
        plate_width=spec['width'],
        plate_height=spec['height'],
        layout_data=json.dumps(layout_data, ensure_ascii=False),
        usage_rate=plate.get('usage_rate', 0),
        status='auto_generated',
    )

    affected_orders = set()
    for r in placed:
        item = r['original_item']
        PlateBatchItem.objects.create(
            plate_batch=batch,
            order=item.order,
            order_item=item,
            x=r['x'],
            y=r['y'],
            width=r['orig_width'],
            height=r['orig_height'],
            rotation=r.get('rotation', 0),
        )
        item.plate_batch = batch
        item.save(update_fields=['plate_batch'])
        affected_orders.add(item.order)

    if img_rel_path:
        abs_path = os.path.join(settings.MEDIA_ROOT, img_rel_path)
        if os.path.exists(abs_path):
            with open(abs_path, 'rb') as f:
                batch.layout_image.save(img_filename, ContentFile(f.read()), save=True)
        elif default_storage.exists(img_rel_path):
            with default_storage.open(img_rel_path, 'rb') as f:
                batch.layout_image.save(img_filename, ContentFile(f.read()), save=True)

    from utils.plate_pdf import generate_plate_production_pdf
    pdf_filename = f"batch_{uuid.uuid4().hex[:12]}_production.pdf"
    pdf_rel_path, _pdf_url = generate_plate_production_pdf(
        batch, output_filename=pdf_filename, use_plate_file=use_plate_file,
    )
    if pdf_rel_path:
        if default_storage.exists(pdf_rel_path):
            with default_storage.open(pdf_rel_path, 'rb') as f:
                batch.production_pdf.save(pdf_filename, ContentFile(f.read()), save=True)

    try:
        from utils.order_preview import ensure_batch_item_previews
        ensure_batch_item_previews(batch, dpi=150)
    except Exception:
        logger.exception('[persist_plate_batch] 工厂预览图生成失败 batch=%s', batch.id.hex[:8])

    for order in affected_orders:
        order.plate_status = 'auto_generated'
        order.save(update_fields=['plate_status'])

    return batch


def regenerate_plate_batch_files(batch, layout_data=None, use_plate_file=True):
    """
    重新生成拼版批次的生产 PDF 与效果图，并写回 FileField。
    layout_data: 可选 dict；默认从 batch.layout_data 解析。
    返回 (pdf_ok, image_ok)
    """
    import uuid as _uuid
    from utils.plate_pdf import generate_plate_production_pdf

    if layout_data is None:
        layout_data = {}
        if batch.layout_data:
            try:
                layout_data = json.loads(batch.layout_data)
            except Exception:
                pass

    pdf_ok = False
    img_ok = False

    pdf_filename = f"batch_{batch.id.hex[:12]}_{_uuid.uuid4().hex[:8]}_production.pdf"
    pdf_rel_path, _ = generate_plate_production_pdf(
        batch, output_filename=pdf_filename, use_plate_file=use_plate_file,
    )
    if pdf_rel_path and default_storage.exists(pdf_rel_path):
        with default_storage.open(pdf_rel_path, 'rb') as f:
            batch.production_pdf.save(pdf_filename, ContentFile(f.read()), save=True)
        pdf_ok = True

    plate_result = {
        'spec': {
            'width': batch.plate_width,
            'height': batch.plate_height,
            'name': batch.plate_spec_name,
        },
        'placed': [],
        'usage_rate': batch.usage_rate or 0,
    }
    order_item_map = {
        str(bi.order_item_id): bi.order_item
        for bi in batch.items.select_related('order_item').all()
    }
    for rect in layout_data.get('rectangles', []):
        rid = rect.get('id', '')
        order_item_id, parsed_box_index, parsed_copy_index = parse_layout_rect_id(rid)
        item = order_item_map.get(order_item_id) or order_item_map.get(order_item_id.lower())
        plate_result['placed'].append({
            'id': rid,
            'x': rect.get('x', 0),
            'y': rect.get('y', 0),
            'orig_width': rect.get('width', 0),
            'orig_height': rect.get('height', 0),
            'rotation': rect.get('rotation', 0),
            'box_index': rect.get('box_index', parsed_box_index),
            'copy_index': rect.get('copy_index', parsed_copy_index),
            'label': rect.get('label', ''),
            'order_sn': rect.get('order_sn', ''),
            'customer_phone': rect.get('customer_phone', ''),
            'original_item': item,
        })

    img_filename = f"batch_{batch.id.hex[:12]}_{_uuid.uuid4().hex[:8]}.png"
    img_rel_path, _ = generate_plate_image(
        plate_result, output_filename=img_filename, dpi=300, use_plate_file=use_plate_file,
    )
    if img_rel_path:
        abs_path = os.path.join(settings.MEDIA_ROOT, img_rel_path)
        if os.path.exists(abs_path):
            with open(abs_path, 'rb') as f:
                batch.layout_image.save(img_filename, ContentFile(f.read()), save=True)
            img_ok = True
        elif default_storage.exists(img_rel_path):
            with default_storage.open(img_rel_path, 'rb') as f:
                batch.layout_image.save(img_filename, ContentFile(f.read()), save=True)
            img_ok = True

    if pdf_ok or img_ok:
        from utils.order_preview import ensure_batch_item_previews
        try:
            ensure_batch_item_previews(batch, dpi=150)
        except Exception:
            logger.exception('[regenerate_plate_batch_files] 工厂预览图生成失败 batch=%s', batch.id.hex[:8])

    return pdf_ok, img_ok


def auto_generate_plate_batches(merchant, algorithm='auto', dry_run=False):
    """
    为商户自动跨订单拼版
    
    参数:
        merchant: Merchant 实例
        algorithm: 拼版算法
        dry_run: True 时不保存数据库，只返回结果
    
    返回:
        [{
            'batch': PlateBatch 实例（或 dict）,
            'items': [PlateBatchItem, ...],
            'image_url': str,
        }, ...]
    """
    groups = get_items_for_plate_batching(merchant)
    if not groups:
        return []

    results = []

    for (product_name, material, thickness), item_list in groups.items():
        if not item_list:
            continue

        # 确定间距（同组同材质同厚度）
        spacing = get_spacing_mm(thickness, thickness, material, material)

        rects = build_rects_from_items(item_list, spacing_mm=spacing)
        if not rects:
            continue

        if algorithm in ('auto', 'best', ''):
            plates, selected_algorithm = select_best_plate_layout(rects)
        else:
            plates = pack_rects_into_plates(rects, algorithm=algorithm)
            selected_algorithm = algorithm
        if not plates:
            continue

        for plate_idx, plate in enumerate(plates):
            spec = plate['spec']
            placed = plate['placed']
            unplaced = plate.get('unplaced', [])

            if not placed:
                continue

            if dry_run:
                layout_data = {
                    'plate_width': spec['width'],
                    'plate_height': spec['height'],
                    'plate_spec_name': spec['name'],
                    'placed_count': len(placed),
                    'usage_rate': plate.get('usage_rate', 0),
                    'algorithm': selected_algorithm,
                    'rectangles': _layout_rectangles_from_placed(placed),
                }
                import uuid
                img_filename = f"batch_{uuid.uuid4().hex[:12]}.png"
                img_rel_path, img_url = generate_plate_image(plate, output_filename=img_filename, use_plate_file=True)
                results.append({
                    'batch': {
                        'product_name': product_name,
                        'material': material,
                        'thickness': thickness,
                        'plate_spec_name': spec['name'],
                        'plate_width': spec['width'],
                        'plate_height': spec['height'],
                        'usage_rate': plate.get('usage_rate', 0),
                        'status': 'auto_generated',
                        'layout_data': layout_data,
                        'algorithm': selected_algorithm,
                    },
                    'items': placed,
                    'image_url': img_url,
                    'image_path': img_rel_path,
                })
                continue

            batch = persist_plate_batch(
                merchant, product_name, material, thickness, plate,
                algorithm=selected_algorithm, use_plate_file=True,
            )
            batch_items = list(batch.items.all()) if batch else []

            results.append({
                'batch': batch,
                'items': batch_items,
                'image_url': batch.layout_image.url if batch and batch.layout_image else '',
            })

    return results


def get_scaled_layout_for_display(batch, canvas_width=1100, canvas_height=720):
    """
    将 PlateBatch 的布局数据转换为前端画布可用的缩放后坐标
    
    返回:
        {
            'plate_width': float,
            'plate_height': float,
            'scaled_plate_width': float,
            'scaled_plate_height': float,
            'scale': float,
            'rectangles': [{id, x, y, width, height, label, order_sn, customer_phone}, ...]
        }
    """
    pw = float(batch.plate_width)
    ph = float(batch.plate_height)

    scale_w = canvas_width / pw
    scale_h = canvas_height / ph
    scale = min(scale_w, scale_h)

    scaled_pw = round(pw * scale, 1)
    scaled_ph = round(ph * scale, 1)

    rects = []
    layout_data = {}
    if batch.layout_data:
        try:
            layout_data = json.loads(batch.layout_data)
        except Exception:
            pass

    for rect in layout_data.get('rectangles', []):
        rects.append({
            'id': rect.get('id', ''),
            'x': round(float(rect.get('x', 0)) * scale, 1),
            'y': round(float(rect.get('y', 0)) * scale, 1),
            'width': round(float(rect.get('width', 0)) * scale, 1),
            'height': round(float(rect.get('height', 0)) * scale, 1),
            'rotation': int(rect.get('rotation', 0)),
            'label': rect.get('label', ''),
            'order_sn': rect.get('order_sn', ''),
            'customer_phone': rect.get('customer_phone', ''),
        })

    return {
        'plate_width': pw,
        'plate_height': ph,
        'scaled_plate_width': scaled_pw,
        'scaled_plate_height': scaled_ph,
        'scale': scale,
        'rectangles': rects,
    }
