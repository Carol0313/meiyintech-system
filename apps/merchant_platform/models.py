"""
商户平台模型
包含：工厂信息
"""

import uuid
from django.db import models


class Factory(models.Model):
    """工厂信息"""
    FACTORY_CODE_CHOICES = [
        ('guangzhou', '广州'),
        ('nantong', '南通'),
        ('foshan', '佛山'),
        ('shanghai', '上海'),
    ]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(
        'accounts.Merchant', on_delete=models.CASCADE, related_name='factories',
        verbose_name='所属商家'
    )
    name = models.CharField('工厂名称', max_length=200)
    code = models.CharField(
        '工厂代码', max_length=20, choices=FACTORY_CODE_CHOICES, blank=True,
        help_text='与发货工厂一致，用于运费计算与权限划分',
    )
    address = models.TextField('工厂地址', blank=True)
    contact_person = models.CharField('联系人', max_length=50, blank=True)
    contact_phone = models.CharField('联系电话', max_length=20, blank=True)
    description = models.TextField(
        '工厂说明', blank=True,
        help_text='如产能方向、主要版类等，供生产人员核对',
    )
    is_active = models.BooleanField('是否启用', default=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '工厂'
        verbose_name_plural = '工厂'

    def __str__(self):
        return f"{self.name} ({self.merchant.name})"


class FactoryEquipmentStatus(models.Model):
    """工厂设备运行状态"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    factory = models.OneToOneField(
        Factory, on_delete=models.CASCADE, related_name='equipment_status',
        verbose_name='所属工厂'
    )
    status_text = models.CharField('设备状态', max_length=200, default='一切正常')
    notes = models.TextField('备注', blank=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '工厂设备状态'
        verbose_name_plural = '工厂设备状态'

    def __str__(self):
        return f"{self.factory.name} - {self.status_text}"


class FactoryInventory(models.Model):
    """工厂库存/物料"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    factory = models.ForeignKey(
        Factory, on_delete=models.CASCADE, related_name='inventories',
        verbose_name='所属工厂'
    )
    name = models.CharField('名称', max_length=100)
    category = models.CharField('分类', max_length=50, blank=True)
    quantity = models.CharField('数量', max_length=50, blank=True)
    unit = models.CharField('单位', max_length=20, blank=True)
    notes = models.TextField('备注', blank=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '工厂库存'
        verbose_name_plural = '工厂库存'
        ordering = ['-updated_at']

    def __str__(self):
        return f"{self.factory.name} - {self.name}"
