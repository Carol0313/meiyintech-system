# -*- coding: utf-8 -*-
"""??????????????????????"""

from decimal import Decimal, InvalidOperation

# ????
PRESET_SCALE_100 = Decimal('100')
PRESET_SCALE_9975 = Decimal('99.75')

# ????????????? min/max ???
MIN_CUSTOM_SCALE = Decimal('99.0')
MAX_CUSTOM_SCALE = Decimal('100.0')


def sanitize_scale_ratio(value):
    """
    ?????? scale_ratio?
    ??????????????? 100%?
    """
    try:
        scale = Decimal(str(value if value is not None else 100))
    except (InvalidOperation, TypeError, ValueError):
        return PRESET_SCALE_100

    if scale in (PRESET_SCALE_100, PRESET_SCALE_9975):
        return scale

    if MIN_CUSTOM_SCALE <= scale <= MAX_CUSTOM_SCALE:
        return scale.quantize(Decimal('0.001'))

    return PRESET_SCALE_100
