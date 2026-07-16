"""??????/?????? + ????????????"""
from decimal import Decimal

from django.db import transaction

from apps.accounts.models import CustomerProfile


def get_billing_profile(user):
    """????????? CustomerProfile??????????"""
    if not user:
        return None
    return user.get_effective_customer_profile()


def lock_billing_profile(user) -> CustomerProfile:
    profile = get_billing_profile(user)
    if not profile:
        raise ValueError('?????')
    return CustomerProfile.objects.select_for_update().get(pk=profile.pk)


@transaction.atomic
def try_charge_credit(user, amount) -> tuple:
    """
    ?????????
    ?? (success: bool, message: str)
    """
    amount = Decimal(str(amount)).quantize(Decimal('0.01'))
    if amount <= 0:
        return True, '????'
    try:
        profile = lock_billing_profile(user)
    except ValueError as exc:
        return False, str(exc)
    if profile.credit_remaining < amount:
        return False, '??????'
    profile.credit_used += amount
    profile.save(update_fields=['credit_used'])
    return True, 'ok'


@transaction.atomic
def release_credit(user, amount):
    """????????????? profile ? None?"""
    amount = Decimal(str(amount)).quantize(Decimal('0.01'))
    if amount <= 0:
        return get_billing_profile(user)
    try:
        profile = lock_billing_profile(user)
    except ValueError:
        return None
    profile.credit_used -= amount
    if profile.credit_used < 0:
        profile.credit_used = Decimal('0')
    profile.save(update_fields=['credit_used'])
    return profile


@transaction.atomic
def retry_pending_payment_order(order, operator):
    """
    待支付订单重新扣款并放行生产（方案 A）。
    先扣额度，成功后再改为「已支付」；失败则保持待支付。
    返回 (success: bool, message: str)
    """
    if order.status != 'pending_payment':
        return False, '仅「待支付」订单可执行重新扣款'

    amount = Decimal(str(order.total_amount)).quantize(Decimal('0.01'))
    ok, charge_msg = try_charge_credit(order.customer, amount)
    if not ok:
        billing = get_billing_profile(order.customer)
        remaining = billing.credit_remaining if billing else Decimal('0')
        return False, (
            f'{charge_msg or "信用额度不足"}。'
            f'本单 ¥{amount}，客户当前剩余额度 ¥{remaining}'
        )

    order.transition_status(
        'paid',
        operator=operator,
        remark='财务确认额度到账，重新扣款放行',
    )

    try:
        from utils.plate_layout import auto_generate_plate_layout_for_order
        auto_generate_plate_layout_for_order(order)
        order.plate_status = 'auto_generated'
        order.save(update_fields=['plate_status'])
    except Exception:
        import logging
        logging.getLogger(__name__).exception(
            '待支付放行后自动拼版失败 order=%s', order.sn,
        )

    billing = get_billing_profile(order.customer)
    remaining = billing.credit_remaining if billing else Decimal('0')
    return True, f'扣款成功，订单已进入生产流程。客户剩余额度 ¥{remaining}'
