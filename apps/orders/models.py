"""
订单核心模型
包含：订单主表、订单明细、状态流转日志、沟通记录、拼版记录、生产照片
"""

import uuid
import os
import re
from decimal import Decimal
from django.db import IntegrityError, models, transaction
from django.conf import settings
from django.utils import timezone
from utils.money_units import q1


def _parse_thickness_decimal(thickness):
    if thickness is None or thickness == '':
        return Decimal('0')
    try:
        return Decimal(str(thickness))
    except Exception:
        return Decimal('0')


class Order(models.Model):
    """订单主表"""
    STATUS_CHOICES = [
        ('draft', '草稿'),
        ('pending_confirm', '待确认'),
        ('design_confirmed', '设计确认并确认报价'),
        ('pending_payment', '待支付'),
        ('paid', '已支付'),
        ('in_production', '生产中'),
        ('shipped', '已发货'),
        ('received', '已收货'),
        ('info_error', '订单信息错误'),
        ('cancelled', '已取消'),
    ]
    DELIVERY_TYPE_CHOICES = [
        ('express', '快递'),
        ('flash', '跑腿'),
    ]
    PLATE_STATUS_CHOICES = [
        ('none', '未拼版'),
        ('auto_generated', '已自动拼版-待确认'),
        ('confirmed', '拼版已确认'),
        ('rejected', '拼版被驳回'),
    ]
    ORDER_TYPE_CHOICES = [
        ('normal', '正常单'),
        ('remake', '补版单'),
    ]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sn = models.CharField('订单编号', max_length=30, unique=True, blank=True)
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='orders',
        verbose_name='客户', limit_choices_to={'user_type': 'customer'}
    )
    merchant = models.ForeignKey(
        'accounts.Merchant', on_delete=models.CASCADE, related_name='orders',
        verbose_name='所属商家'
    )
    status = models.CharField('订单状态', max_length=30, choices=STATUS_CHOICES, default='draft')
    plate_status = models.CharField('拼版状态', max_length=20, choices=PLATE_STATUS_CHOICES, default='none')
    order_type = models.CharField('订单类型', max_length=20, choices=ORDER_TYPE_CHOICES, default='normal')
    total_amount = models.DecimalField('订单总金额', max_digits=12, decimal_places=1, default=0)
    urgent = models.BooleanField('是否加急', default=False)
    delivery_type = models.CharField('配送方式', max_length=20, choices=DELIVERY_TYPE_CHOICES, blank=True)
    delivery_address = models.ForeignKey(
        'accounts.Address', on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='配送地址'
    )
    factory = models.ForeignKey(
        'merchant_platform.Factory', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='orders', verbose_name='生产工厂'
    )
    special_requests = models.TextField('特殊要求备注', blank=True)
    ship_deadline = models.CharField('寄送时间', max_length=20, blank=True)
    customer_category = models.CharField('客户性质', max_length=20, blank=True)
    preset_options = models.TextField('预定义选项', default='', blank=True)
    design_assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='design_orders', verbose_name='分配的设计人员',
        limit_choices_to={'user_type': 'merchant_staff'}
    )
    production_cycle = models.PositiveIntegerField('生产周期(小时)', blank=True, null=True)
    production_started_at = models.DateTimeField('生产开始时间', blank=True, null=True)
    production_completed_at = models.DateTimeField('生产完成时间', blank=True, null=True)
    delivery_date = models.DateTimeField('预计交货时间', blank=True, null=True)
    tracking_number = models.CharField('物流单号', max_length=100, blank=True)
    tracking_company = models.CharField('快递公司', max_length=50, blank=True)
    shipped_at = models.DateTimeField('发货时间', blank=True, null=True)
    # 物流状态缓存（用于列表页快速展示，减少API调用）
    tracking_status = models.CharField('物流状态', max_length=20, blank=True, help_text='缓存最新物流状态：0运输中/1揽收/2疑难/3签收/4退签/5派件/6退回')
    tracking_last_context = models.CharField('最新物流节点', max_length=200, blank=True, help_text='最新一条物流信息摘要')
    tracking_last_update = models.DateTimeField('物流更新时间', blank=True, null=True)
    # 隐私地址发货（客户扫码填地址）
    is_private_address = models.BooleanField('隐私地址发货', default=False, help_text='客户自行扫码填写地址，系统不保存具体地址')
    express_label_image = models.ImageField('快递单照片', upload_to='express_labels/%Y/%m/', blank=True, null=True, help_text='工厂贴好预打印单后拍照上传')
    address_fill_status = models.CharField('地址填写状态', max_length=20, default='not_required', choices=[
        ('not_required', '无需填写'),
        ('pending', '待填写'),
        ('filled', '已填写'),
    ], help_text='隐私地址模式下客户填写地址的状态')
    rejection_reason = models.TextField('驳回/拒绝原因', blank=True)
    # 补版单关联信息
    original_order = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='remake_orders', verbose_name='原订单'
    )
    remake_reason = models.TextField('补版原因', blank=True)
    remake_initiator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='initiated_remake_orders', verbose_name='补版发起人'
    )
    is_submitted = models.BooleanField('是否已提交', default=False)
    # 对账关联
    statement = models.ForeignKey(
        'Statement', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='orders', verbose_name='所属对账单'
    )
    is_settled = models.BooleanField('是否已结清', default=False, help_text='对账单结清后标记为True，额度释放')
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)
    submitted_at = models.DateTimeField('提交时间', blank=True, null=True)
    
    delivery_fee = models.DecimalField('预估运费', max_digits=10, decimal_places=1, default=0, help_text='顺丰标快预估运费')
    actual_delivery_fee = models.DecimalField('实际运费', max_digits=10, decimal_places=1, default=0, blank=True, help_text='商户发货时填写的实际运费')
    delivery_factory = models.CharField('发货工厂', max_length=20, blank=True, help_text='guangzhou/nantong')
    file_uploaded_at = models.DateTimeField('客户上传文件时间', blank=True, null=True)
    customer_service_processed_at = models.DateTimeField('客服处理时间', blank=True, null=True)
    # 工厂下载时效：工厂收到通知 → 工厂下载文件
    factory_notified_at = models.DateTimeField('工厂通知时间', blank=True, null=True)
    factory_downloaded_at = models.DateTimeField('工厂下载时间', blank=True, null=True)

    class Meta:
        verbose_name = '订单'
        verbose_name_plural = '订单'
        ordering = ['-created_at']

    def __str__(self):
        return f"订单 {self.sn} [{self.get_status_display()}]"

    def save(self, *args, **kwargs):
        if self.sn:
            super().save(*args, **kwargs)
            return

        for _ in range(3):
            self.sn = self._generate_sn()
            try:
                super().save(*args, **kwargs)
                return
            except IntegrityError:
                self.sn = ''
        super().save(*args, **kwargs)

    def _customer_sn_prefix(self):
        profile = getattr(self.customer, 'customer_profile', None)
        raw_name = ''
        if profile:
            raw_name = (profile.company_name or profile.real_name or '').strip()
        raw_name = raw_name or (self.customer.get_full_name() or self.customer.username or '').strip()

        for suffix in ('有限责任公司', '股份有限公司', '有限公司', '科技有限公司', '科技', '公司'):
            raw_name = raw_name.replace(suffix, '')

        token = ''.join(re.findall(r'[A-Za-z0-9\u4e00-\u9fff]', raw_name))
        if token:
            return token.upper()[:8]

        phone = self.customer.phone or ''
        return f"KH{phone[-4:]}" if phone else 'KH'

    def _generate_sn(self):
        """Generate order number: customer abbreviation + date + daily sequence."""
        date_part = timezone.localdate().strftime('%Y%m%d')
        prefix = f"{self._customer_sn_prefix()}-{date_part}-"
        latest = (
            Order.objects
            .filter(sn__startswith=prefix)
            .order_by('-sn')
            .first()
        )
        if latest:
            try:
                seq = int(latest.sn.rsplit('-', 1)[1]) + 1
            except (IndexError, ValueError):
                seq = 1
        else:
            seq = 1
        return f"{prefix}{seq:03d}"

    def calculate_total(self):
        """计算订单总金额（含加急费+运费）"""
        total = sum(item.subtotal for item in self.items.all())
        if self.urgent:
            total = total * Decimal('1.10')
        # 加上预估运费
        total = total + self.delivery_fee
        return q1(total)

    def get_product_total(self):
        """仅产品费用（不含加急和运费）"""
        total = sum(item.subtotal for item in self.items.all())
        return q1(total)

    def get_urgent_fee(self):
        """加急费"""
        if not self.urgent:
            return q1(0)
        product_total = self.get_product_total()
        return q1(product_total * Decimal('0.10'))

    def get_amount_breakdown(self):
        """费用明细"""
        product_total = self.get_product_total()
        urgent_fee = self.get_urgent_fee()
        delivery_fee = q1(self.delivery_fee or 0)
        return {
            'product_total': product_total,
            'urgent_fee': urgent_fee,
            'delivery_fee': delivery_fee,
            'total': q1(product_total + urgent_fee + delivery_fee),
        }

    def get_ship_deadline_display(self):
        from apps.accounts.models import SHIP_DEADLINE_CHOICES
        return dict(SHIP_DEADLINE_CHOICES).get(self.ship_deadline, self.ship_deadline or '')

    def get_customer_category_display_label(self):
        from apps.accounts.models import CUSTOMER_CATEGORY_CHOICES
        return dict(CUSTOMER_CATEGORY_CHOICES).get(self.customer_category, self.customer_category or '')

    def update_total(self):
        """更新订单总金额"""
        self.total_amount = self.calculate_total()
        self.save(update_fields=['total_amount', 'updated_at'])

    def sync_items_pricing_with_red_boxes(self):
        """修正多红框订单明细的计价（历史数据/拼版后未回写时）。"""
        changed = False
        for item in self.items.all():
            if item.sync_pricing_with_red_boxes():
                changed = True
        if changed:
            self.update_total()
        return changed

    def can_cancel(self):
        """用户是否可取消（进入生产前）"""
        return self.status in ['draft', 'pending_confirm', 'design_confirmed', 'pending_payment', 'paid']

    def get_customer_progress(self):
        """
        返回客户端可视化的进度信息
        把技术状态映射为用户友好的业务进度
        """
        steps = [
            {'key': 'submitted', 'label': '已下单', 'icon': 'fa-solid fa-cart-check'},
            {'key': 'processing', 'label': '文件处理中', 'icon': 'fa-solid fa-file-code'},
            {'key': 'file_ready', 'label': '文件处理完成', 'icon': 'fa-solid fa-file-circle-check'},
            {'key': 'producing', 'label': '生产中', 'icon': 'fa-solid fa-gear'},
            {'key': 'produced', 'label': '已完成，待派送', 'icon': 'fa-solid fa-box-open'},
            {'key': 'completed', 'label': '已派送', 'icon': 'fa-solid fa-circle-check'},
        ]

        # 根据状态+附加条件确定当前步骤
        if self.status in ['draft', 'pending_confirm']:
            current_key = 'submitted'
        elif self.status in ['design_confirmed', 'pending_payment', 'paid']:
            if self.plate_status == 'confirmed':
                current_key = 'file_ready'
            else:
                current_key = 'processing'
        elif self.status == 'in_production':
            if self.production_completed_at:
                current_key = 'produced'
            else:
                current_key = 'producing'
        elif self.status in ['shipped', 'received']:
            current_key = 'completed'
        elif self.status in ['info_error', 'cancelled']:
            # 异常状态，返回已下单但标记异常
            return {'current_key': 'submitted', 'current_label': self.get_status_display(),
                    'steps': steps, 'is_abnormal': True, 'abnormal_status': self.status}
        else:
            current_key = 'submitted'

        current_idx = next((i for i, s in enumerate(steps) if s['key'] == current_key), 0)
        for i, step in enumerate(steps):
            step['done'] = i <= current_idx
            step['active'] = i == current_idx

        return {
            'current_key': current_key,
            'current_label': steps[current_idx]['label'],
            'steps': steps,
            'is_abnormal': False,
        }

    def transition_status(self, new_status, operator=None, remark=''):
        """订单状态流转，记录日志"""
        old_status = self.status
        if old_status == new_status:
            return False
        self.status = new_status
        self.save(update_fields=['status', 'updated_at'])
        OrderStatusLog.objects.create(
            order=self, from_status=old_status, to_status=new_status,
            operator=operator, remark=remark
        )
        return True

    @transaction.atomic
    def pay_with_credit(self):
        """信用额度支付（子账号扣主账号额度）"""
        from utils.credit import try_charge_credit
        ok, msg = try_charge_credit(self.customer, self.total_amount)
        if ok:
            self.transition_status('paid', operator=self.customer, remark='信用额度支付成功')
            return True, '支付成功'
        self.transition_status('pending_payment', operator=self.customer, remark='信用额度不足')
        return False, msg or '信用额度不足，订单状态变为待支付'

    def first_item_with_file(self):
        """返回第一个有文件的订单项（商户/工厂端优先制版文件）"""
        for item in self.items.all():
            if item.plate_file:
                return item
        return self.items.filter(file__isnull=False).exclude(file='').first()

    def first_customer_item(self):
        """客户端展示：优先有效果图或源文件的订单项"""
        for item in self.items.all():
            if item.preview_image or (item.file and item.file.name):
                return item
        return self.items.first()

    def get_tracking_summary(self):
        """
        获取物流摘要信息（用于列表页快速展示）
        优先使用缓存字段，如果没有缓存则返回基础信息
        """
        if not self.tracking_number:
            return None
        
        state_map = {
            '0': '运输中',
            '1': '揽件中',
            '2': '疑难件',
            '3': '已签收',
            '4': '退签',
            '5': '派件中',
            '6': '退回中',
        }
        
        return {
            'tracking_number': self.tracking_number,
            'company': self.tracking_company or '未知快递',
            'status': self.tracking_status,
            'status_label': state_map.get(self.tracking_status, '运输中'),
            'last_context': self.tracking_last_context or '',
            'last_update': self.tracking_last_update,
            'is_signed': self.tracking_status == '3',
        }

    def update_tracking_cache(self, tracking_data):
        """
        更新物流缓存字段
        tracking_data: 快递100 format_tracking_data 的返回结果
        """
        if not tracking_data:
            return
        
        self.tracking_status = tracking_data.get('state', '')
        tracks = tracking_data.get('tracks', [])
        if tracks:
            self.tracking_last_context = tracks[0].get('context', '')[:200]
        self.tracking_last_update = timezone.now()
        self.save(update_fields=['tracking_status', 'tracking_last_context', 'tracking_last_update'])

    def get_tracking_state_label(self):
        """返回物流状态的中文标签"""
        state_map = {
            '0': '运输中',
            '1': '揽件中',
            '2': '疑难件',
            '3': '已签收',
            '4': '退签',
            '5': '派件中',
            '6': '退回中',
        }
        return state_map.get(self.tracking_status, '运输中')


class OrderItem(models.Model):
    """订单明细（每个独立产品）"""
    PRODUCT_NAME_CHOICES = [
        # 腐蚀版
        ('etching_convex', '凸版（烫金版）'),
        ('etching_concave', '凹版（压纹板）'),
        ('etching_double_sided_magnesium_bump', '凹凸版（双面镁击凸）'),
        ('etching_magnesium_concave_resin_convex', '凹凸版（镁配树脂-击凸）'),
        # 雕刻版（客户下单：凸版=烫金，凹版=压纹，凹凸=烫金击凸/浮雕类）
        ('carving_flat_convex', '凸版（烫金）'),
        ('carving_flat_concave', '凹版（压纹）'),
        ('carving_relief_bump_gold', '凹凸版（烫金击凸一体）'),
        ('carving_relief_multi_bump_gold', '凹凸版（浮雕击凸）'),
        ('carving_relief_complex', '凹凸版（浮雕击凹）'),
        # 树脂版
        ('resin_mold', '树脂版-倒模树脂版'),
        ('resin_water', '树脂版-水洗树脂版'),
        # 菲林
        ('film_alignment', '菲林-对位菲林'),
        ('film_uv', '菲林-UV菲林'),
    ]
    MATERIAL_CHOICES = [
        ('magnesium', '镁'),
        ('copper', '铜'),
        ('zinc', '锌'),
        ('stainless_steel', '不锈钢'),
        ('resin', '树脂'),
        ('film', '菲林'),
    ]
    THICKNESS_CHOICES = [
        ('1.5', '1.5mm'),
        ('2.0', '2.0mm'),
        ('3.0', '3.0mm'),
        ('4.0', '4.0mm'),
        ('6.0', '6.0mm'),
        ('6.35', '6.35mm'),
        ('-', '不适用'),
    ]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(
        Order, on_delete=models.CASCADE, related_name='items',
        verbose_name='所属订单'
    )
    product_name = models.CharField('产品名称', max_length=50, choices=PRODUCT_NAME_CHOICES, default='etching_convex')
    material = models.CharField('材质', max_length=20, choices=MATERIAL_CHOICES)
    thickness = models.CharField('厚度', max_length=10, choices=THICKNESS_CHOICES)
    length_mm = models.DecimalField('长度(mm)', max_digits=10, decimal_places=1)
    width_mm = models.DecimalField('宽度(mm)', max_digits=10, decimal_places=1)
    quantity = models.PositiveIntegerField('数量', default=1)
    unit_price = models.DecimalField('单价(元/cm²)', max_digits=10, decimal_places=2, default=0)
    area = models.DecimalField('面积(cm²)', max_digits=12, decimal_places=1, default=0)
    subtotal = models.DecimalField('小计(元)', max_digits=12, decimal_places=1, default=0)
    file = models.FileField('上传文件', upload_to='order_files/%Y%m/', blank=True, null=True)
    original_file_name = models.CharField('原始文件名', max_length=255, blank=True, default='')
    file_processed = models.BooleanField('是否处理文件', default=False)
    file_standard_checked = models.BooleanField('文件符合标准（转曲/矢量）', default=False)
    is_image_file = models.BooleanField('文件是图片文件', default=False)
    preview_image = models.FileField('预览图', upload_to='previews/%Y%m/', blank=True, null=True)
    # 版类识别 + 红框数据
    plate_type = models.CharField('版类', max_length=50, blank=True, help_text='如:烫金版/压纹版/激凸版/平雕版等')
    red_box_data = models.TextField('红框识别数据', blank=True, help_text='JSON格式: [{x,y,width,height,area}]')
    red_box_previews = models.JSONField('红框预览图列表', blank=True, null=True, help_text='JSON格式: [{index, file_path, width_mm, height_mm}]')
    # 拼版批次关联（快速查询）
    plate_batch = models.ForeignKey(
        'PlateBatch', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='order_items', verbose_name='所属拼版批次'
    )
    # 制版文件（工作人员上传的处理后文件）
    plate_file = models.FileField(
        '制版文件', upload_to='plate_files/%Y%m/',
        blank=True, null=True,
        help_text='工作人员上传的处理后制版文件（PDF/AI）'
    )
    plate_file_uploaded_at = models.DateTimeField('制版文件上传时间', blank=True, null=True)
    plate_file_uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='plate_uploads', verbose_name='制版文件上传人',
        limit_choices_to={'user_type__in': ['merchant_admin', 'merchant_staff']}
    )
    # 【2026-08-07 新增】分切截图：商户手动上传，不再从制版 PDF 自动生成
    cut_screenshot = models.ImageField(
        '分切截图', upload_to='cut_screenshots/%Y%m/',
        blank=True, null=True,
        help_text='商户在制版文件页手动上传的分切截图'
    )
    # 规格组特殊要求备注（每个规格组独立）
    special_requests = models.TextField('特殊要求备注', blank=True, help_text='该规格组的特殊要求')
    # 缩放比例（金属材料上机加热会膨胀，提前缩放补偿）
    scale_ratio = models.DecimalField(
        '缩放比例(%)', max_digits=6, decimal_places=3, default=Decimal('100.000'),
        help_text='默认100%不缩放，建议99.75%补偿金属加热膨胀'
    )
    # 深度要求（常规/特殊）
    depth = models.CharField(
        '深度要求', max_length=100, blank=True, default='常规深度',
        help_text='常规深度按厚度默认；特殊深度请填写具体备注'
    )
    # 浮雕效果参数
    emboss_direction = models.CharField(
        '浮雕方向', max_length=10, blank=True, default='',
        choices=[('up', '凸起'), ('down', '凹陷')],
        help_text='雕刻版类的浮雕方向，腐蚀版不使用此字段'
    )
    emboss_strength = models.DecimalField(
        '浮雕强度', max_digits=4, decimal_places=2, blank=True, null=True,
        help_text='浮雕深度强度，范围0.5-3.0，默认1.5'
    )
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '订单明细'
        verbose_name_plural = '订单明细'

    def __str__(self):
        return f"{self.get_product_name_display()} {self.get_material_display()} {self.thickness}mm"

    def get_product_name_display(self):
        from utils.product_labels import get_product_display_name
        return get_product_display_name(self.product_name)

    def parse_red_boxes(self):
        """解析红框 JSON，返回含 length_mm/width_mm/quantity 的列表。"""
        import json
        if not self.red_box_data:
            return []
        try:
            parsed = json.loads(self.red_box_data)
        except (json.JSONDecodeError, TypeError):
            return []
        if not isinstance(parsed, list):
            return []
        boxes = []
        pt_to_mm = Decimal('25.4') / Decimal('72')
        for box in parsed:
            if not isinstance(box, dict):
                continue
            bl = Decimal(str(box.get('length_mm') or 0))
            bw = Decimal(str(box.get('width_mm') or 0))
            if bl <= 0 or bw <= 0:
                bl = Decimal(str(box.get('width') or 0)) * pt_to_mm
                bw = Decimal(str(box.get('height') or 0)) * pt_to_mm
            if bl <= 0 or bw <= 0:
                continue
            if bl < bw:
                bl, bw = bw, bl
            qty = int(box.get('quantity') or 1)
            boxes.append({
                'length_mm': q1(bl),
                'width_mm': q1(bw),
                'quantity': max(qty, 1),
            })
        return boxes

    def total_box_quantity(self):
        """红框数量合计；无红框时返回明细数量。"""
        boxes = self.parse_red_boxes()
        if boxes:
            return sum(int(b.get('quantity') or 1) for b in boxes)
        return self.quantity

    def _pricing_border_mm(self):
        from utils.pricing_tiers import is_etching_product
        if is_etching_product(self.product_name):
            thickness_val = _parse_thickness_decimal(self.thickness)
            if thickness_val >= Decimal('3.0'):
                return Decimal('10.0')
            return Decimal('5.0')
        return Decimal('20.0')

    def compute_area_from_boxes(self, boxes=None):
        """按红框列表计算面积（cm²）。"""
        boxes = boxes if boxes is not None else self.parse_red_boxes()
        if not boxes:
            return Decimal('0')
        scale = Decimal(str(self.scale_ratio or 100)) / Decimal('100')
        border = self._pricing_border_mm()
        total_area = Decimal('0')
        for box in boxes:
            bl = Decimal(str(box['length_mm'])) * scale
            bw = Decimal(str(box['width_mm'])) * scale
            bq = int(box.get('quantity') or 1)
            total_area += ((bl + border) * (bw + border)) / Decimal('100.0') * bq
        return q1(total_area)

    def refresh_red_box_quantities_from_pdf(self):
        """从 PDF 重新识别数量并合并进已有红框（不覆盖客户已确认的数量）。"""
        import json
        import logging
        logger = logging.getLogger(__name__)

        if not self.file or not getattr(self.file, 'name', None):
            return False

        try:
            from utils.pdf_processor import _get_pdf_local_path, cleanup_temp_pdf_path
            from utils.pdf_red_box import smart_extract_boxes_for_order
            from utils.red_box_merge import merge_red_box_quantities, serialize_red_boxes

            existing = [dict(b) for b in self.parse_red_boxes()]
            rel_name = self.file.name
            local_path = _get_pdf_local_path(rel_name)
            if not local_path:
                return False
            try:
                box_info = smart_extract_boxes_for_order(local_path)
            finally:
                cleanup_temp_pdf_path(local_path, rel_name)

            if not box_info or not box_info.get('boxes'):
                return False

            if existing:
                merged = merge_red_box_quantities(existing, box_info['boxes'])
            else:
                merged = box_info['boxes']

            new_json = json.dumps(serialize_red_boxes(merged), ensure_ascii=False)
            if new_json == (self.red_box_data or '').strip():
                return False
            self.red_box_data = new_json
            self.save()
            return True
        except Exception:
            logger.exception('刷新红框数量失败 item=%s', self.pk)
            return False

    def sync_pricing_with_red_boxes(self):
        """刷新红框数量并校正计价（与产品明细/源文件数据联动）。"""
        try:
            self.refresh_red_box_quantities_from_pdf()
            boxes = self.parse_red_boxes()
            if not boxes:
                return False
            expected = self.compute_area_from_boxes(boxes)
            if abs(self.area - expected) <= Decimal('0.1'):
                return False
            old_subtotal = self.subtotal
            self.save()
            return self.subtotal != old_subtotal or self.area != expected
        except Exception:
            import logging
            logging.getLogger(__name__).exception('同步红框计价失败 item=%s', self.pk)
            return False

    def save(self, *args, **kwargs):
        from utils.pricing_tiers import is_etching_product
        from utils.scale_ratio import sanitize_scale_ratio

        self.scale_ratio = sanitize_scale_ratio(self.scale_ratio)

        # 缩放比例：按实际制版尺寸计算面积
        scale = Decimal(str(self.scale_ratio or 100)) / Decimal('100')

        if is_etching_product(self.product_name):
            # ===== 腐蚀版计价逻辑 =====
            # 厚度>=3.0mm时单边+10mm版边，否则+5mm
            thickness_val = _parse_thickness_decimal(self.thickness)
            border = Decimal('10.0') if thickness_val >= Decimal('3.0') else Decimal('5.0')

            # 检查是否有红框识别数据（多框）
            boxes = self.parse_red_boxes()

            if boxes:
                # 多框：遍历所有框，每个框按厚度确定版边，分别乘数量后求和
                self.area = self.compute_area_from_boxes(boxes)
            else:
                # 单框或无框：按厚度确定版边
                length_with_border = self.length_mm * scale + border
                width_with_border = self.width_mm * scale + border
                single_area = (length_with_border * width_with_border) / Decimal('100.0')
                self.area = q1(single_area * self.quantity)
        else:
            # ===== 雕刻版/树脂版/菲林计价逻辑 =====
            boxes = self.parse_red_boxes()
            if boxes:
                self.area = self.compute_area_from_boxes(boxes)
            else:
                length_with_border = self.length_mm * scale + Decimal('20.0')
                width_with_border = self.width_mm * scale + Decimal('20.0')
                single_area = (length_with_border * width_with_border) / Decimal('100.0')
                self.area = q1(single_area * self.quantity)

        self.subtotal = q1(self.area * self.unit_price)

        update_fields = kwargs.get('update_fields')
        if update_fields is not None:
            merged = set(update_fields)
            merged.update(['area', 'subtotal', 'scale_ratio'])
            kwargs['update_fields'] = list(merged)

        super().save(*args, **kwargs)


class OrderStatusLog(models.Model):
    """订单状态流转日志"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(
        Order, on_delete=models.CASCADE, related_name='status_logs',
        verbose_name='所属订单'
    )
    from_status = models.CharField('原状态', max_length=30)
    to_status = models.CharField('新状态', max_length=30)
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='操作人'
    )
    remark = models.TextField('备注', blank=True)
    created_at = models.DateTimeField('操作时间', auto_now_add=True)

    class Meta:
        verbose_name = '状态流转日志'
        verbose_name_plural = '状态流转日志'
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.order.sn}: {self.from_status} -> {self.to_status}"


class CommunicationLog(models.Model):
    """商家-客户沟通记录"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(
        Order, on_delete=models.CASCADE, related_name='communications',
        verbose_name='所属订单'
    )
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        verbose_name='发送人'
    )
    content = models.TextField('沟通内容')
    created_at = models.DateTimeField('发送时间', auto_now_add=True)

    class Meta:
        verbose_name = '沟通记录'
        verbose_name_plural = '沟通记录'
        ordering = ['created_at']

    def __str__(self):
        return f"[{self.created_at.strftime('%m-%d %H:%M')}] {self.sender}: {self.content[:30]}"


class PlateBatch(models.Model):
    """拼版批次：一张物理大版，可包含多个订单的items（跨订单拼版）"""
    STATUS_CHOICES = [
        ('auto_generated', '系统自动生成'),
        ('confirmed', '已确认'),
        ('rejected', '已驳回'),
        ('in_production', '生产中'),
    ]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(
        'accounts.Merchant', on_delete=models.CASCADE, related_name='plate_batches',
        verbose_name='所属商家'
    )
    factory = models.ForeignKey(
        'merchant_platform.Factory', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='plate_batches', verbose_name='生产工厂'
    )
    # 分组维度：同产品+同材质+同厚度才能拼到一张版
    product_name = models.CharField('产品类型', max_length=50, blank=True)
    material = models.CharField('材质', max_length=50, blank=True)
    thickness = models.CharField('厚度', max_length=20, blank=True)
    # 板材规格
    plate_spec_name = models.CharField('板材规格', max_length=50, blank=True)
    plate_width = models.FloatField('板材宽度(mm)', default=0)
    plate_height = models.FloatField('板材高度(mm)', default=0)
    # 布局数据
    layout_data = models.TextField('拼版布局数据', default='', blank=True)
    layout_image = models.ImageField('拼版效果图', upload_to='plate_layouts/%Y%m/', blank=True, null=True)
    production_pdf = models.FileField('生产PDF文件', upload_to='plate_layouts/%Y%m/', blank=True, null=True)
    usage_rate = models.FloatField('材料利用率(%)', blank=True, null=True)
    status = models.CharField('状态', max_length=20, choices=STATUS_CHOICES, default='auto_generated')
    designer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='designed_plate_batches', verbose_name='设计师'
    )
    designer_note = models.TextField('设计师备注', blank=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '拼版批次'
        verbose_name_plural = '拼版批次'
        ordering = ['-created_at']

    def __str__(self):
        return f"拼版批次 {self.id.hex[:8]} ({self.plate_spec_name})"

    def get_product_name_display(self):
        from utils.product_labels import get_product_display_name
        return get_product_display_name(self.product_name)


class PlateBatchItem(models.Model):
    """拼版批次中的具体项目（关联到订单明细；智能拼版本地上传件允许订单为空）"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    plate_batch = models.ForeignKey(
        PlateBatch, on_delete=models.CASCADE, related_name='items',
        verbose_name='所属拼版批次'
    )
    order = models.ForeignKey(
        Order, on_delete=models.CASCADE, related_name='plate_batch_items',
        verbose_name='所属订单', null=True, blank=True,
    )
    order_item = models.ForeignKey(
        OrderItem, on_delete=models.CASCADE, related_name='plate_batch_items',
        verbose_name='订单明细', null=True, blank=True,
    )
    # 智能拼版（本地上传）来源文件名；无法关联订单时凭此追溯
    source_filename = models.CharField('来源文件名', max_length=255, blank=True, default='')
    x = models.FloatField('X坐标(mm)', default=0)
    y = models.FloatField('Y坐标(mm)', default=0)
    width = models.FloatField('放置宽度(mm)', default=0)
    height = models.FloatField('放置高度(mm)', default=0)
    rotation = models.IntegerField('旋转角度', default=0, help_text='0或90')
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '拼版批次项目'
        verbose_name_plural = '拼版批次项目'

    def __str__(self):
        label = self.order.sn if self.order_id else (self.source_filename or '未关联')
        return f"{label} -> {self.plate_batch.id.hex[:8]}"


class PlateLayout(models.Model):
    """拼版记录（设计岗使用）【兼容旧数据，逐步迁移到PlateBatch】"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.OneToOneField(
        Order, on_delete=models.CASCADE, related_name='plate_layout',
        verbose_name='所属订单'
    )
    layout_data = models.TextField('拼版布局数据', default='', blank=True)
    layout_file = models.FileField('拼版文件', upload_to='plate_layouts/%Y%m/', blank=True, null=True)
    material_usage_rate = models.FloatField('材料利用率(%)', blank=True, null=True)
    designer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='设计师'
    )
    designer_note = models.TextField('设计师备注', blank=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '拼版记录(旧)'
        verbose_name_plural = '拼版记录(旧)'

    def __str__(self):
        return f"拼版 - 订单 {self.order.sn}"


class ProductionPhoto(models.Model):
    """生产/质检照片"""
    PHOTO_TYPE_CHOICES = [
        ('front', '成品正面'),
        ('inspection', '检测结果'),
        ('express_receipt', '快递单照片'),
        ('delivery_photo', '派送照片'),
        ('production', '生产实物照片'),
        ('finished', '成品照片'),
    ]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(
        Order, on_delete=models.CASCADE, related_name='production_photos',
        verbose_name='所属订单'
    )
    # 【2026-08-07 新增】按行（订单明细）上传的成品照片；为空表示老的整单照片
    order_item = models.ForeignKey(
        'OrderItem', on_delete=models.CASCADE, related_name='finished_photos',
        verbose_name='所属订单明细', blank=True, null=True,
    )
    photo_type = models.CharField('照片类型', max_length=20, choices=PHOTO_TYPE_CHOICES)
    image = models.ImageField('图片', upload_to='production_photos/%Y%m/')
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        verbose_name='上传人'
    )
    uploaded_at = models.DateTimeField('上传时间', auto_now_add=True)

    class Meta:
        verbose_name = '生产照片'
        verbose_name_plural = '生产照片'

    def __str__(self):
        return f"{self.get_photo_type_display()} - {self.order.sn}"


class DeliveryExtension(models.Model):
    """交货时间延长记录"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(
        Order, on_delete=models.CASCADE, related_name='delivery_extensions',
        verbose_name='所属订单'
    )
    original_date = models.DateTimeField('原交货时间', blank=True, null=True)
    new_date = models.DateTimeField('新交货时间', blank=True, null=True)
    reason = models.TextField('延长原因', blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='created_delivery_extensions', verbose_name='操作人'
    )
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '交货延期记录'
        verbose_name_plural = '交货延期记录'
        ordering = ['-created_at']

    def __str__(self):
        return f"延期 {self.order.sn}: {self.original_date} -> {self.new_date}"


class Statement(models.Model):
    """月度/周期对账单"""
    STATUS_CHOICES = [
        ('pending', '待对账'),
        ('confirmed', '已确认'),
        ('paid', '已付款'),
        ('settled', '已结清'),
    ]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sn = models.CharField('对账单号', max_length=30, unique=True, blank=True)
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='statements',
        verbose_name='客户'
    )
    merchant = models.ForeignKey(
        'accounts.Merchant', on_delete=models.CASCADE, related_name='statements',
        verbose_name='所属商家'
    )
    period_start = models.DateField('账单周期开始')
    period_end = models.DateField('账单周期结束')
    total_amount = models.DecimalField('账单总金额', max_digits=12, decimal_places=1, default=0)
    status = models.CharField('对账状态', max_length=20, choices=STATUS_CHOICES, default='pending')
    confirmed_at = models.DateTimeField('客户确认时间', blank=True, null=True)
    paid_at = models.DateTimeField('客户付款时间', blank=True, null=True)
    settled_at = models.DateTimeField('结清时间', blank=True, null=True)
    settled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='settled_statements', verbose_name='结清操作人'
    )
    remark = models.TextField('备注', blank=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '对账单'
        verbose_name_plural = '对账单'
        ordering = ['-created_at']

    def __str__(self):
        return f"对账单 {self.sn} [{self.get_status_display()}]"

    def save(self, *args, **kwargs):
        if not self.sn:
            self.sn = self._generate_sn()
        super().save(*args, **kwargs)

    def _generate_sn(self):
        from datetime import datetime
        prefix = datetime.now().strftime('%Y%m%d')
        suffix = uuid.uuid4().hex[:6].upper()
        return f"S{prefix}{suffix}"

    def calculate_total(self):
        total = sum(o.total_amount for o in self.orders.all())
        return q1(total)

    def update_total(self):
        self.total_amount = self.calculate_total()
        self.save(update_fields=['total_amount', 'updated_at'])


class OrderComplaint(models.Model):
    """
    订单投诉
    客户在订单任何环节均可发起投诉
    """
    STATUS_CHOICES = [
        ('pending', '待处理'),
        ('processing', '处理中'),
        ('resolved', '已解决'),
        ('rejected', '已驳回'),
    ]
    COMPLAINT_TYPE_CHOICES = [
        # 文件/设计问题
        ('file_blur', '糊版'),
        ('file_broken', '断线'),
        ('file_type_confusion', '版类混淆'),
        ('file_scale_missing', '扩缩遗漏'),
        ('file_thickness_wrong', '厚度错误'),
        ('file_material_wrong', '材料错误'),
        ('file_direction_wrong', '方向/镜像错误'),
        ('file_content_missing', '内容缺失'),
        ('file_size_wrong', '尺寸错误'),
        ('file_line_width', '线宽不足'),
        ('file_color_mode', '颜色模式错误'),
        ('file_layout_wrong', '拼版错误'),
        ('file_version_wrong', '版本错误'),
        ('file_note_missing', '注释遗漏'),
        # 生产问题
        ('prod_blur', '糊版（生产）'),
        ('prod_broken', '断线（生产）'),
        ('prod_film_issue', '菲林问题'),
        ('prod_depth_uneven', '深度不均'),
        ('prod_resin_residual', '树脂残留'),
        ('prod_surface_scratch', '版面划痕/剐蹭'),
        ('prod_surface_uneven', '版面不平'),
        ('prod_oxidation', '版面氧化/生锈'),
        ('prod_exposure_under', '曝光不足'),
        ('prod_exposure_over', '曝光过度'),
        ('prod_edge_chipping', '雕刻崩边'),
        ('prod_pattern_rough', '图案坡度锯齿'),
        ('prod_demolding', '去膜不净'),
        ('prod_cleaning_damage', '清洗损伤'),
        ('prod_machine_fault', '机器故障'),
        ('prod_temp_humidity', '温湿度异常'),
        # 物流/时效
        ('shipping_delay', '发货延迟'),
        ('shipping_damage', '运输损坏'),
        ('shipping_lost', '物流丢失'),
        ('shipping_wrong', '发错货物'),
        # 其他
        ('other', '其他问题'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(
        Order, on_delete=models.CASCADE, related_name='complaints',
        verbose_name='关联订单'
    )
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='complaints', verbose_name='投诉客户'
    )
    # 投诉内容
    complaint_type = models.CharField('投诉类型', max_length=50, choices=COMPLAINT_TYPE_CHOICES, default='other')
    description = models.TextField('投诉描述')
    # 投诉图片（最多3张；表单一次多选上传，单张≤10MB）
    image1 = models.ImageField('投诉图片1', upload_to='complaints/%Y%m/', blank=True, null=True)
    image2 = models.ImageField('投诉图片2', upload_to='complaints/%Y%m/', blank=True, null=True)
    image3 = models.ImageField('投诉图片3', upload_to='complaints/%Y%m/', blank=True, null=True)
    # 处理结果
    status = models.CharField('处理状态', max_length=20, choices=STATUS_CHOICES, default='pending')
    merchant_remark = models.TextField('商家处理备注', blank=True)
    resolved_at = models.DateTimeField('处理时间', blank=True, null=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='resolved_complaints',
        verbose_name='处理人'
    )
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '订单投诉'
        verbose_name_plural = '订单投诉'
        ordering = ['-created_at']

    def __str__(self):
        return f"投诉 {self.order.sn} [{self.get_status_display()}]"


class OrderUploadTask(models.Model):
    """客户下单时的 PDF 上传异步处理任务"""
    STATUS_CHOICES = [
        ('pending', '待处理'),
        ('processing', '处理中'),
        ('done', '已完成'),
        ('failed', '失败'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='upload_tasks', verbose_name='用户',
        limit_choices_to={'user_type': 'customer'}
    )
    file_path = models.CharField('文件路径', max_length=500)
    original_name = models.CharField('原始文件名', max_length=255)
    status = models.CharField('状态', max_length=20, choices=STATUS_CHOICES, default='pending')
    result = models.JSONField('识别结果', blank=True, null=True)
    error = models.TextField('错误信息', blank=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '订单上传任务'
        verbose_name_plural = '订单上传任务'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'status']),
            models.Index(fields=['created_at']),
        ]

    def __str__(self):
        return f"{self.original_name} [{self.get_status_display()}]"


class PlaceOrderDraft(models.Model):
    """客户单页下单草稿（跨会话恢复）"""
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='place_order_draft',
        verbose_name='用户',
        limit_choices_to={'user_type': 'customer'},
    )
    draft_sn = models.CharField('暂定订单号', max_length=30, blank=True, default='', db_index=True)
    payload = models.JSONField('草稿数据', default=dict, blank=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '下单草稿'
        verbose_name_plural = '下单草稿'

    def __str__(self):
        return f"下单草稿 {self.draft_sn or self.user_id}"


class OrderSourceBatchDownload(models.Model):
    """商家批量下载客户源文件的合并包记录（不存 zip 实体，按 order_ids 现打现下）"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(
        'accounts.Merchant', on_delete=models.CASCADE,
        related_name='source_batch_downloads', verbose_name='所属商家',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='source_batch_downloads',
        verbose_name='操作人',
    )
    order_ids = models.JSONField('订单ID列表', default=list)
    order_sns = models.TextField('订单号摘要', blank=True)
    file_count = models.PositiveIntegerField('源文件数', default=0)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '源文件批量下载记录'
        verbose_name_plural = '源文件批量下载记录'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['merchant', '-created_at']),
        ]

    def __str__(self):
        return f"批量下载 {self.created_at:%Y-%m-%d %H:%M} ({self.file_count} 文件)"
