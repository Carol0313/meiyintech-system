"""\u677f\u6750\u539a\u5ea6\u5bf9\u5e94\u7684\u6807\u51c6\u6df1\u5ea6\u8303\u56f4\uff08\u8150\u8680\u7248\uff09"""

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
