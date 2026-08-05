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
