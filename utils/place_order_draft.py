"""Helpers for customer place-order draft persistence."""

import re

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.orders.models import Order, PlaceOrderDraft


def draft_has_content(payload):
    if not payload or not isinstance(payload, dict):
        return False
    groups = payload.get('spec_groups') or []
    if not isinstance(groups, list):
        groups = []
    for g in groups:
        if not isinstance(g, dict):
            continue
        if g.get('recognized_files') or g.get('recognizedFiles'):
            return True
        if g.get('pending_files') or g.get('pendingFiles'):
            return True
        if (g.get('product_name') or '').strip():
            return True
        if (g.get('special_requests') or '').strip():
            return True
        if (g.get('depth_note') or '').strip():
            return True
    order_note = (payload.get('special_requests') or '').strip()
    if order_note:
        return True
    return False


def _customer_sn_prefix(user):
    profile = getattr(user, 'customer_profile', None)
    raw_name = ''
    if profile:
        raw_name = (profile.company_name or profile.real_name or '').strip()
    raw_name = raw_name or (user.get_full_name() or user.username or '').strip()

    for suffix in ('有限责任公司', '股份有限公司', '有限公司', '科技有限公司', '科技', '公司'):
        raw_name = raw_name.replace(suffix, '')

    token = ''.join(re.findall(r'[A-Za-z0-9\u4e00-\u9fff]', raw_name))
    if token:
        return token.upper()[:8]

    phone = getattr(user, 'phone', '') or ''
    return f'KH{phone[-4:]}' if phone else 'KH'


def generate_draft_sn(user):
    """与正式订单同规则生成暂定单号，避开已有 Order / Draft 占用。"""
    date_part = timezone.localdate().strftime('%Y%m%d')
    prefix = f'{_customer_sn_prefix(user)}-{date_part}-'
    used = set(
        Order.objects.filter(sn__startswith=prefix).values_list('sn', flat=True)
    )
    used.update(
        PlaceOrderDraft.objects.filter(draft_sn__startswith=prefix)
        .exclude(user=user)
        .values_list('draft_sn', flat=True)
    )
    seq = 1
    while True:
        candidate = f'{prefix}{seq:03d}'
        if candidate not in used:
            return candidate
        seq += 1
        if seq > 9999:
            return f'{prefix}{timezone.now().strftime("%H%M%S")}'


def get_place_order_draft(user):
    try:
        draft = PlaceOrderDraft.objects.get(user=user)
    except PlaceOrderDraft.DoesNotExist:
        return None
    if not draft.draft_sn and not draft_has_content(draft.payload):
        draft.delete()
        return None
    return draft


@transaction.atomic
def ensure_place_order_draft(user):
    """确保当前用户有草稿壳与暂定订单号（可无内容）。"""
    draft, created = PlaceOrderDraft.objects.select_for_update().get_or_create(
        user=user,
        defaults={'payload': {}, 'draft_sn': ''},
    )
    if not draft.draft_sn:
        for _ in range(5):
            draft.draft_sn = generate_draft_sn(user)
            try:
                draft.save(update_fields=['draft_sn', 'updated_at'])
                break
            except IntegrityError:
                draft.draft_sn = ''
        if not draft.draft_sn:
            draft.draft_sn = generate_draft_sn(user)
            draft.save(update_fields=['draft_sn', 'updated_at'])
    return draft


def save_place_order_draft(user, payload):
    draft = ensure_place_order_draft(user)
    if not draft_has_content(payload):
        # 保留暂定单号壳，清空内容
        draft.payload = {}
        draft.save(update_fields=['payload', 'updated_at'])
        return draft
    payload = dict(payload)
    payload['draft_sn'] = draft.draft_sn
    draft.payload = payload
    draft.save(update_fields=['payload', 'updated_at'])
    return draft


def clear_place_order_draft(user):
    PlaceOrderDraft.objects.filter(user=user).delete()


def claim_draft_sn_for_order(user, preferred_sn=''):
    """提交时优先占用草稿暂定单号；用完后清除草稿。"""
    draft = get_place_order_draft(user)
    sn = ''
    if draft and draft.draft_sn:
        sn = draft.draft_sn
    elif (preferred_sn or '').strip():
        sn = preferred_sn.strip()
    if sn and Order.objects.filter(sn=sn).exists():
        sn = ''
    clear_place_order_draft(user)
    return sn
