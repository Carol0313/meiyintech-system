"""
SF Express standard delivery fee estimation.
Selects shipping factory by address and product type, returns fee breakdown.
"""

import math
from decimal import Decimal, ROUND_HALF_UP

# ==================== Factory config ====================
FACTORIES = {
    'guangzhou': {
        'name': '\u5e7f\u5dde\u5de5\u5382',
        'province': '\u5e7f\u4e1c',
        'city': '\u5e7f\u5dde',
        'coverage_provinces': [
            '\u5e7f\u4e1c', '\u5e7f\u897f', '\u798f\u5efa', '\u6c5f\u897f',
            '\u6e56\u5357', '\u6d77\u5357',
        ],
    },
    'nantong': {
        'name': '\u5357\u901a\u5de5\u5382',
        'province': '\u6c5f\u82cf',
        'city': '\u5357\u901a',
        'coverage_provinces': [
            '\u6c5f\u82cf', '\u6d59\u6c5f', '\u4e0a\u6d77', '\u5b89\u5fbd', '\u5c71\u4e1c',
        ],
    },
    'shanghai': {
        'name': '\u4e0a\u6d77\u5de5\u5382',
        'province': '\u4e0a\u6d77',
        'city': '\u4e0a\u6d77',
        'coverage_provinces': [
            '\u4e0a\u6d77', '\u6c5f\u82cf', '\u6d59\u6c5f', '\u5b89\u5fbd',
        ],
    },
}

# carving / resin / film -> Shanghai factory
SHANGHAI_SHIP_CATEGORIES = frozenset({
    '\u96d5\u523b\u7248', '\u6811\u8102\u7248', '\u83f2\u6797',
})
SHANGHAI_PRODUCT_PREFIXES = ('carving', 'resin', 'film')

# ==================== SF Express rate table (2025 reference) ====================
SF_EXPRESS_RATE = {
    'guangdong_local': {
        'first_kg': Decimal('13'), 'extra_kg': Decimal('2'),
        'label': '\u5e7f\u4e1c\u7701\u5185',
    },
    'jiangsu_local': {
        'first_kg': Decimal('13'), 'extra_kg': Decimal('2'),
        'label': '\u6c5f\u82cf\u7701\u5185',
    },
    'zhejiang_local': {
        'first_kg': Decimal('13'), 'extra_kg': Decimal('2'),
        'label': '\u6d59\u6c5f\u7701\u5185',
    },
    'shanghai_local': {
        'first_kg': Decimal('13'), 'extra_kg': Decimal('2'),
        'label': '\u4e0a\u6d77\u540c\u57ce',
    },
    'js_zhejiang': {
        'first_kg': Decimal('14'), 'extra_kg': Decimal('2'),
        'label': '\u6c5f\u6d59\u6c82\u4e92\u5bc4',
    },
    'js_shanghai': {
        'first_kg': Decimal('14'), 'extra_kg': Decimal('2'),
        'label': '\u6c5f\u6d59\u6c82\u4e92\u5bc4',
    },
    'js_anhui': {
        'first_kg': Decimal('14'), 'extra_kg': Decimal('2'),
        'label': '\u6c5f\u6d59\u6c82\u7696\u4e92\u5bc4',
    },
    'zhejiang_shanghai': {
        'first_kg': Decimal('14'), 'extra_kg': Decimal('2'),
        'label': '\u6c5f\u6d59\u6c82\u4e92\u5bc4',
    },
    'zhejiang_anhui': {
        'first_kg': Decimal('14'), 'extra_kg': Decimal('2'),
        'label': '\u6c5f\u6d59\u6c82\u7696\u4e92\u5bc4',
    },
    'shanghai_anhui': {
        'first_kg': Decimal('14'), 'extra_kg': Decimal('2'),
        'label': '\u6c5f\u6d59\u6c82\u7696\u4e92\u5bc4',
    },
    'guangzhou_near': {
        'first_kg': Decimal('18'), 'extra_kg': Decimal('5'),
        'label': '\u5e7f\u5dde-\u90bb\u8fd1\u7701\u4efd',
    },
    'nantong_near': {
        'first_kg': Decimal('18'), 'extra_kg': Decimal('5'),
        'label': '\u5357\u901a-\u90bb\u8fd1\u7701\u4efd',
    },
    'medium': {
        'first_kg': Decimal('20'), 'extra_kg': Decimal('8'),
        'label': '\u4e2d\u7b49\u8ddd\u79bb',
    },
    'long': {
        'first_kg': Decimal('22'), 'extra_kg': Decimal('10'),
        'label': '\u8fdc\u8ddd\u79bb',
    },
    'remote': {
        'first_kg': Decimal('26'), 'extra_kg': Decimal('18'),
        'label': '\u504f\u8fdc\u5730\u533a\uff08\u65b0\u7586/\u897f\u85cf/\u9752\u6d77\uff09',
    },
}

GUANGZHOU_DEST_MAP = {
    '\u5e7f\u4e1c': 'guangdong_local',
    '\u5e7f\u897f': 'guangzhou_near',
    '\u798f\u5efa': 'guangzhou_near',
    '\u6c5f\u897f': 'guangzhou_near',
    '\u6e56\u5357': 'guangzhou_near',
    '\u6d77\u5357': 'guangzhou_near',
    '\u6d59\u6c5f': 'medium',
    '\u6c5f\u82cf': 'medium',
    '\u4e0a\u6d77': 'medium',
    '\u5b89\u5fbd': 'medium',
    '\u6e56\u5317': 'medium',
    '\u6cb3\u5357': 'medium',
    '\u8d35\u5dde': 'medium',
    '\u4e91\u5357': 'long',
    '\u56db\u5ddd': 'long',
    '\u91cd\u5e86': 'long',
    '\u9655\u897f': 'long',
    '\u7518\u8083': 'long',
    '\u5c71\u897f': 'long',
    '\u6cb3\u5317': 'medium',
    '\u5c71\u4e1c': 'medium',
    '\u5317\u4eac': 'long',
    '\u5929\u6d25': 'long',
    '\u8fbd\u5b81': 'long',
    '\u5409\u6797': 'long',
    '\u9ed1\u9f99\u6c5f': 'long',
    '\u5185\u8499\u53e4': 'long',
    '\u5b81\u590f': 'long',
    '\u65b0\u7586': 'remote',
    '\u897f\u85cf': 'remote',
    '\u9752\u6d77': 'remote',
    '\u53f0\u6e7e': 'remote',
    '\u9999\u6e2f': 'long',
    '\u6fb3\u95e8': 'long',
}

NANTONG_DEST_MAP = {
    '\u6c5f\u82cf': 'jiangsu_local',
    '\u6d59\u6c5f': 'js_zhejiang',
    '\u4e0a\u6d77': 'js_shanghai',
    '\u5b89\u5fbd': 'js_anhui',
    '\u5c71\u4e1c': 'nantong_near',
    '\u6cb3\u5317': 'medium',
    '\u6cb3\u5357': 'medium',
    '\u5317\u4eac': 'medium',
    '\u5929\u6d25': 'medium',
    '\u5c71\u897f': 'medium',
    '\u9655\u897f': 'long',
    '\u8fbd\u5b81': 'long',
    '\u5409\u6797': 'long',
    '\u9ed1\u9f99\u6c5f': 'long',
    '\u6e56\u5317': 'medium',
    '\u6e56\u5357': 'medium',
    '\u6c5f\u897f': 'medium',
    '\u798f\u5efa': 'medium',
    '\u5e7f\u4e1c': 'long',
    '\u5e7f\u897f': 'long',
    '\u6d77\u5357': 'long',
    '\u56db\u5ddd': 'long',
    '\u91cd\u5e86': 'long',
    '\u8d35\u5dde': 'long',
    '\u4e91\u5357': 'long',
    '\u7518\u8083': 'long',
    '\u5185\u8499\u53e4': 'long',
    '\u5b81\u590f': 'long',
    '\u65b0\u7586': 'remote',
    '\u897f\u85cf': 'remote',
    '\u9752\u6d77': 'remote',
    '\u53f0\u6e7e': 'remote',
    '\u9999\u6e2f': 'long',
    '\u6fb3\u95e8': 'long',
}

SHANGHAI_DEST_MAP = dict(NANTONG_DEST_MAP)

_PROVINCE_KEYWORDS = [
    '\u9ed1\u9f99\u6c5f', '\u5185\u8499\u53e4',
    '\u5317\u4eac', '\u5929\u6d25', '\u4e0a\u6d77', '\u91cd\u5e86',
    '\u6cb3\u5317', '\u5c71\u897f', '\u8fbd\u5b81', '\u5409\u6797',
    '\u6c5f\u82cf', '\u6d59\u6c5f', '\u5b89\u5fbd', '\u798f\u5efa', '\u6c5f\u897f', '\u5c71\u4e1c',
    '\u6cb3\u5357', '\u6e56\u5317', '\u6e56\u5357', '\u5e7f\u4e1c', '\u6d77\u5357',
    '\u56db\u5ddd', '\u8d35\u5dde', '\u4e91\u5357', '\u9655\u897f', '\u7518\u8083', '\u9752\u6d77', '\u53f0\u6e7e',
    '\u5e7f\u897f', '\u897f\u85cf', '\u5b81\u590f', '\u65b0\u7586',
    '\u9999\u6e2f', '\u6fb3\u95e8',
]


_SHANGHAI_DISTRICT_MARKERS = (
    '\u95f5\u884c', '\u6d66\u4e1c', '\u5f90\u6c47', '\u9ec4\u6d66', '\u9759\u5b89',
    '\u957f\u5b81', '\u666e\u9640', '\u8679\u53e3', '\u626c\u6d66', '\u5b9d\u5c71',
    '\u5609\u5b9a', '\u91d1\u5c71', '\u677e\u6c5f', '\u9752\u6d66', '\u5949\u8d24',
    '\u5d07\u660e',
)
_VALID_PROVINCES = frozenset(set(GUANGZHOU_DEST_MAP.keys()) | set(NANTONG_DEST_MAP.keys()))


def _normalize_province(province: str) -> str:
    """Normalize province name to standard short form."""
    if not province:
        return ''
    province = province.strip()

    for keyword in _PROVINCE_KEYWORDS:
        if keyword in province:
            return keyword

    if province.endswith('\u5e02'):
        province = province[:-1]
    if province.endswith('\u7701'):
        province = province[:-1]
    if province.endswith('\u7279\u522b\u884c\u653f\u533a'):
        province = province[:-5]
    if province.endswith('\u81ea\u6cbb\u533a'):
        if '\u65b0\u7586' in province:
            province = '\u65b0\u7586'
        elif '\u897f\u85cf' in province:
            province = '\u897f\u85cf'
        elif '\u5b81\u590f' in province:
            province = '\u5b81\u590f'
        elif '\u5e7f\u897f' in province:
            province = '\u5e7f\u897f'
        elif '\u5185\u8499\u53e4' in province:
            province = '\u5185\u8499\u53e4'
    return province


def _resolve_customer_province(province: str, city: str = '') -> str:
    """Resolve province from province and/or city fields (handles empty province)."""
    for text in (province, city, f'{province}{city}'):
        if not text:
            continue
        resolved = _normalize_province(text)
        if resolved in _VALID_PROVINCES:
            return resolved
    return ''


def _infer_municipality_from_locality(city: str = '', district: str = '') -> str:
    """Infer 上海/北京/天津/重庆 when only district or city is stored."""
    blob = f'{city}{district}'
    if not blob:
        return ''
    for muni in ('\u4e0a\u6d77', '\u5317\u4eac', '\u5929\u6d25', '\u91cd\u5e86'):
        if muni in blob:
            return muni
    if any(marker in blob for marker in _SHANGHAI_DISTRICT_MARKERS):
        return '\u4e0a\u6d77'
    return ''


def resolve_address_province(
    address=None,
    *,
    province: str = '',
    city: str = '',
    district: str = '',
    detail: str = '',
) -> str:
    """Resolve shipping province from Address fields (robust to missing province)."""
    if address is not None:
        province = getattr(address, 'province', '') or ''
        city = getattr(address, 'city', '') or ''
        district = getattr(address, 'district', '') or ''
        detail = getattr(address, 'detail', '') or ''

    candidates = [
        province,
        city,
        district,
        f'{province}{city}',
        f'{province}{city}{district}',
        f'{city}{district}',
        f'{province}{city}{district}{detail}',
    ]
    for text in candidates:
        if not text:
            continue
        resolved = _normalize_province(text.strip())
        if resolved in _VALID_PROVINCES:
            return resolved

    inferred = _infer_municipality_from_locality(city, district)
    if inferred:
        return inferred

    fallback = _resolve_customer_province(province, city)
    return fallback if fallback in _VALID_PROVINCES else ''


def _needs_shanghai_factory(product_categories=None, spec_groups=None) -> bool:
    """True when order contains carving/resin/film products."""
    from utils.pricing_tiers import resolve_product_code

    categories = set(c for c in (product_categories or []) if c)
    if categories & SHANGHAI_SHIP_CATEGORIES:
        return True
    for sg in spec_groups or []:
        if not isinstance(sg, dict):
            continue
        cat = sg.get('category_key') or ''
        if cat in SHANGHAI_SHIP_CATEGORIES:
            return True
        pname = resolve_product_code((sg.get('product_name') or '').strip())
        if pname and any(pname.startswith(p) for p in SHANGHAI_PRODUCT_PREFIXES):
            return True
    return False


def select_factory_for_order(
    customer_province: str,
    customer_city: str = '',
    product_categories=None,
    spec_groups=None,
    customer_district: str = '',
) -> str:
    """
    Select shipping factory by product type and customer location.

    carving/resin/film -> Shanghai; etching -> Guangzhou or Nantong by region.
    """
    if _needs_shanghai_factory(product_categories, spec_groups):
        return 'shanghai'
    return select_factory(customer_province, customer_city, customer_district)


def select_factory(
    customer_province: str,
    customer_city: str = '',
    customer_district: str = '',
) -> str:
    """Select nearest factory code: guangzhou or nantong."""
    customer_province = resolve_address_province(
        province=customer_province,
        city=customer_city,
        district=customer_district,
    )

    if customer_province == '\u5e7f\u4e1c':
        return 'guangzhou'

    if customer_province == '\u6c5f\u82cf':
        return 'nantong'

    # Shanghai / Zhejiang / Anhui -> Nantong hub (closer than Guangzhou)
    if customer_province in ('\u4e0a\u6d77', '\u6d59\u6c5f', '\u5b89\u5fbd'):
        return 'nantong'

    if customer_province in FACTORIES['guangzhou']['coverage_provinces']:
        return 'guangzhou'

    if customer_province in FACTORIES['nantong']['coverage_provinces']:
        return 'nantong'

    gz_rate = GUANGZHOU_DEST_MAP.get(customer_province, 'long')
    nt_rate = NANTONG_DEST_MAP.get(customer_province, 'long')

    gz_fee = SF_EXPRESS_RATE.get(gz_rate, SF_EXPRESS_RATE['long'])
    nt_fee = SF_EXPRESS_RATE.get(nt_rate, SF_EXPRESS_RATE['long'])

    if gz_fee['first_kg'] <= nt_fee['first_kg']:
        return 'guangzhou'
    return 'nantong'


def calculate_delivery_fee(
    customer_province: str,
    customer_city: str = '',
    weight_kg: float = 0.5,
    factory: str = None,
    product_categories=None,
    spec_groups=None,
    customer_district: str = '',
) -> dict:
    """
    Calculate SF Express estimated delivery fee.

    Returns dict with ASCII keys: estimated_fee, first_kg_fee, extra_kg_fee,
    first_kg, extra_kg, factory, factory_name, rate_code, rate_name, etc.
    """
    customer_province = resolve_address_province(
        province=customer_province,
        city=customer_city,
        district=customer_district,
    )

    if factory is None:
        factory = select_factory_for_order(
            customer_province,
            customer_city,
            product_categories,
            spec_groups,
            customer_district,
        )

    factory_info = FACTORIES.get(factory, FACTORIES['guangzhou'])

    if factory == 'guangzhou':
        rate_code = GUANGZHOU_DEST_MAP.get(customer_province, 'long')
    elif factory == 'shanghai':
        rate_code = SHANGHAI_DEST_MAP.get(customer_province, 'long')
    else:
        rate_code = NANTONG_DEST_MAP.get(customer_province, 'long')

    rate = SF_EXPRESS_RATE.get(rate_code, SF_EXPRESS_RATE['long'])

    chargeable_weight = float(max(1, math.ceil(float(weight_kg))))

    first_kg_fee = rate['first_kg']
    extra_kg_count = max(0, chargeable_weight - 1.0)
    extra_kg_fee = (
        Decimal(str(extra_kg_count)) * rate['extra_kg']
    ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    estimated_fee = (first_kg_fee + extra_kg_fee).quantize(
        Decimal('0.01'), rounding=ROUND_HALF_UP,
    )

    return {
        'factory': factory,
        'factory_name': factory_info['name'],
        'rate_code': rate_code,
        'rate_name': rate['label'],
        'first_kg': rate['first_kg'],
        'extra_kg': rate['extra_kg'],
        'weight_kg': weight_kg,
        'chargeable_weight_kg': chargeable_weight,
        'first_kg_fee': first_kg_fee,
        'extra_kg_fee': extra_kg_fee,
        'estimated_fee': estimated_fee,
        'currency': 'CNY',
        'note': (
            '\u987a\u4e30\u6807\u5feb\u53c2\u8003\u4ef7'
            '\uff08\u9996\u91cd+\u7eed\u91cd\uff09\uff0c'
            '\u5b9e\u9645\u4ee5\u6536\u6d3e\u5458\u4e0a\u95e8\u786e\u8ba4\u4e3a\u51c6'
        ),
    }


def estimate_weight_kg_from_spec_groups(spec_groups: list) -> float:
    """Estimate parcel weight (kg) from spec groups / box dimensions."""
    total_qty = 0
    total_area_cm2 = 0.0
    thickness_factor = 1.0
    for sg in spec_groups or []:
        if not isinstance(sg, dict):
            continue
        thickness = float(sg.get('thickness') or 2.0)
        thickness_factor = 1.0 + max(0, thickness - 2.0) * 0.15
        for fd in sg.get('files') or []:
            boxes = fd.get('boxes') or []
            if boxes:
                for box in boxes:
                    q = int(box.get('quantity') or 1)
                    l = float(box.get('length_mm') or 0)
                    w = float(box.get('width_mm') or 0)
                    total_qty += q
                    if l > 0 and w > 0:
                        total_area_cm2 += (l * w / 100.0) * q
            else:
                q = int(fd.get('quantity') or 1)
                l = float(fd.get('length_mm') or 0)
                w = float(fd.get('width_mm') or 0)
                total_qty += q
                if l > 0 and w > 0:
                    total_area_cm2 += (l * w / 100.0) * q
        if not sg.get('files'):
            total_qty = max(total_qty, 1)
    if total_qty <= 0:
        return 0.5
    weight = (total_qty * 0.18 + total_area_cm2 * 0.015) * thickness_factor
    return float(min(30.0, max(0.5, round(weight, 2))))


def collect_product_categories(spec_groups: list) -> list:
    """Extract product category labels from spec group data."""
    from utils.pricing_tiers import get_product_category
    categories = []
    seen = set()
    for sg in spec_groups or []:
        if not isinstance(sg, dict):
            continue
        cat = sg.get('category_key') or ''
        if not cat and sg.get('product_name'):
            cat = get_product_category(sg['product_name'])
        if cat and cat not in seen:
            seen.add(cat)
            categories.append(cat)
    return categories


def estimate_order_delivery_fee(
    order_items: list,
    customer_province: str,
    customer_city: str = '',
    customer_district: str = '',
    product_categories=None,
    address=None,
) -> dict:
    """Estimate delivery fee from order line items and customer address."""
    if address is not None:
        customer_province = resolve_address_province(address) or customer_province
        customer_city = getattr(address, 'city', '') or customer_city
        customer_district = getattr(address, 'district', '') or customer_district

    categories = product_categories or collect_product_categories(order_items)
    estimated_weight = estimate_weight_kg_from_spec_groups(order_items)
    if estimated_weight <= 0:
        item_count = len(order_items) if order_items else 1
        estimated_weight = min(3.0, item_count * 0.5)

    return calculate_delivery_fee(
        customer_province=customer_province,
        customer_city=customer_city,
        customer_district=customer_district,
        weight_kg=estimated_weight,
        product_categories=categories,
        spec_groups=order_items,
    )


def get_delivery_fee_choices() -> list:
    """Rate zone choices for admin configuration."""
    return [
        ('guangdong_local', '\u5e7f\u4e1c\u7701\u5185 (\u9996\u91cd13\u5143)'),
        ('jiangsu_local', '\u6c5f\u82cf\u7701\u5185 (\u9996\u91cd13\u5143)'),
        ('js_zhejiang', '\u6c5f\u6d59\u6c82\u4e92\u5bc4 (\u9996\u91cd14\u5143)'),
        ('guangzhou_near', '\u5e7f\u5dde-\u90bb\u8fd1\u7701\u4efd (\u9996\u91cd18\u5143)'),
        ('nantong_near', '\u5357\u901a-\u90bb\u8fd1\u7701\u4efd (\u9996\u91cd18\u5143)'),
        ('medium', '\u4e2d\u7b49\u8ddd\u79bb (\u9996\u91cd20\u5143)'),
        ('long', '\u8fdc\u8ddd\u79bb (\u9996\u91cd22\u5143)'),
        ('remote', '\u504f\u8fdc\u5730\u533a (\u9996\u91cd26\u5143)'),
    ]
