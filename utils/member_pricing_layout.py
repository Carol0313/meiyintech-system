"""商户客户报价单 UI 结构（按业务规则分组，非数据库行展开）。"""

import json
from decimal import Decimal, InvalidOperation

from utils.pricing_tiers import (
    ETCHING_PRODUCTS,
    ETCHING_MATERIAL,
    TIER_PRICES,
    CARVING_PRICE_TABLE,
    get_etching_price,
    get_carving_price,
    merchant_allows_platform_price_reference,
)
from utils.product_labels import get_product_display_name

ETCHING_THICKNESSES = ['1.5', '2.0', '3.0']

MATERIAL_LABELS = {
    'copper': '铜',
    'magnesium': '镁',
    'resin': '树脂',
    'film': '菲林',
}

# 凸/凹版（平雕）同价，表单合并为一行
CARVING_FLAT_PRODUCTS = ['carving_flat_convex', 'carving_flat_concave']

RESIN_PRODUCTS = ['resin_mold', 'resin_water']
FILM_PRODUCTS = ['film_alignment', 'film_uv']

CARVING_BLOCKS = [
    {
        'id': 'carving_flat',
        'title': '凸版 / 凹版（烫金 / 压纹）',
        'hint': '烫金（凸）、压纹（凹）共用以下价格；下单可勾选底纹 +30%',
        'merged': True,
        'products': CARVING_FLAT_PRODUCTS,
        'rows': [
            {'material': 'copper', 'thicknesses': ['2.0', '3.0']},
        ],
    },
    {
        'id': 'carving_relief_bump_gold',
        'title': '凹凸版（烫金击凸一体）',
        'hint': '若已在本表报价，下单将按报价计价；未报价则需客服确认',
        'products': ['carving_relief_bump_gold'],
        'rows': [
            {'material': 'magnesium', 'thicknesses': ['3.0', '4.0']},
            {'material': 'copper', 'thicknesses': ['3.0', '6.0']},
        ],
    },
    {
        'id': 'carving_relief_multi_bump_gold',
        'title': '凹凸版（浮雕击凸）',
        'hint': '若已在本表报价，下单将按报价计价；未报价则需客服确认',
        'products': ['carving_relief_multi_bump_gold'],
        'rows': [
            {'material': 'magnesium', 'thicknesses': ['3.0', '4.0']},
            {'material': 'copper', 'thicknesses': ['3.0', '6.0']},
        ],
    },
    {
        'id': 'carving_relief_complex',
        'title': '凹凸版（浮雕击凹）',
        'hint': '若已在本表报价，下单将按报价计价；未报价则需客服确认',
        'products': ['carving_relief_complex'],
        'rows': [
            {'material': 'magnesium', 'thicknesses': ['3.0', '4.0', '6.35']},
            {'material': 'copper', 'thicknesses': ['3.0', '4.0', '6.0']},
        ],
    },
]


def load_stored_prices(profile):
    try:
        return json.loads(profile.custom_prices or '{}')
    except Exception:
        return {}


def _stored_or_ref(stored, keys, ref_price, show_platform_reference):
    """多个 storage key 取首个已存价，否则用参考价。"""
    for key in keys:
        if key in stored:
            return str(stored[key])
    if show_platform_reference:
        return str(ref_price)
    return ''


def _spec_keys(product, material, thickness):
    return f'{product}_{material}_{thickness}'


def build_etching_section(profile, stored, show_platform_reference):
    tier = profile.pricing_tier or 3
    tier_ref = TIER_PRICES.get(tier, TIER_PRICES[3])
    product_labels = [get_product_display_name(p) for p in ETCHING_PRODUCTS]
    columns = []
    for thickness in ETCHING_THICKNESSES:
        ref = get_etching_price(tier, thickness)
        keys = [_spec_keys(p, ETCHING_MATERIAL, thickness) for p in ETCHING_PRODUCTS]
        columns.append({
            'thickness': thickness,
            'thickness_label': f'{thickness}mm',
            'ref_price': ref,
            'current_price': _stored_or_ref(stored, keys, ref, show_platform_reference),
            'input_name': f'price_etching_{thickness}',
            'storage_keys': keys,
        })
    return {
        'tier': tier,
        'tier_ref': tier_ref,
        'product_labels': product_labels,
        'columns': columns,
    }


def _build_matrix_row(profile, stored, products, material, thicknesses, show_platform_reference, merged=False, merge_id=None):
    cells = []
    for thickness in thicknesses:
        if merged:
            keys = [_spec_keys(p, material, thickness) for p in products]
            ref = get_carving_price(products[0], material, thickness)
            input_name = f'price_{merge_id}_{material}_{thickness}'
        else:
            product = products[0]
            keys = [_spec_keys(product, material, thickness)]
            ref = get_carving_price(product, material, thickness)
            input_name = f'price_{keys[0]}'
        cells.append({
            'thickness': thickness,
            'thickness_label': f'{thickness}mm' if thickness != '-' else '—',
            'ref_price': ref,
            'current_price': _stored_or_ref(stored, keys, ref, show_platform_reference),
            'input_name': input_name,
            'storage_keys': keys,
        })
    return {
        'material': material,
        'material_label': MATERIAL_LABELS.get(material, material),
        'cells': cells,
    }


def build_carving_sections(profile, stored, show_platform_reference):
    sections = []
    for block in CARVING_BLOCKS:
        rows = []
        for row_def in block['rows']:
            rows.append(_build_matrix_row(
                profile,
                stored,
                block['products'],
                row_def['material'],
                row_def['thicknesses'],
                show_platform_reference,
                merged=block.get('merged', False),
                merge_id=block['id'],
            ))
        sections.append({
            'id': block['id'],
            'title': block['title'],
            'hint': block.get('hint', ''),
            'rows': rows,
        })
    return sections


def build_simple_sections(profile, stored, show_platform_reference):
    resin_ref = get_carving_price('resin_mold', 'resin', '-')
    resin_keys = [_spec_keys(p, 'resin', '-') for p in RESIN_PRODUCTS]
    film_ref = get_carving_price('film_alignment', 'film', '-')
    film_keys = [_spec_keys(p, 'film', '-') for p in FILM_PRODUCTS]
    return {
        'resin': {
            'title': '树脂版（倒模 / 水洗）',
            'ref_price': resin_ref,
            'current_price': _stored_or_ref(stored, resin_keys, resin_ref, show_platform_reference),
            'input_name': 'price_resin_unified',
            'storage_keys': resin_keys,
        },
        'film': {
            'title': '菲林（对位 / UV）',
            'ref_price': film_ref,
            'current_price': _stored_or_ref(stored, film_keys, film_ref, show_platform_reference),
            'input_name': 'price_film_unified',
            'storage_keys': film_keys,
        },
    }


def build_member_pricing_context(profile):
    stored = load_stored_prices(profile)
    show_platform_reference = merchant_allows_platform_price_reference(profile)
    return {
        'show_platform_reference': show_platform_reference,
        'etching': build_etching_section(profile, stored, show_platform_reference),
        'carving_sections': build_carving_sections(profile, stored, show_platform_reference),
        'simple': build_simple_sections(profile, stored, show_platform_reference),
    }


def _parse_price(value):
    try:
        val = Decimal(str(value).strip())
        if val >= 0:
            # 保留原始精度：腐蚀版档位价为两位小数（如 0.15），不能用 q1 量化
            return str(val)
    except (InvalidOperation, ValueError):
        pass
    return None


def parse_member_pricing_post(post_data):
    """将分组表单字段展开为 custom_prices JSON 键值。"""
    custom_prices = {}

    for thickness in ETCHING_THICKNESSES:
        val = _parse_price(post_data.get(f'price_etching_{thickness}'))
        if val is None:
            continue
        for product in ETCHING_PRODUCTS:
            custom_prices[_spec_keys(product, ETCHING_MATERIAL, thickness)] = val

    for block in CARVING_BLOCKS:
        for row_def in block['rows']:
            material = row_def['material']
            for thickness in row_def['thicknesses']:
                if block.get('merged'):
                    field = f'price_{block["id"]}_{material}_{thickness}'
                    products = block['products']
                else:
                    product = block['products'][0]
                    field = f'price_{_spec_keys(product, material, thickness)}'
                    products = block['products']
                val = _parse_price(post_data.get(field))
                if val is None:
                    continue
                for product in products:
                    custom_prices[_spec_keys(product, material, thickness)] = val

    resin_val = _parse_price(post_data.get('price_resin_unified'))
    if resin_val is not None:
        for product in RESIN_PRODUCTS:
            custom_prices[_spec_keys(product, 'resin', '-')] = resin_val

    film_val = _parse_price(post_data.get('price_film_unified'))
    if film_val is not None:
        for product in FILM_PRODUCTS:
            custom_prices[_spec_keys(product, 'film', '-')] = film_val

    return custom_prices


def apply_platform_reference_prices(profile, existing=None):
    """用平台参考价补全未填写的报价键（不覆盖已有手工价）。"""
    result = dict(existing or {})
    tier = profile.pricing_tier or 3

    for thickness in ETCHING_THICKNESSES:
        ref = get_etching_price(tier, thickness)
        if ref is None or ref <= 0:
            continue
        # 保留原始档位价精度（0.15 等两位小数），与定价页显示/回退计价口径一致
        val = str(ref)
        for product in ETCHING_PRODUCTS:
            key = _spec_keys(product, ETCHING_MATERIAL, thickness)
            if key not in result:
                result[key] = val

    for block in CARVING_BLOCKS:
        for row_def in block['rows']:
            material = row_def['material']
            for thickness in row_def['thicknesses']:
                for product in block['products']:
                    key = _spec_keys(product, material, thickness)
                    if key in result:
                        continue
                    ref = get_carving_price(product, material, thickness)
                    if ref is None or ref <= 0:
                        continue
                    result[key] = str(ref)

    resin_ref = get_carving_price('resin_mold', 'resin', '-')
    if resin_ref and resin_ref > 0:
        val = str(resin_ref)
        for product in RESIN_PRODUCTS:
            key = _spec_keys(product, 'resin', '-')
            if key not in result:
                result[key] = val

    film_ref = get_carving_price('film_alignment', 'film', '-')
    if film_ref and film_ref > 0:
        val = str(film_ref)
        for product in FILM_PRODUCTS:
            key = _spec_keys(product, 'film', '-')
            if key not in result:
                result[key] = val

    return result
