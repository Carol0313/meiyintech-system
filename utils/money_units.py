"""
金额与物理量统一一位小数（四舍五入）。
"""
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

Q1 = Decimal('0.1')


def q1(value):
    """将数值量化为一位小数（四舍五入）。None / 空串视为 0。"""
    if value is None or value == '':
        value = 0
    try:
        return Decimal(str(value)).quantize(Q1, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError):
        return Decimal('0.0')


def format_q1(value):
    """展示用：一位小数字符串。"""
    return format(q1(value), 'f')
