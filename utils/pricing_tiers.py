"""
雕刻版 + 腐蚀版 双价格体系

腐蚀版：地域档位 -> 厚度 -> 单价(元/cm²)
雕刻版/树脂版/菲林：产品细分 -> 材质 -> 厚度 -> 固定单价(元/cm²)
"""

from decimal import Decimal
from utils.money_units import q1

# 旧版 product_name → 当前定价/版类使用的编码
LEGACY_PRODUCT_ALIASES = {
    'etching_bump_set': 'etching_double_sided_magnesium_bump',
    'carving_flat_gold': 'carving_flat_convex',
    'carving_flat_bump': 'carving_flat_concave',
    'carving_relief_gold_bump': 'carving_relief_bump_gold',
    'carving_relief_bump_set': 'carving_relief_complex',
    'pingdiao': 'carving_flat_convex',
    'fudiao': 'carving_relief_bump_gold',
    'duoceng': 'carving_relief_multi_bump_gold',
    'shike': 'etching_convex',
}

# ========== 产品分类 ==========
# 腐蚀版产品列表（按档位定价）
ETCHING_PRODUCTS = [
    'etching_convex',
    'etching_concave',
    'etching_double_sided_magnesium_bump',
    'etching_magnesium_concave_resin_convex',
]

# 腐蚀版仅镁材
ETCHING_MATERIAL = 'magnesium'

# 下单页隐藏的细分产品（已废弃，不再对新单开放）
HIDDEN_ORDER_PRODUCTS = frozenset({
    'etching_bump_set',
    'etching_copper_steel_set',
})

# 雕刻版/树脂版/菲林产品列表（固定价；下单展示顺序：凸→凹→凹凸→树脂/菲林）
CARVING_PRODUCTS = [
    'carving_flat_convex',
    'carving_flat_concave',
    'carving_relief_bump_gold',
    'carving_relief_multi_bump_gold',
    'carving_relief_complex',
    'resin_mold',
    'resin_water',
    'film_alignment',
    'film_uv',
]

# 下单时允许上传但先不自动报价的产品（浮雕/凹凸复杂工艺）
UNPRICED_ORDER_PRODUCTS = frozenset({
    'carving_relief_bump_gold',
    'carving_relief_multi_bump_gold',
    'carving_relief_complex',
})

# 可勾选「添加底纹」的平雕产品（版费 +30%）
TEXTURE_SURCHARGE_PRODUCTS = frozenset({
    'carving_flat_convex',
    'carving_flat_concave',
})
TEXTURE_SURCHARGE_RATE = Decimal('0.30')

# ========== 腐蚀版档位价格表 ==========
PROVINCE_TIER_MAP = {
    '北京': 1, '上海': 1, '天津': 1, '云南': 1,
    '香港': 1, '澳门': 1, '台湾': 1,
    '西藏': 1, '青海': 1, '新疆': 1, '内蒙古': 1,
    '海南': 2, '山西': 2, '福建': 2,
    '黑龙江': 2, '吉林': 2, '甘肃': 2, '宁夏': 2,
    '贵州': 2, '广西': 2,
    '广东': 3, '河北': 3, '湖北': 3, '江苏': 3,
    '山东': 3, '浙江': 3, '重庆': 3, '湖南': 3,
    '辽宁': 3, '安徽': 3, '河南': 3, '江西': 3,
    '四川': 3, '陕西': 3,
}

TIER_PRICES = {
    1: {
        '1.5': Decimal('0.15'),
        '2.0': Decimal('0.25'),
        '3.0': Decimal('0.35'),
    },
    2: {
        '1.5': Decimal('0.12'),
        '2.0': Decimal('0.20'),
        '3.0': Decimal('0.30'),
    },
    3: {
        '1.5': Decimal('0.10'),
        '2.0': Decimal('0.15'),
        '3.0': Decimal('0.25'),
    },
}

# ========== 雕刻版/树脂版/菲林固定价格表 ==========
# 产品 -> 材质 -> 厚度 -> 单价
CARVING_PRICE_TABLE = {
    'carving_flat_convex': {
        'copper': {
            '2.0': Decimal('0.40'),
            '3.0': Decimal('0.60'),
        },
    },
    'carving_flat_concave': {
        'copper': {
            '2.0': Decimal('0.40'),
            '3.0': Decimal('0.60'),
        },
    },
    'carving_relief_bump_gold': {
        'magnesium': {
            '3.0': Decimal('1.00'),
            '4.0': Decimal('1.30'),
        },
        'copper': {
            '3.0': Decimal('1.50'),
            '6.0': Decimal('2.00'),
        },
    },
    'carving_relief_multi_bump_gold': {
        'magnesium': {
            '3.0': Decimal('1.20'),
            '4.0': Decimal('1.50'),
        },
        'copper': {
            '3.0': Decimal('1.80'),
            '6.0': Decimal('2.30'),
        },
    },
    'carving_relief_complex': {
        'magnesium': {
            '3.0': Decimal('1.50'),
            '4.0': Decimal('1.80'),
            '6.35': Decimal('2.20'),
        },
        'copper': {
            '3.0': Decimal('2.20'),
            '4.0': Decimal('2.60'),
            '6.0': Decimal('3.00'),
        },
    },
    'resin_mold': {
        'resin': {
            '-': Decimal('0.10'),
        },
    },
    'resin_water': {
        'resin': {
            '-': Decimal('0.10'),
        },
    },
    'film_alignment': {
        'film': {
            '-': Decimal('0.1'),
        },
    },
    'film_uv': {
        'film': {
            '-': Decimal('0.1'),
        },
    },
}

PROVINCE_CHOICES = sorted(PROVINCE_TIER_MAP.keys())


# ========== 查询函数 ==========

def resolve_product_code(product_name):
    """将旧版 product_name 映射为当前体系编码。"""
    if not product_name:
        return product_name
    return LEGACY_PRODUCT_ALIASES.get(product_name, product_name)


def is_hidden_order_product(product_name):
    """下单页是否隐藏该细分产品（含旧编码与中文名匹配）。"""
    if not product_name:
        return False
    if product_name in HIDDEN_ORDER_PRODUCTS:
        return True
    code = resolve_product_code(product_name)
    if code in HIDDEN_ORDER_PRODUCTS:
        return True
    from utils.product_labels import get_product_display_name
    label = get_product_display_name(product_name)
    if '铜版/钢版' in label:
        return True
    if '配套' in label and (code.startswith('etching') or str(product_name).startswith('etching')):
        return True
    return False


def is_etching_product(product_name):
    """判断是否为腐蚀版产品（按档位定价）"""
    return resolve_product_code(product_name) in ETCHING_PRODUCTS


def is_valid_etching_material(material):
    """腐蚀版只允许镁材。"""
    return material == ETCHING_MATERIAL


def should_include_product_spec(product_name, material):
    """平台/商户规格列表与下单目录是否展示该组合。"""
    if is_etching_product(product_name):
        return is_valid_etching_material(material)
    return True


def get_etching_price(tier_level, thickness):
    """腐蚀版：根据档位和厚度获取单价"""
    tier = TIER_PRICES.get(tier_level, TIER_PRICES[3])
    return tier.get(str(thickness), Decimal('0'))


def get_carving_price(product_name, material, thickness):
    """雕刻版/树脂版/菲林：根据产品、材质、厚度获取固定单价"""
    product_name = resolve_product_code(product_name)
    try:
        return CARVING_PRICE_TABLE[product_name][material][str(thickness)]
    except KeyError:
        return Decimal('0')


def apply_texture_surcharge(unit_price, product_name, add_texture):
    """平雕凸/凹版勾选底纹时，版费单价 +30%。"""
    product_name = resolve_product_code(product_name)
    price = Decimal(str(unit_price or 0))
    if not add_texture or product_name not in TEXTURE_SURCHARGE_PRODUCTS:
        return price
    if price <= 0:
        return price
    return q1(price * (Decimal('1') + TEXTURE_SURCHARGE_RATE))


def get_tier_by_province(province_name):
    """根据省份名称获取价格档位"""
    if not province_name:
        return 3
    clean = province_name.replace('省', '').replace('市', '').strip()
    for prov, tier in PROVINCE_TIER_MAP.items():
        if clean in prov or prov in clean:
            return tier
    return 3


def get_all_specs():
    """生成所有固定价格规格列表，用于初始化 ProductSpec"""
    specs = []
    for product_name, materials in CARVING_PRICE_TABLE.items():
        for material, thicknesses in materials.items():
            for thickness, price in thicknesses.items():
                specs.append((product_name, material, thickness, price))
    # 腐蚀版规格（价格按档位，unit_price存0；仅镁材质）
    for product in ETCHING_PRODUCTS:
        for material in [ETCHING_MATERIAL]:
            for thickness in ['1.5', '2.0', '3.0']:
                specs.append((product, material, thickness, Decimal('0')))
    return specs


def get_product_category(product_name):
    """获取产品大类"""
    code = resolve_product_code(product_name)
    if code in ETCHING_PRODUCTS:
        return '\u8150\u8680\u7248'
    if code.startswith('carving'):
        return '\u96d5\u523b\u7248'
    if code.startswith('resin'):
        return '\u6811\u8102\u7248'
    if code.startswith('film'):
        return '\u83f2\u6797'
    return '\u5176\u4ed6'


def merchant_allows_platform_price_reference(profile):
    merchant = getattr(profile, 'merchant', None)
    return bool(getattr(merchant, 'allow_platform_price_reference', False))


def get_customer_price(profile, product_name, material, thickness):
    """获取客户实际单价：优先使用客户报价，必要时才回退平台价格。"""
    import json
    product_name = resolve_product_code(product_name)
    try:
        custom_prices = json.loads(profile.custom_prices or '{}')
    except Exception:
        custom_prices = {}
    key = f"{product_name}_{material}_{thickness}"
    custom = custom_prices.get(key)
    if custom is not None:
        try:
            return Decimal(str(custom))
        except Exception:
            pass
    # 浮雕等复杂工艺：无客户报价时不下单自动计价（需客服确认）
    if product_name in UNPRICED_ORDER_PRODUCTS:
        return Decimal('0')
    if not merchant_allows_platform_price_reference(profile):
        return Decimal('0')
    if is_etching_product(product_name):
        return get_etching_price(profile.pricing_tier, thickness)
    return get_carving_price(product_name, material, thickness)
