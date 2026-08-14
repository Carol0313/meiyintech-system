"""Build product spec catalog for customer order pages."""

from decimal import Decimal

from apps.products.models import ProductSpec
from utils.pricing_tiers import (
    CARVING_PRODUCTS,
    ETCHING_PRODUCTS,
    get_customer_price,
    get_product_category,
    is_hidden_order_product,
    should_include_product_spec,
)

ETCHING_CATEGORY = '\u8150\u8680\u7248'
CARVING_CATEGORY = '\u96d5\u523b\u7248'
RESIN_CATEGORY = '\u6811\u8102\u7248'
FILM_CATEGORY = '\u83f2\u6797'
CATEGORY_ORDER = [ETCHING_CATEGORY, CARVING_CATEGORY, RESIN_CATEGORY, FILM_CATEGORY]


def scrub_order_spec_prices(spec_data):
    """Strip unit prices from catalog payload (keep has_price for 待报价提示)."""
    for cat in (spec_data or {}).values():
        for prod in (cat.get('products') or {}).values():
            for mat in (prod.get('materials') or {}).values():
                for t in mat.get('thicknesses') or []:
                    t['price'] = '0'
                    t['price_label'] = ''
    return spec_data


def build_order_spec_data(profile):
    """Build order spec tree: category -> product -> material -> thickness."""
    specs = ProductSpec.objects.filter(
        is_platform_preset=True, is_active=True,
    ).order_by('product_name', 'material', 'thickness')

    spec_data = {}
    for s in specs:
        if is_hidden_order_product(s.product_name):
            continue
        if not should_include_product_spec(s.product_name, s.material):
            continue
        category = get_product_category(s.product_name)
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
        try:
            price_value = get_customer_price(profile, s.product_name, s.material, s.thickness)
        except Exception:
            price_value = Decimal('0')
        try:
            price_value = Decimal(str(price_value or '0'))
        except Exception:
            price_value = Decimal('0')
        has_price = price_value > Decimal('0')
        price = str(price_value)
        spec_data[category]['products'][prod_key]['materials'][mat_key]['thicknesses'].append({
            'value': s.thickness,
            'label': s.get_thickness_display(),
            'price': price,
            'has_price': has_price,
            'price_label': f'\u00a5{price}/cm\u00b2' if has_price else '\u5f85\u5546\u5bb6\u62a5\u4ef7',
        })

    ordered = {}
    for key in CATEGORY_ORDER:
        if key in spec_data:
            ordered[key] = spec_data.pop(key)
    if ETCHING_CATEGORY in ordered:
        products = ordered[ETCHING_CATEGORY]['products']
        ordered_products = {
            product_key: products[product_key]
            for product_key in ETCHING_PRODUCTS
            if product_key in products
        }
        ordered_products.update({
            product_key: product
            for product_key, product in products.items()
            if product_key not in ordered_products
        })
        ordered[ETCHING_CATEGORY]['products'] = ordered_products
    if CARVING_CATEGORY in ordered:
        products = ordered[CARVING_CATEGORY]['products']
        ordered_products = {
            product_key: products[product_key]
            for product_key in CARVING_PRODUCTS
            if product_key in products
        }
        ordered_products.update({
            product_key: product
            for product_key, product in products.items()
            if product_key not in ordered_products
        })
        ordered[CARVING_CATEGORY]['products'] = ordered_products
    ordered.update(spec_data)
    return ordered
