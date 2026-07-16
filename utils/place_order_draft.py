"""Helpers for customer place-order draft persistence."""

from apps.orders.models import PlaceOrderDraft


def draft_has_content(payload):
    if not payload or not isinstance(payload, dict):
        return False
    groups = payload.get('spec_groups') or []
    if not isinstance(groups, list):
        groups = []
    for g in groups:
        if not isinstance(g, dict):
            continue
        if g.get('recognized_files'):
            return True
        if g.get('special_requests', '').strip():
            return True
        if g.get('depth_note', '').strip():
            return True
    order_note = (payload.get('special_requests') or '').strip()
    if order_note:
        return True
    return False


def get_place_order_draft(user):
    try:
        draft = PlaceOrderDraft.objects.get(user=user)
    except PlaceOrderDraft.DoesNotExist:
        return None
    if not draft_has_content(draft.payload):
        draft.delete()
        return None
    return draft


def save_place_order_draft(user, payload):
    if not draft_has_content(payload):
        PlaceOrderDraft.objects.filter(user=user).delete()
        return None
    draft, _ = PlaceOrderDraft.objects.update_or_create(
        user=user,
        defaults={'payload': payload},
    )
    return draft


def clear_place_order_draft(user):
    PlaceOrderDraft.objects.filter(user=user).delete()
