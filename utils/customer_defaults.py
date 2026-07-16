"""客户档案默认值带入订单。"""


def resolve_special_requests(profile, posted_value=''):
    """客户下单时可追加；未填写时使用档案默认值。"""
    posted = (posted_value or '').strip()
    if posted:
        return posted
    return (profile.default_special_requests or '').strip()


def apply_customer_defaults_to_order(order, profile, *, posted_special_requests=''):
    """创建订单时快照客户寄送时间、性质与特殊要求。"""
    order.special_requests = resolve_special_requests(profile, posted_special_requests)
    order.ship_deadline = profile.default_ship_deadline or ''
    order.customer_category = profile.customer_category or ''
    return order


def get_place_order_default_note(profile):
    """下单页预填：优先档案默认，其次上次订单备注。"""
    default = (profile.default_special_requests or '').strip()
    if default:
        return default
    return (profile.last_order_note or '').strip()
