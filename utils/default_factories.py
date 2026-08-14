"""商家默认工厂：上海 / 南通 / 广州（幂等创建，不覆盖已有信息）。

仅供显式调用（运维脚本 / 管理命令）。工厂列表页不再自动调用，
避免新商家被预置三厂，以及删除后刷新又被重建。
"""

from apps.merchant_platform.models import Factory

# (code, name, default_description) — 仅新建时写入说明
DEFAULT_FACTORIES = (
    ('shanghai', '上海工厂', '主要做雕刻版'),
    ('nantong', '南通工厂', ''),
    ('guangzhou', '广州工厂', ''),
)

DEFAULT_FACTORY_CODES = frozenset(c[0] for c in DEFAULT_FACTORIES)


def ensure_default_factories(merchant):
    """确保商家存在预置三厂；已有同 code 记录不覆盖名称/说明。"""
    created = []
    for code, name, description in DEFAULT_FACTORIES:
        if Factory.objects.filter(merchant=merchant, code=code).exists():
            continue
        created.append(Factory.objects.create(
            merchant=merchant,
            code=code,
            name=name,
            description=description,
            is_active=True,
        ))
    return created
