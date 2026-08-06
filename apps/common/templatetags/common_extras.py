import json
import re
from django import template

register = template.Library()


@register.filter
def load_json(value):
    """将 JSON 字符串解析为 Python 对象"""
    if not value:
        return None
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return None


@register.filter
def order_sn_short(sn):
    """商家列表展示：只保留 YYYYMMDD-序号（如 20260717-001），去掉客户前缀。"""
    if not sn:
        return ''
    text = str(sn).strip()
    matched = re.search(r'(\d{8}-\d{3,})$', text)
    if matched:
        return matched.group(1)
    return text


@register.filter
def q1(value):
    """一位小数展示（四舍五入）。"""
    from utils.money_units import format_q1
    return format_q1(value)
