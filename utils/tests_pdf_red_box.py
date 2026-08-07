"""Unit tests for PDF red box recognition filters."""
from django.test import TestCase

from utils.pdf_red_box import (
    MAX_RESULT_BOXES,
    _apply_red_color_filter,
    _filter_container_boxes,
    _rect_inside,
    extract_quantity_from_text,
    filter_instruction_label_boxes,
    is_instruction_label_box,
)


def _box(x, y, w, h, is_red=False):
    area = w * h
    return {
        'x': x, 'y': y, 'width': w, 'height': h,
        'area': area,
        'length_mm': w, 'width_mm': h,
        'is_red': is_red,
        'page': 0,
    }


class RectInsideTest(TestCase):
    def test_inner_fully_inside_outer(self):
        outer = _box(0, 0, 500, 500)
        inner = _box(50, 50, 80, 60)
        self.assertTrue(_rect_inside(inner, outer))

    def test_inner_partially_outside(self):
        outer = _box(0, 0, 200, 200)
        inner = _box(150, 150, 80, 80)
        self.assertFalse(_rect_inside(inner, outer))


class ContainerFilterTest(TestCase):
    def test_removes_outer_when_two_or_more_inner_boxes(self):
        """大框套 8 小框：应剔除外包，保留内部制版框。"""
        outer = _box(10, 10, 500, 400, is_red=True)
        inners = [
            _box(30 + i * 110, 40, 90, 70, is_red=True)
            for i in range(8)
        ]
        rects = [outer] + inners
        result = _filter_container_boxes(rects)
        self.assertEqual(len(result), 8)
        self.assertTrue(all(r['width'] < 100 for r in result))

    def test_keeps_outer_when_only_one_inner(self):
        """单内框不触发容器剔除，避免误删正常单框 PDF。"""
        outer = _box(0, 0, 300, 200)
        inner = _box(20, 20, 100, 80)
        result = _filter_container_boxes([outer, inner])
        self.assertEqual(len(result), 2)

    def test_single_box_unchanged(self):
        result = _filter_container_boxes([_box(0, 0, 120, 80)])
        self.assertEqual(len(result), 1)


class RedColorFilterTest(TestCase):
    def test_keeps_non_red_boxes_inside_red_container(self):
        outer = _box(0, 0, 500, 400, is_red=True)
        inner = _box(50, 50, 90, 70, is_red=False)
        result = _apply_red_color_filter([outer, inner])
        self.assertEqual(len(result), 2)
        self.assertIn(inner, result)

    def test_drops_non_red_decorative_outside_red(self):
        red = _box(0, 0, 120, 80, is_red=True)
        black_deco = _box(300, 300, 50, 50, is_red=False)
        result = _apply_red_color_filter([red, black_deco])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0], red)


class RedBoxCapTest(TestCase):
    def test_max_result_boxes_is_30(self):
        self.assertEqual(MAX_RESULT_BOXES, 30)


class QuantityExtractTest(TestCase):
    def test_extract_block_quantity(self):
        self.assertEqual(extract_quantity_from_text('烫板 3块 送小彭'), 3)

    def test_extract_default_one(self):
        self.assertEqual(extract_quantity_from_text('无数量标注'), 1)


class InstructionLabelFilterTest(TestCase):
    def test_drops_gold_spec_label_bar(self):
        label = {
            'length_mm': 53.85,
            'width_mm': 7.45,
            'inner_text': '烫金版2块2.0',
            'quantity': 1,
        }
        art = {
            'length_mm': 80.0,
            'width_mm': 50.0,
            'inner_text': '花语星耀',
            'quantity': 1,
        }
        self.assertTrue(is_instruction_label_box(label))
        self.assertFalse(is_instruction_label_box(art))
        kept = filter_instruction_label_boxes([label, art])
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]['inner_text'], '花语星耀')

    def test_keeps_normal_thin_plate_without_spec_text(self):
        # 细长但无说明文案：不按标签剔除（避免误伤真版）
        plate = {
            'length_mm': 90.0,
            'width_mm': 10.0,
            'inner_text': '',
            'quantity': 1,
        }
        self.assertFalse(is_instruction_label_box(plate))


# ---------------------------------------------------------------------------
# 真实尺寸回归测试（2026-08-07）
# 背景：生产投诉「实际 98.147x40.652mm 的框被识别成别的尺寸」。
# 排查结论：图像法像素测量存在系统性偏差（pad 内缩 + 膨胀外扩），
# 修复方案为「图像法定位 + 矢量坐标定尺寸」融合。
# 以下测试用 fitz 现场生成已知尺寸的 PDF，防止该问题回归。
# ---------------------------------------------------------------------------

import os
import tempfile

import fitz

from utils.pdf_red_box import smart_extract_boxes

PT_TO_MM = 25.4 / 72.0


def _mm(pt):
    return round(pt * PT_TO_MM, 1)


def _make_pdf_with_stroke_rect(width_pt, height_pt, color):
    """生成单页 PDF，内含一个已知尺寸的描边矩形，返回临时文件路径。"""
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    rect = fitz.Rect(100, 100, 100 + width_pt, 100 + height_pt)
    page.draw_rect(rect, color=color, fill=None, width=1)
    fd, path = tempfile.mkstemp(suffix='.pdf')
    os.close(fd)
    doc.save(path)
    doc.close()
    return path


def _make_pdf_with_raster_rect(width_pt, height_pt, color, dpi=150):
    """生成只含栅格图像（无任何矢量绘图）的红框 PDF，模拟扫描件。"""
    src = fitz.open()
    page = src.new_page(width=595, height=842)
    rect = fitz.Rect(100, 100, 100 + width_pt, 100 + height_pt)
    page.draw_rect(rect, color=color, fill=None, width=2)
    pix = page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), alpha=False)
    png_bytes = pix.tobytes('png')
    src.close()

    doc = fitz.open()
    out_page = doc.new_page(width=595, height=842)
    out_page.insert_image(out_page.rect, stream=png_bytes)
    fd, path = tempfile.mkstemp(suffix='.pdf')
    os.close(fd)
    doc.save(path)
    doc.close()
    return path


class PreciseDimensionTest(TestCase):
    """图像法定位 + 矢量定尺寸：矢量红框必须给出精确毫米尺寸。"""

    def tearDown(self):
        path = getattr(self, '_pdf_path', None)
        if path and os.path.exists(path):
            os.unlink(path)

    def test_single_red_rect_exact_mm(self):
        # 300x400pt = 105.8x141.1mm（对应 test_red_box.pdf 案例）
        self._pdf_path = _make_pdf_with_stroke_rect(300, 400, (1, 0, 0))
        boxes = smart_extract_boxes(self._pdf_path)
        self.assertEqual(len(boxes), 1)
        self.assertAlmostEqual(boxes[0]['length_mm'], _mm(300), delta=0.15)
        self.assertAlmostEqual(boxes[0]['width_mm'], _mm(400), delta=0.15)

    def test_magenta_rect_exact_mm(self):
        # 278.2x115.2pt = 98.1x40.7mm（对应「贵华祥」品红框投诉案例）
        magenta = (0.926, 0.0, 0.548)
        self._pdf_path = _make_pdf_with_stroke_rect(278.2, 115.2, magenta)
        boxes = smart_extract_boxes(self._pdf_path)
        self.assertEqual(len(boxes), 1)
        self.assertAlmostEqual(boxes[0]['length_mm'], _mm(278.2), delta=0.15)
        self.assertAlmostEqual(boxes[0]['width_mm'], _mm(115.2), delta=0.15)

    def test_raster_only_rect_within_tolerance(self):
        # 纯栅格红框（扫描件，矢量层无矩形）：像素兜底，允许小误差但不得有
        # 修复前 pad=10 导致的 -1.2mm 级以上系统偏差
        self._pdf_path = _make_pdf_with_raster_rect(300, 400, (1, 0, 0))
        boxes = smart_extract_boxes(self._pdf_path)
        self.assertEqual(len(boxes), 1)
        self.assertAlmostEqual(boxes[0]['length_mm'], _mm(300), delta=1.0)
        self.assertAlmostEqual(boxes[0]['width_mm'], _mm(400), delta=1.0)

    def test_image_box_calibrated_by_vector(self):
        # 融合验证：图像法先定位到框，最终尺寸必须等于矢量精确值而非像素值
        from utils.pdf_red_box import find_red_boxes_by_image, find_colored_rectangles
        self._pdf_path = _make_pdf_with_stroke_rect(200, 120, (1, 0, 0))
        img_boxes = find_red_boxes_by_image(self._pdf_path)
        vec_boxes = find_colored_rectangles(self._pdf_path)
        self.assertEqual(len(vec_boxes), 1)
        vec_w = vec_boxes[0]['width']
        # 图像法像素尺寸与矢量尺寸允许有差，但最终结果必须取矢量值
        final = smart_extract_boxes(self._pdf_path)
        self.assertEqual(len(final), 1)
        self.assertAlmostEqual(final[0]['length_mm'], _mm(vec_w), delta=0.15)

