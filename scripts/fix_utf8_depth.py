# -*- coding: utf-8 -*-
"""Rewrite files with \\u escapes only (ASCII-safe for git on Windows)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

depth_content = r'''"""\u677f\u6750\u539a\u5ea6\u5bf9\u5e94\u7684\u6807\u51c6\u6df1\u5ea6\u8303\u56f4\uff08\u8150\u8680\u7248\uff09"""

DEPTH_BY_THICKNESS = {
    '1.5': '0.6mm\uFF5E0.8mm',
    '2.0': '0.8mm\uFF5E1.0mm',
    '3.0': '1.2mm\uFF5E1.4mm',
}

THICKNESS_TOLERANCE = 0.05


def _match_thickness_key(thickness):
    try:
        t = float(thickness)
    except (TypeError, ValueError):
        return None
    for key in DEPTH_BY_THICKNESS:
        if abs(t - float(key)) < THICKNESS_TOLERANCE:
            return key
    return None


def get_depth_range_for_thickness(thickness):
    key = _match_thickness_key(thickness)
    if not key:
        return ''
    return DEPTH_BY_THICKNESS[key]


def format_standard_depth(thickness):
    range_label = get_depth_range_for_thickness(thickness)
    if not range_label:
        return '\u5e38\u89c4\u6df1\u5ea6'
    return f'\u5e38\u89c4\u6df1\u5ea6\uff08{range_label}\uff09'


def format_custom_depth(note):
    return f'\u81ea\u5b9a\u4e49\u6df1\u5ea6\uff1a{note or ""}'
'''

catalog_content = r'''"""Build product spec catalog for customer order pages."""

from apps.products.models import ProductSpec
from utils.pricing_tiers import (
    get_customer_price,
    get_product_category,
    is_hidden_order_product,
)

ETCHING_CATEGORY = '\u8150\u8680\u7248'
CARVING_CATEGORY = '\u96d5\u523b\u7248'
RESIN_CATEGORY = '\u6811\u8102\u7248'
FILM_CATEGORY = '\u83f2\u6797'
CATEGORY_ORDER = [ETCHING_CATEGORY, CARVING_CATEGORY, RESIN_CATEGORY, FILM_CATEGORY]


def build_order_spec_data(profile):
    """Build order spec tree: category -> product -> material -> thickness."""
    specs = ProductSpec.objects.filter(
        is_platform_preset=True, is_active=True,
    ).order_by('product_name', 'material', 'thickness')

    spec_data = {}
    for s in specs:
        if is_hidden_order_product(s.product_name):
            continue
        category = get_product_category(s.product_name)
        if category == ETCHING_CATEGORY and s.material != 'magnesium':
            continue
        if category not in spec_data:
            spec_data[category] = {'label': category, 'products': {}}
        prod_key = s.product_name
        if prod_key not in spec_data[category]['products']:
            spec_data[category]['products'][prod_key] = {
                'label': s.get_product_name_display(),
                'materials': {},
            }
        mat_key = s.material
        if mat_key not in spec_data[category]['products'][prod_key]['materials']:
            spec_data[category]['products'][prod_key]['materials'][mat_key] = {
                'label': s.get_material_display(),
                'thicknesses': [],
            }
        price = str(get_customer_price(profile, s.product_name, s.material, s.thickness))
        spec_data[category]['products'][prod_key]['materials'][mat_key]['thicknesses'].append({
            'value': s.thickness,
            'label': s.get_thickness_display(),
            'price': price,
        })

    ordered = {}
    for key in CATEGORY_ORDER:
        if key in spec_data:
            ordered[key] = spec_data.pop(key)
    ordered.update(spec_data)
    return ordered
'''

(ROOT / 'utils' / 'depth_standards.py').write_text(depth_content, encoding='ascii')
(ROOT / 'utils' / 'order_spec_catalog.py').write_text(catalog_content, encoding='ascii')
print('written ascii-safe files OK')
