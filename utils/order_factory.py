"""Apply factory assignment and delivery fee to orders."""

from decimal import Decimal


def factory_code_to_fee_code(code):
    """Map factory.code to delivery_fee factory key (guangzhou/nantong/shanghai)."""
    mapping = {
        'guangzhou': 'guangzhou',
        'nantong': 'nantong',
        'foshan': 'guangzhou',
        'shanghai': 'shanghai',
    }
    return mapping.get(code or '', 'guangzhou')


def apply_factory_to_order(order, factory, *, save=True):
    """Set order factory, delivery_factory, and recalculate delivery fee."""
    order.factory = factory
    update_fields = ['factory', 'updated_at']
    if factory and factory.code:
        order.delivery_factory = factory.code
        update_fields.append('delivery_factory')
        if order.delivery_address_id and order.delivery_address:
            from utils.delivery_fee import calculate_delivery_fee
            fee_code = factory_code_to_fee_code(factory.code)
            fee = calculate_delivery_fee(
                order.delivery_address.province,
                customer_city=order.delivery_address.city or '',
                factory=fee_code,
            )
            order.delivery_fee = fee['estimated_fee']
            update_fields.extend(['delivery_fee', 'total_amount'])
            order.total_amount = order.calculate_total()
    if save:
        order.save(update_fields=list(dict.fromkeys(update_fields)))
    return order
