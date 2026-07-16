"""商户端订单改单策略：按订单阶段限制可改字段。"""

from dataclasses import dataclass


@dataclass
class MerchantEditPolicy:
    can_cancel: bool = False
    can_edit_order_notes: bool = False
    can_edit_item_notes: bool = False
    can_edit_depth: bool = False
    can_edit_delivery: bool = False
    can_edit_urgent: bool = False
    stage_label: str = ''

    @property
    def can_edit_any(self):
        return any([
            self.can_cancel,
            self.can_edit_order_notes,
            self.can_edit_item_notes,
            self.can_edit_depth,
            self.can_edit_delivery,
            self.can_edit_urgent,
        ])


def get_merchant_edit_policy(order):
    """
    按订单阶段返回商户可执行的改单能力。

    - 文件处理前/中：可取消、改地址/加急/备注/深度
    - 生产中：仅文字类小改（备注、深度）
    - 已发货/已收货：仅备注（供客服记录协商结果）
    """
    status = order.status
    if status == 'cancelled':
        return MerchantEditPolicy(stage_label='订单已取消')

    shipped_or_done = status in ('shipped', 'received')
    in_production = status == 'in_production'
    processing = status in (
        'pending_confirm', 'design_confirmed', 'pending_payment', 'paid', 'info_error',
    )

    if shipped_or_done:
        return MerchantEditPolicy(
            can_edit_order_notes=True,
            can_edit_item_notes=True,
            stage_label='已发货/已完成：仅可修改备注（供客服记录与客户协商结果）',
        )

    if in_production:
        return MerchantEditPolicy(
            can_edit_order_notes=True,
            can_edit_item_notes=True,
            can_edit_depth=True,
            stage_label='生产中：仅可修改备注、深度等文字信息（不可改文件/尺寸/取消）',
        )

    if processing:
        can_cancel = (
            not order.production_started_at
            and status not in ('cancelled',)
        )
        return MerchantEditPolicy(
            can_cancel=can_cancel,
            can_edit_order_notes=True,
            can_edit_item_notes=True,
            can_edit_depth=True,
            can_edit_delivery=True,
            can_edit_urgent=True,
            stage_label='文件处理阶段：可取消订单或修改地址/加急/备注/深度',
        )

    return MerchantEditPolicy(stage_label='当前状态不支持改单')
