"""????????????????????????"""
from decimal import Decimal


def _as_decimal(value):
    try:
        return Decimal(str(value or 0))
    except Exception:
        return Decimal('0')


def boxes_dimension_match(a, b, tolerance=Decimal('1.5')):
    """?????????????????"""
    al, aw = _as_decimal(a.get('length_mm')), _as_decimal(a.get('width_mm'))
    bl, bw = _as_decimal(b.get('length_mm')), _as_decimal(b.get('width_mm'))
    if al <= 0 or aw <= 0 or bl <= 0 or bw <= 0:
        return False
    al, aw = max(al, aw), min(al, aw)
    bl, bw = max(bl, bw), min(bl, bw)
    return abs(al - bl) <= tolerance and abs(aw - bw) <= tolerance


def merge_red_box_quantities(existing_boxes, detected_boxes):
    """
    ? PDF ?????????????????????????
    ???? >1 ????????? 1 ?????????????
    """
    if not existing_boxes:
        return detected_boxes or []
    if not detected_boxes:
        return existing_boxes

    merged = []
    used = set()
    for ex in existing_boxes:
        ex_qty = int(ex.get('quantity') or 1)
        matched = None
        for idx, det in enumerate(detected_boxes):
            if idx in used:
                continue
            if not boxes_dimension_match(ex, det):
                continue
            used.add(idx)
            det_qty = int(det.get('quantity') or 1)
            qty = ex_qty
            if ex_qty <= 1 and det_qty > 1:
                qty = det_qty
            elif det_qty > ex_qty:
                qty = det_qty
            matched = {
                **ex,
                'length_mm': ex.get('length_mm', det.get('length_mm')),
                'width_mm': ex.get('width_mm', det.get('width_mm')),
                'quantity': max(qty, 1),
            }
            break
        merged.append(matched or {**ex, 'quantity': max(ex_qty, 1)})

    for idx, det in enumerate(detected_boxes):
        if idx in used:
            continue
        merged.append({
            'length_mm': det.get('length_mm'),
            'width_mm': det.get('width_mm'),
            'quantity': max(int(det.get('quantity') or 1), 1),
        })
    return merged


def serialize_red_boxes(boxes):
    """???? JSON ??????? quantity?Decimal ? float??"""
    rows = []
    for box in boxes or []:
        row = {}
        for key, value in box.items():
            if key in ('length_mm', 'width_mm'):
                val = float(_as_decimal(value))
                if val > 0:
                    row[key] = val
            elif key == 'quantity':
                row[key] = max(int(value or 1), 1)
            elif isinstance(value, Decimal):
                row[key] = float(value)
            else:
                row[key] = value
        if row.get('length_mm') and row.get('width_mm'):
            rows.append(row)
    return rows
