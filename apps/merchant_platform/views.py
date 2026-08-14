"""
商户平台视图
包含：首页、客户管理、工厂管理、商品规格、订单管理、拼版工具、权限与子账号
"""

import json
import logging
import os
import re
import tempfile
import uuid
import zipfile
from datetime import timedelta
from decimal import Decimal
from django.conf import settings
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import FileResponse, HttpResponse, JsonResponse
from django.db import transaction, models
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.decorators.csrf import ensure_csrf_cookie
from django.core.paginator import Paginator
from django.core.files.storage import default_storage
from apps.accounts.models import User, CustomerProfile, Merchant, StaffProfile, Role, MerchantLoginLog
from apps.accounts.user_utils import safe_get_related

logger = logging.getLogger(__name__)
from apps.orders.models import Order, OrderItem, CommunicationLog, OrderStatusLog, PlateLayout, PlateBatch, PlateBatchItem, ProductionPhoto, Statement, DeliveryExtension, OrderComplaint, OrderSourceBatchDownload
from apps.products.models import ProductSpec, CustomSpecRequest
from .models import Factory, FactoryEquipmentStatus, FactoryInventory
from utils.plate_layout import calculate_plate_layout, calculate_plate_layout_rectpack, auto_generate_plate_layout_for_order
from .permissions import (
    staff_permission, staff_has_permission,
    deny_unless_factory_access, deny_unless_order_factory_access,
)
from utils.factory_access import get_staff_accessible_factories, staff_can_access_factory
from utils.order_factory import apply_factory_to_order
from utils.merchant_context import resolve_merchant_for_user
from utils.default_factories import DEFAULT_FACTORY_CODES
from utils.money_units import q1
from apps.accounts.models import SHIP_DEADLINE_CHOICES, CUSTOMER_CATEGORY_CHOICES, INVOICE_TYPE_CHOICES

CS_UNPROCESSED_STATUSES = ['pending_confirm', 'design_confirmed', 'pending_payment', 'paid']


def mark_customer_service_processed_by_download(order):
    """Downloading customer source files means staff has taken over the order."""
    if order.status in CS_UNPROCESSED_STATUSES and not order.customer_service_processed_at:
        order.customer_service_processed_at = timezone.now()
        order.save(update_fields=['customer_service_processed_at'])


def _order_items_with_source_files(order):
    """订单下有客户源文件的明细，按创建时间排序。"""
    return list(order.items.filter(file__isnull=False).exclude(file='').order_by('created_at', 'id'))


def _write_order_source_files_to_zip(zf, order, items, folder_prefix=None):
    """
    将订单源文件写入 zip。
    folder_prefix 非空时写入 {prefix}/{序号}_{basename}，否则 {序号}_{basename}。
    返回写入文件数。
    """
    from utils.plate_type_rules import build_order_item_download_basename
    count = 0
    for index, item in enumerate(items, start=1):
        name = build_order_item_download_basename(order, item)
        arcname = f'{index:02d}_{name}'
        if folder_prefix:
            arcname = f'{folder_prefix}/{arcname}'
        with item.file.open('rb') as source:
            zf.writestr(arcname, source.read())
        count += 1
    return count


def _build_orders_source_zip_response(orders, zip_filename, request_user=None, merchant=None, create_record=False):
    """
    将多个订单的源文件打成一个 zip 并返回 FileResponse。
    create_record=True 时写入 OrderSourceBatchDownload。
    无可下载文件时返回 None。
    """
    packed = []
    for order in orders:
        items = _order_items_with_source_files(order)
        if items:
            packed.append((order, items))
    if not packed:
        return None

    tmp = tempfile.TemporaryFile()
    try:
        file_count = 0
        with zipfile.ZipFile(tmp, mode='w', compression=zipfile.ZIP_DEFLATED) as zf:
            for order, items in packed:
                folder = order.sn or str(order.id)
                file_count += _write_order_source_files_to_zip(zf, order, items, folder_prefix=folder)

        for order, _items in packed:
            if order.status == 'in_production' and order.factory_notified_at and not order.factory_downloaded_at:
                order.factory_downloaded_at = timezone.now()
                order.save(update_fields=['factory_downloaded_at'])
            mark_customer_service_processed_by_download(order)

        if create_record and merchant is not None:
            OrderSourceBatchDownload.objects.create(
                merchant=merchant,
                created_by=request_user if getattr(request_user, 'is_authenticated', False) else None,
                order_ids=[str(order.id) for order, _ in packed],
                order_sns=','.join(order.sn or str(order.id) for order, _ in packed),
                file_count=file_count,
            )

        tmp.seek(0)
        return FileResponse(tmp, as_attachment=True, filename=zip_filename, content_type='application/zip')
    except Exception:
        tmp.close()
        raise


def merchant_required(view_func):
    """商家管理员权限装饰器"""
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            messages.error(request, '请先登录商家账号')
            return redirect('login')
        if request.user.user_type not in ('merchant_admin', 'merchant_staff'):
            return render(request, 'common/account_unauthorized.html', {
                'message': '请先登录商家账号',
                'can_logout': True,
            })
        # 账号必须激活且已审核
        if not request.user.is_active or not request.user.is_approved:
            return render(request, 'common/account_unauthorized.html', {
                'message': '账号未启用或未审核通过，请联系管理员处理。',
                'can_logout': True,
            })
        # 商家管理员 / 员工：统一解析当前操作商家
        merchant = resolve_merchant_for_user(request.user)
        if request.user.user_type == 'merchant_admin' and not merchant:
            return render(request, 'common/account_unauthorized.html', {
                'message': '您没有关联的商家，请联系平台管理员处理。',
                'can_logout': True,
            })
        if request.user.user_type == 'merchant_staff':
            profile = safe_get_related(request.user, 'staff_profile')
            if not profile or not profile.is_active:
                return render(request, 'common/account_unauthorized.html', {
                    'message': '您的员工账号未启用，请联系商家管理员处理。',
                    'can_logout': True,
                })
            if not merchant:
                return render(request, 'common/account_unauthorized.html', {
                    'message': '您的员工账号未启用，请联系商家管理员处理。',
                    'can_logout': True,
                })
        # 商家必须处于已通过状态（冻结/拒绝/待审核均不可访问）
        if not merchant or merchant.status != 'approved':
            return render(request, 'common/account_unauthorized.html', {
                'message': '商家未通过审核或已被冻结，暂无法访问后台。',
                'can_logout': True,
            })
        return view_func(request, *args, **kwargs)
    return wrapper


def merchant_admin_required(view_func):
    """仅商家总管理员（须先通过 merchant_required 校验）"""
    @merchant_required
    def wrapper(request, *args, **kwargs):
        if request.user.user_type != 'merchant_admin':
            messages.error(request, '仅商家管理员可操作')
            return redirect('merchant_dashboard')
        return view_func(request, *args, **kwargs)
    wrapper.__name__ = view_func.__name__
    return wrapper


def get_merchant(request):
    """获取当前用户关联的商家"""
    return resolve_merchant_for_user(request.user)



# ==================== 商家首页 ====================

# 制版行业每日一句小知识
DAILY_TIPS = [
    "腐蚀版的最细线条建议不小于0.12mm，否则晒版时容易断线。",
    "烫金版使用阴片，压纹版使用阳片，下单时务必确认清楚。",
    "镁版密度仅为1.74g/cm³，比铜版轻70%，适合大面积烫金。",
    "雕刻版的拼版间距通常比腐蚀版大5mm，以确保CNC雕刻时不会互相干扰。",
    "树脂版水洗工艺比倒模工艺更环保，但耐印率略低约15%。",
    "菲林输出前必须确认文件已转曲，否则字体替换会导致跑位。",
    "浮雕版（多层次）的最小间隙建议不小于0.10mm，避免雕刻时崩边。",
    "加急订单建议提前与工厂确认排期，避免与其他订单冲突导致延误。",
    "制版文件推荐使用AI 3.0格式保存，兼容性最佳且不易丢数据。",
    "红框尺寸识别可以帮助设计师更准确地计算实际制版面积，减少误差。",
    "不同厚度的版材拼版时，间距应增加至20mm以上，防止压印时互相影响。",
    "平雕版与浮雕版的价格差异主要取决于雕刻深度、层次数量和材质。",
    "铜版导热性优于镁版，适合高速烫金机长时间连续作业。",
    "订单文件上传前建议先进行PDF预检，确保单色K100%，避免四色黑。",
    "信用额度支付可以帮助大客户简化流程，月底统一对账更方便。",
    "6.35mm厚度的镁版常用于深压纹，压印深度可达2-3mm。",
    "菲林对位时需要保留角线，裁切后角线宽度不应小于0.5mm。",
    "腐蚀版在显影后要仔细检查是否有砂眼，可用红墨水补涂修复。",
    "雕刻版的刀具直径最小可达0.1mm，但过细容易崩刀，建议0.2mm以上。",
    "版材存放应避免潮湿环境，镁版在湿度>70%时容易氧化发黑。",
    "补版单无需重新支付，系统会自动关联原订单的拼版数据。",
    "烫金温度建议控制在140-180℃之间，过高会导致烫金纸粘版。",
    "UV菲林与普通对位菲林的区别在于UV菲林需要更高的线条对比度。",
    "激凸版的内角线距离图案不足10mm时，建议保留5mm安全间距。",
    "不锈钢版耐腐蚀性最佳，适合化妆品、食品等高标准包装烫金。",
]


def get_daily_tip():
    """根据日期获取每日一句（每天固定一句，全年循环）"""
    from datetime import date
    day_index = date.today().toordinal()
    return DAILY_TIPS[day_index % len(DAILY_TIPS)]


@login_required
@merchant_required
def merchant_dashboard(request):
    """业务看板：当日订单/金额、制版数据（可按时段）与订单流转概览"""
    from datetime import timedelta
    from django.db.models import Sum, Count
    from utils.pricing_tiers import is_etching_product

    merchant = get_merchant(request)
    today = timezone.now().date()
    submitted = merchant.orders.filter(is_submitted=True)

    # ---- 今日 KPI ----
    today_orders = submitted.filter(created_at__date=today)
    today_order_count = today_orders.count()
    today_amount = today_orders.aggregate(s=Sum('total_amount'))['s'] or 0
    today_plate_count = OrderItem.objects.filter(order__in=today_orders).aggregate(
        s=Sum('quantity')
    )['s'] or 0

    # ---- 商家整体制版数据（按时段：下单日 created_at）----
    plate_range = request.GET.get('plate_range', 'month')
    if plate_range == 'today':
        plate_start, plate_end = today, today
    elif plate_range == 'week':
        plate_start, plate_end = today - timedelta(days=today.weekday()), today
    elif plate_range == 'year':
        plate_start, plate_end = today.replace(month=1, day=1), today
    elif plate_range == 'all':
        plate_start, plate_end = None, None
    else:
        plate_range = 'month'
        plate_start, plate_end = today.replace(day=1), today

    plate_orders = submitted.exclude(status='cancelled')
    if plate_start is not None:
        plate_orders = plate_orders.filter(
            created_at__date__gte=plate_start,
            created_at__date__lte=plate_end,
        )
    plate_items = OrderItem.objects.filter(order__in=plate_orders)
    plate_total_amount = plate_items.aggregate(s=Sum('subtotal'))['s'] or Decimal('0')
    plate_etching_area = Decimal('0')
    plate_carving_area = Decimal('0')
    for row in plate_items.values('product_name').annotate(total_area=Sum('area')):
        area = row['total_area'] or Decimal('0')
        if is_etching_product(row['product_name']):
            plate_etching_area += area
        else:
            plate_carving_area += area

    # ---- 订单流转（当前在途状态计数，不含草稿）----
    status_counts = dict(
        submitted.exclude(status='draft')
        .values('status')
        .annotate(c=Count('id'))
        .values_list('status', 'c')
    )
    production_orders = submitted.filter(status='in_production')
    pending_production = production_orders.filter(production_started_at__isnull=True).count()
    active_production = production_orders.filter(
        production_started_at__isnull=False,
        production_completed_at__isnull=True,
    ).count()
    completed_production = production_orders.filter(production_completed_at__isnull=False).count()

    flow_steps = [
        {'key': 'pending_confirm', 'label': '待确认', 'count': status_counts.get('pending_confirm', 0)},
        {'key': 'design_confirmed', 'label': '设计确认', 'count': status_counts.get('design_confirmed', 0)},
        {'key': 'pending_payment', 'label': '待付款', 'count': status_counts.get('pending_payment', 0)},
        {'key': 'paid', 'label': '已付款', 'count': status_counts.get('paid', 0)},
        {'key': 'prod_pending', 'label': '待开产', 'count': pending_production},
        {'key': 'prod_active', 'label': '生产中', 'count': active_production},
        {'key': 'prod_done', 'label': '待发货', 'count': completed_production},
        {'key': 'shipped', 'label': '已发货', 'count': status_counts.get('shipped', 0)},
        {'key': 'received', 'label': '已收货', 'count': status_counts.get('received', 0)},
    ]
    flow_total = sum(s['count'] for s in flow_steps) or 1
    for step in flow_steps:
        step['pct'] = round(step['count'] * 100 / flow_total, 1)

    pending_orders = status_counts.get('pending_confirm', 0)
    in_production = production_orders.count()
    customer_count = merchant.customers.filter(registration_status='approved').count()

    month_start = today.replace(day=1)
    month_orders = submitted.filter(
        created_at__date__gte=month_start,
        created_at__date__lte=today,
    )
    month_order_count = month_orders.count()
    month_amount = month_orders.aggregate(s=Sum('total_amount'))['s'] or 0
    month_plate_count = OrderItem.objects.filter(order__in=month_orders).aggregate(
        s=Sum('quantity')
    )['s'] or 0

    merchant_complaints = OrderComplaint.objects.filter(order__merchant=merchant)
    complaint_pending = merchant_complaints.filter(status='pending').count()
    complaint_processing = merchant_complaints.filter(status='processing').count()
    complaint_total = merchant_complaints.count()

    ctx = {
        'merchant': merchant,
        'today_order_count': today_order_count,
        'today_amount': today_amount,
        'today_plate_count': today_plate_count,
        'plate_range': plate_range,
        'plate_start': plate_start,
        'plate_end': plate_end or today,
        'plate_etching_area': plate_etching_area,
        'plate_carving_area': plate_carving_area,
        'plate_total_amount': plate_total_amount,
        'flow_steps': flow_steps,
        'pending_orders': pending_orders,
        'in_production': in_production,
        'pending_production': pending_production,
        'active_production': active_production,
        'completed_production': completed_production,
        'customer_count': customer_count,
        'month_order_count': month_order_count,
        'month_amount': month_amount,
        'month_plate_count': month_plate_count,
        'daily_tip': get_daily_tip(),
        'complaint_pending': complaint_pending,
        'complaint_processing': complaint_processing,
        'complaint_total': complaint_total,
        'info_error_count': status_counts.get('info_error', 0),
    }
    return render(request, 'merchant/dashboard.html', ctx)


@login_required
@merchant_required
@ensure_csrf_cookie
def merchant_layout_tool(request):
    """智能拼版小工具：占位页，下载链接由 LAYOUT_TOOL_DOWNLOAD_URL 配置。"""
    from django.conf import settings as dj_settings
    return render(request, 'merchant/layout_tool.html', {
        'download_url': getattr(dj_settings, 'LAYOUT_TOOL_DOWNLOAD_URL', ''),
    })


# ==================== 数据分析中心 ====================

@login_required
@merchant_required
def merchant_analytics(request):
    """商户数据分析中心 - 经营数据可视化"""
    from django.db.models import Sum, Count, Avg, Q, F
    from datetime import timedelta
    from django.utils import timezone
    from apps.products.models import ProductSpec

    merchant = get_merchant(request)

    # ---- 时间范围参数 ----
    range_key = request.GET.get('range', 'month')
    now = timezone.now()
    today = now.date()

    if range_key == 'today':
        start_date = today
        end_date = today
    elif range_key == 'week':
        start_date = today - timedelta(days=today.weekday())
        end_date = today
    elif range_key == 'month':
        start_date = today.replace(day=1)
        end_date = today
    elif range_key == 'quarter':
        quarter_start_month = (today.month - 1) // 3 * 3 + 1
        start_date = today.replace(month=quarter_start_month, day=1)
        end_date = today
    elif range_key == 'year':
        start_date = today.replace(month=1, day=1)
        end_date = today
    else:
        range_key = 'month'
        start_date = today.replace(day=1)
        end_date = today

    # 基础查询集（已提交的订单）
    base_orders = merchant.orders.filter(is_submitted=True)
    date_orders = base_orders.filter(created_at__date__gte=start_date, created_at__date__lte=end_date)

    # ---- KPI 统计 ----
    total_orders = date_orders.count()
    total_amount = date_orders.aggregate(s=Sum('total_amount'))['s'] or 0
    total_customers = date_orders.values('customer').distinct().count()

    # 总版数 + 总面积
    date_items = OrderItem.objects.filter(order__in=date_orders)
    total_plates = date_items.aggregate(s=Sum('quantity'))['s'] or 0
    total_area = date_items.aggregate(s=Sum('area'))['s'] or 0

    avg_order_value = total_amount / total_orders if total_orders > 0 else 0

    remake_count = date_orders.filter(order_type='remake').count()
    remake_rate = round(remake_count / total_orders * 100, 1) if total_orders > 0 else 0

    # ---- 订单趋势（按天）----
    from django.db.models.functions import TruncDate
    trend_data = list(date_orders.annotate(
        day=TruncDate('created_at')
    ).values('day').annotate(
        amount=Sum('total_amount'),
        count=Count('id')
    ).order_by('day'))

    trend_labels = [d['day'].strftime('%m-%d') for d in trend_data]
    trend_amounts = [float(d['amount'] or 0) for d in trend_data]
    trend_counts = [d['count'] for d in trend_data]

    # ---- 产品类型分布 ----
    product_stats = list(date_items.values('product_name').annotate(
        order_count=Count('order', distinct=True),
        total_qty=Sum('quantity')
    ).order_by('-total_qty'))
    product_name_map = {p[0]: p[1] for p in ProductSpec.PRODUCT_NAME_CHOICES}
    for s in product_stats:
        s['label'] = product_name_map.get(s['product_name'], s['product_name'])

    # ---- 材质分布 ----
    material_stats = list(date_items.values('material').annotate(
        total_area=Sum('area'),
        total_qty=Sum('quantity')
    ).order_by('-total_area'))
    material_name_map = dict(OrderItem.MATERIAL_CHOICES)
    for s in material_stats:
        s['label'] = material_name_map.get(s['material'], s['material'])

    # ---- 客户价值排行 Top 10 ----
    customer_stats = list(date_orders.values('customer__phone').annotate(
        total_amount=Sum('total_amount'),
        order_count=Count('id')
    ).order_by('-total_amount')[:10])
    for c in customer_stats:
        phone = c['customer__phone'] or ''
        c['phone_display'] = f"{phone[:3]}****{phone[-4:]}" if len(phone) >= 7 else phone

    # ---- 工厂产能对比 ----
    factory_stats = list(date_orders.filter(factory__isnull=False).values(
        'factory__name'
    ).annotate(
        order_count=Count('id'),
        total_amount=Sum('total_amount')
    ).order_by('-order_count'))
    # 补充面积数据
    factory_area_qs = list(date_items.filter(order__factory__isnull=False).values(
        'order__factory__name'
    ).annotate(total_area=Sum('area')))
    factory_area_stats = {
        fa.get('order__factory__name', ''): fa.get('total_area', 0)
        for fa in factory_area_qs
    }
    for f in factory_stats:
        f['total_area'] = factory_area_stats.get(f.get('factory__name', ''), 0)

    # ---- 订单状态分布 ----
    status_distribution = []
    status_flow = [
        ('pending_confirm', '待确认'),
        ('design_confirmed', '设计确认'),
        ('paid', '已付款'),
        ('in_production', '生产中'),
        ('shipped', '已发货'),
        ('received', '已收货'),
    ]
    for code, label in status_flow:
        count = date_orders.filter(status=code).count()
        status_distribution.append({'code': code, 'label': label, 'count': count})

    # ---- SLA 时效统计 ----
    sla_stats = {
        'cs_avg_minutes': None,
        'factory_avg_minutes': None,
        'cs_overdue_count': 0,
        'factory_overdue_count': 0,
    }

    # 客服平均处理时长
    cs_orders = date_orders.filter(
        file_uploaded_at__isnull=False,
        customer_service_processed_at__isnull=False
    )
    cs_times = []
    for o in cs_orders:
        delta = (o.customer_service_processed_at - o.file_uploaded_at).total_seconds() / 60
        if delta > 0:
            cs_times.append(delta)
    if cs_times:
        sla_stats['cs_avg_minutes'] = round(sum(cs_times) / len(cs_times), 1)

    # 工厂平均下载时长
    factory_times = []
    factory_orders = date_orders.filter(
        factory_notified_at__isnull=False,
        factory_downloaded_at__isnull=False
    )
    for o in factory_orders:
        delta = (o.factory_downloaded_at - o.factory_notified_at).total_seconds() / 60
        if delta > 0:
            factory_times.append(delta)
    if factory_times:
        sla_stats['factory_avg_minutes'] = round(sum(factory_times) / len(factory_times), 1)

    # 超时统计
    cs_pending = date_orders.filter(
        file_uploaded_at__isnull=False,
        customer_service_processed_at__isnull=False
    )
    for o in cs_pending:
        elapsed = (o.customer_service_processed_at - o.file_uploaded_at).total_seconds() / 60
        if elapsed > 30:
            sla_stats['cs_overdue_count'] += 1

    factory_pending = date_orders.filter(
        factory_notified_at__isnull=False,
        factory_downloaded_at__isnull=False
    )
    for o in factory_pending:
        elapsed = (o.factory_downloaded_at - o.factory_notified_at).total_seconds() / 60
        if elapsed > 30:
            sla_stats['factory_overdue_count'] += 1

    ctx = {
        'range_key': range_key,
        'start_date': start_date,
        'end_date': end_date,
        'kpi': {
            'total_orders': total_orders,
            'total_amount': total_amount,
            'total_plates': total_plates,
            'total_area': total_area,
            'avg_order_value': avg_order_value,
            'total_customers': total_customers,
            'remake_count': remake_count,
            'remake_rate': remake_rate,
        },
        'trend_labels': trend_labels,
        'trend_amounts': trend_amounts,
        'trend_counts': trend_counts,
        'product_stats': product_stats,
        'material_stats': material_stats,
        'customer_stats': customer_stats,
        'factory_stats': factory_stats,
        'status_distribution': status_distribution,
        'sla_stats': sla_stats,
    }
    return render(request, 'merchant/analytics.html', ctx)


# ==================== 账号设置 ====================

@login_required
@merchant_required
def merchant_settings(request):
    """商家账号设置"""
    merchant = get_merchant(request)
    if request.method == 'POST':
        merchant.name = request.POST.get('name', merchant.name)
        merchant.address = request.POST.get('address', merchant.address)
        merchant.contact_phone = request.POST.get('contact_phone', merchant.contact_phone)
        merchant.customer_service_wechat = request.POST.get('customer_service_wechat', merchant.customer_service_wechat)
        regions = request.POST.get('service_regions', '')
        # 尝试解析JSON格式的新数据，兼容旧格式
        try:
            if regions and regions.startswith('['):
                import json
                region_data = json.loads(regions)
                # 存储为JSON字符串
                merchant.service_regions = regions
            else:
                merchant.service_regions = regions
        except:
            merchant.service_regions = regions
        merchant.save()
        messages.success(request, '商家信息已更新')
        return redirect('merchant_settings')
    return render(request, 'merchant/settings.html', {'merchant': merchant})


# ==================== 客户管理 ====================

def _save_customer_profile_defaults(profile, post_data):
    """从表单保存客户档案默认值（仅影响后续新订单）。"""
    # 默认寄送时间：客户管理后台暂时隐藏，表单无该字段时不覆盖原值
    if 'default_ship_deadline' in post_data:
        profile.default_ship_deadline = post_data.get('default_ship_deadline', '')
    profile.default_special_requests = post_data.get('default_special_requests', '').strip()
    profile.customer_category = post_data.get('customer_category', '')
    # 开票资料：仅当表单含开票字段时写入（避免报价页误清空）
    if 'invoice_title' in post_data:
        profile.need_invoice = post_data.get('need_invoice') in ('on', '1', 'true', 'yes')
        invoice_type = post_data.get('invoice_type', '')
        if invoice_type not in dict(INVOICE_TYPE_CHOICES):
            invoice_type = ''
        profile.invoice_type = invoice_type
        profile.invoice_title = post_data.get('invoice_title', '').strip()
        profile.invoice_tax_no = post_data.get('invoice_tax_no', '').strip()
        profile.invoice_address_phone = post_data.get('invoice_address_phone', '').strip()
        profile.invoice_bank = post_data.get('invoice_bank', '').strip()
        profile.invoice_bank_account = post_data.get('invoice_bank_account', '').strip()


@login_required
@merchant_required
@staff_permission('member_manage')
def member_list(request):
    """客户列表、审核与制版数据概览"""
    merchant = get_merchant(request)
    status_filter = request.GET.get('status')
    members = merchant.customers.all()
    if status_filter:
        members = members.filter(registration_status=status_filter)
    members = list(members.order_by('-created_at'))
    
    from django.db.models import Sum, Count
    from utils.pricing_tiers import is_etching_product

    customer_ids = [m.user_id for m in members]
    plate_totals_by_customer = {}
    plate_area_by_customer = {}

    if customer_ids:
        base_items = OrderItem.objects.filter(
            order__customer_id__in=customer_ids,
            order__merchant=merchant,
            order__is_submitted=True,
        ).exclude(order__status='cancelled')

        for row in base_items.values('order__customer_id').annotate(
            item_count=Count('id'),
            total_quantity=Sum('quantity'),
            total_area=Sum('area'),
            total_amount=Sum('subtotal'),
        ):
            plate_totals_by_customer[row['order__customer_id']] = row

        # 按产品汇总面积后拆分：腐蚀版 vs 雕刻版（含树脂/菲林，与定价体系一致）
        for row in base_items.values('order__customer_id', 'product_name').annotate(
            total_area=Sum('area'),
        ):
            customer_id = row['order__customer_id']
            bucket = plate_area_by_customer.setdefault(
                customer_id, {'etching_area': Decimal('0'), 'carving_area': Decimal('0')},
            )
            area = row['total_area'] or Decimal('0')
            if is_etching_product(row['product_name']):
                bucket['etching_area'] += area
            else:
                bucket['carving_area'] += area

    # 为每个客户预计算未对账金额、订单数与制版数据
    for m in members:
        unsettled_stats = Order.objects.filter(
            customer=m.user,
            merchant=merchant,
            status='received',
            is_settled=False,
            statement__isnull=True,
        ).aggregate(total=Sum('total_amount'), count=Count('id'))
        m.unsettled_amount = unsettled_stats['total'] or 0
        m.unsettled_count = unsettled_stats['count'] or 0

        plate_totals = plate_totals_by_customer.get(m.user_id, {})
        plate_areas = plate_area_by_customer.get(m.user_id, {})
        m.plate_item_count = plate_totals.get('item_count') or 0
        m.plate_total_quantity = plate_totals.get('total_quantity') or 0
        m.plate_total_area = plate_totals.get('total_area') or 0
        m.plate_total_amount = plate_totals.get('total_amount') or 0
        m.plate_etching_area = plate_areas.get('etching_area') or Decimal('0')
        m.plate_carving_area = plate_areas.get('carving_area') or Decimal('0')
    
    return render(request, 'merchant/member_list.html', {
        'members': members,
        'status_filter': status_filter,
        'merchant': merchant,
    })


@login_required
@merchant_required
@staff_permission('member_manage')
def member_pricing(request, profile_id):
    """客户报价单：按品类分组展示，腐蚀版三档厚度、雕刻版分块、树脂/菲林统一价"""
    merchant = get_merchant(request)
    profile = get_object_or_404(CustomerProfile, pk=profile_id, merchant=merchant)

    from utils.member_pricing_layout import (
        build_member_pricing_context,
        parse_member_pricing_post,
        apply_platform_reference_prices,
    )
    from utils.pricing_tiers import merchant_allows_platform_price_reference

    if request.method == 'POST':
        import json
        custom_prices = parse_member_pricing_post(request.POST)
        show_ref = merchant_allows_platform_price_reference(profile)
        # 勾选「按参考价落库」或表单全空且允许参考价时，写入平台参考价，避免审核通过却无报价
        use_ref_fill = request.POST.get('fill_platform_reference') in ('1', 'on', 'true', 'yes')
        if show_ref and (use_ref_fill or not custom_prices):
            custom_prices = apply_platform_reference_prices(profile, custom_prices)

        if not custom_prices and not show_ref:
            messages.error(request, '请至少填写一项报价后再保存。当前商家未开启平台参考价，空报价将导致客户无法下单计价。')
            pricing = build_member_pricing_context(profile)
            return render(request, 'merchant/member_pricing.html', {
                'profile': profile,
                'show_platform_reference': pricing['show_platform_reference'],
                'etching': pricing['etching'],
                'carving_sections': pricing['carving_sections'],
                'simple': pricing['simple'],
                'ship_deadline_choices': SHIP_DEADLINE_CHOICES,
                'customer_category_choices': CUSTOMER_CATEGORY_CHOICES,
            })

        profile.custom_prices = json.dumps(custom_prices, ensure_ascii=False)
        try:
            profile.credit_limit = q1(request.POST.get('credit_limit', profile.credit_limit or '10000'))
        except Exception:
            profile.credit_limit = q1(profile.credit_limit or 10000)
        _save_customer_profile_defaults(profile, request.POST)
        was_pending = profile.registration_status != 'approved'
        profile.registration_status = 'approved'
        profile.save()
        profile.user.is_approved = True
        profile.user.save(update_fields=['is_approved'])
        if was_pending:
            messages.success(request, f'已保存报价并审核通过 {profile.real_name or profile.user.phone}')
        else:
            messages.success(request, f'已更新报价 {profile.real_name or profile.user.phone}')
        return redirect('member_list')

    pricing = build_member_pricing_context(profile)

    return render(request, 'merchant/member_pricing.html', {
        'profile': profile,
        'show_platform_reference': pricing['show_platform_reference'],
        'etching': pricing['etching'],
        'carving_sections': pricing['carving_sections'],
        'simple': pricing['simple'],
        'ship_deadline_choices': SHIP_DEADLINE_CHOICES,
        'customer_category_choices': CUSTOMER_CATEGORY_CHOICES,
    })


@login_required
@merchant_required
@staff_permission('member_manage')
def member_profile_settings(request, profile_id):
    """已审核客户：编辑档案默认值（仅影响后续新订单）"""
    merchant = get_merchant(request)
    profile = get_object_or_404(
        CustomerProfile, pk=profile_id, merchant=merchant, registration_status='approved',
    )
    if request.method == 'POST':
        _save_customer_profile_defaults(profile, request.POST)
        profile.save(update_fields=[
            'default_ship_deadline', 'default_special_requests', 'customer_category',
            'need_invoice', 'invoice_type', 'invoice_title', 'invoice_tax_no',
            'invoice_address_phone', 'invoice_bank', 'invoice_bank_account', 'updated_at',
        ])
        messages.success(request, '客户要求已保存，仅对新订单生效')
        return redirect('member_list')
    return render(request, 'merchant/member_profile_settings.html', {
        'profile': profile,
        'ship_deadline_choices': SHIP_DEADLINE_CHOICES,
        'customer_category_choices': CUSTOMER_CATEGORY_CHOICES,
        'invoice_type_choices': INVOICE_TYPE_CHOICES,
    })


@login_required
@merchant_required
@staff_permission('member_manage')
def member_approve(request, profile_id):
    """审核通过会员（保留入口，供直接调用）"""
    merchant = get_merchant(request)
    profile = get_object_or_404(CustomerProfile, pk=profile_id, merchant=merchant)
    if request.method == 'POST':
        profile.registration_status = 'approved'
        profile.credit_limit = Decimal(request.POST.get('credit_limit', '10000'))
        profile.save(update_fields=['registration_status', 'credit_limit'])
        profile.user.is_approved = True
        profile.user.save(update_fields=['is_approved'])
        messages.success(request, f'已通过 {profile.real_name or profile.user.phone} 的注册申请')
    return redirect('member_list')


@login_required
@merchant_required
@staff_permission('member_manage')
def member_reject(request, profile_id):
    """拒绝会员注册"""
    merchant = get_merchant(request)
    profile = get_object_or_404(CustomerProfile, pk=profile_id, merchant=merchant)
    if request.method == 'POST':
        profile.registration_status = 'rejected'
        profile.rejection_reason = request.POST.get('rejection_reason', '')
        profile.save(update_fields=['registration_status', 'rejection_reason'])
        messages.info(request, '已拒绝该注册申请')
    return redirect('member_list')


@login_required
@merchant_required
@staff_permission('member_manage')
def member_adjust_credit(request, profile_id):
    """调整会员信用额度"""
    merchant = get_merchant(request)
    profile = get_object_or_404(CustomerProfile, pk=profile_id, merchant=merchant, registration_status='approved')
    if request.method == 'POST':
        new_limit = Decimal(request.POST.get('credit_limit', '0'))
        profile.credit_limit = new_limit
        # 确保已用额度不超过新额度
        if profile.credit_used > new_limit:
            profile.credit_used = new_limit
        profile.save(update_fields=['credit_limit', 'credit_used'])
        messages.success(request, '信用额度已调整')
    return redirect('member_list')


# ==================== 工厂管理（生产工作台） ====================

_DEFAULT_FACTORY_ORDER = {'shanghai': 0, 'nantong': 1, 'guangzhou': 2}


def _sort_factories_for_list(factories):
    """预置三厂按上海→南通→广州排序，其余按名称。"""
    return sorted(
        factories,
        key=lambda f: (_DEFAULT_FACTORY_ORDER.get(f.code, 99), f.name or ''),
    )


@login_required
@merchant_required
@staff_permission('order_production', 'factory_manage')
def factory_list(request):
    """工厂列表：进入各厂生产工作台。

    不再每次打开都 ensure 默认三厂——否则商家删除后刷新会立刻被重建，
    新商家也会误以为「继承」了闪电制版的上海/南通/广州。
    需要预置时请显式调用 ensure_default_factories（如历史商家运维脚本）。
    """
    merchant = get_merchant(request)
    is_admin = request.user.user_type == 'merchant_admin'
    try:
        factories = _sort_factories_for_list(
            list(get_staff_accessible_factories(request.user, merchant))
        )
    except Exception as exc:
        # 常见原因：未执行 migrate（缺少 description 字段）
        logger.exception('factory_list failed: %s', exc)
        messages.error(
            request,
            '工厂列表加载失败。若刚更新代码，请先执行：python manage.py migrate merchant_platform',
        )
        factories = []
    return render(request, 'merchant/factory_list.html', {
        'factories': factories,
        'is_merchant_admin': is_admin,
    })


@login_required
@merchant_admin_required
def factory_add(request):
    """添加工厂（仅商家总管理员）"""
    merchant = get_merchant(request)
    if request.method == 'POST':
        Factory.objects.create(
            merchant=merchant,
            name=request.POST.get('name'),
            code=request.POST.get('code', ''),
            address=request.POST.get('address'),
            contact_person=request.POST.get('contact_person'),
            contact_phone=request.POST.get('contact_phone'),
            description=request.POST.get('description', ''),
        )
        messages.success(request, '工厂已添加')
        return redirect('factory_list')
    return render(request, 'merchant/factory_form.html', {
        'title': '添加工厂',
        'factory_code_choices': Factory.FACTORY_CODE_CHOICES,
        'code_readonly': False,
    })


@login_required
@merchant_admin_required
@require_POST
def factory_delete(request, pk):
    """删除工厂（仅商家总管理员）。生产中仍绑定该厂的订单时禁止删除。"""
    merchant = get_merchant(request)
    factory = get_object_or_404(Factory, pk=pk, merchant=merchant)
    in_use = Order.objects.filter(
        merchant=merchant,
        factory=factory,
        status='in_production',
    ).count()
    if in_use:
        messages.error(
            request,
            f'「{factory.name}」仍有 {in_use} 单处于生产中，请先改派或完成后再删除',
        )
        return redirect('factory_list')
    name = factory.name
    factory.delete()
    messages.success(request, f'工厂「{name}」已删除')
    return redirect('factory_list')


@login_required
@merchant_admin_required
def factory_edit(request, pk):
    """编辑工厂信息（仅商家总管理员）"""
    merchant = get_merchant(request)
    factory = get_object_or_404(Factory, pk=pk, merchant=merchant)
    code_readonly = factory.code in DEFAULT_FACTORY_CODES
    if request.method == 'POST':
        factory.name = request.POST.get('name', factory.name)
        if not code_readonly:
            factory.code = request.POST.get('code', factory.code)
        factory.address = request.POST.get('address', factory.address)
        factory.contact_person = request.POST.get('contact_person', factory.contact_person)
        factory.contact_phone = request.POST.get('contact_phone', factory.contact_phone)
        factory.description = request.POST.get('description', factory.description)
        factory.is_active = request.POST.get('is_active') == 'on'
        factory.save()
        messages.success(request, '工厂信息已更新')
        return redirect('factory_list')
    return render(request, 'merchant/factory_form.html', {
        'factory': factory, 'title': '编辑工厂信息',
        'factory_code_choices': Factory.FACTORY_CODE_CHOICES,
        'code_readonly': code_readonly,
    })


def _annotate_workbench_orders(orders, now):
    """为工作台订单补充预览链接、下载时效与交期预警。"""
    from datetime import timedelta
    from utils.order_preview import get_order_board_context

    for order in orders:
        board_ctx = get_order_board_context(order, dpi=150)
        order.board_preview_url = board_ctx['preview_url']
        order.board_production_pdf_url = board_ctx['production_pdf_url']
        order.board_layout_image_url = board_ctx['layout_image_url']
        order.board_plate_batch_id = board_ctx['plate_batch_id']

        order.download_sla_status = 'none'
        order.download_sla_class = ''
        order.download_sla_title = ''
        if order.factory_notified_at:
            if order.factory_downloaded_at:
                order.download_sla_status = 'done'
                order.download_sla_class = 'done'
                order.download_sla_title = '已下载'
            else:
                elapsed = (now - order.factory_notified_at).total_seconds() / 60
                if elapsed > 30:
                    order.download_sla_status = 'overdue'
                    order.download_sla_class = 'overdue'
                    order.download_sla_title = f'已超{int(elapsed - 30)}分'
                elif elapsed > 15:
                    order.download_sla_status = 'warning'
                    order.download_sla_class = 'warning'
                    order.download_sla_title = f'剩{int(30 - elapsed)}分'
                else:
                    order.download_sla_status = 'normal'
                    order.download_sla_class = 'normal'
                    order.download_sla_title = '正常'

        order.is_overdue = False
        order.is_warning = False
        if order.delivery_date and not order.production_completed_at:
            delivery_date = order.delivery_date
            if timezone.is_naive(delivery_date):
                delivery_date = timezone.make_aware(delivery_date)
            if delivery_date <= now:
                order.is_overdue = True
            elif delivery_date <= now + timedelta(hours=24):
                order.is_warning = True


def _handle_workbench_post(request, merchant, factory, redirect_name='factory_detail'):
    """处理工作台 POST；成功后 redirect 到本厂工作台。"""
    if not staff_has_permission(request.user, 'order_production', 'order_ship'):
        messages.error(request, '您没有访问此功能的权限')
        return redirect(redirect_name, pk=factory.id)

    action = request.POST.get('action')
    redirect_kwargs = {'pk': factory.id}

    if action == 'start':
        order = get_object_or_404(Order, pk=request.POST.get('order_id'), merchant=merchant)
        denied = deny_unless_order_factory_access(request, order, merchant, 'factory_list')
        if denied:
            return denied
        if order.factory_id != factory.id:
            messages.error(request, '订单不属于当前工厂')
            return redirect(redirect_name, **redirect_kwargs)
        order.production_started_at = timezone.now()
        order.save(update_fields=['production_started_at'])
        OrderStatusLog.objects.create(
            order=order, from_status='in_production', to_status='in_production',
            operator=request.user, remark='工厂开始生产',
        )
        messages.success(request, f'订单 {order.sn} 已开始生产')

    elif action == 'complete':
        order = get_object_or_404(Order, pk=request.POST.get('order_id'), merchant=merchant)
        denied = deny_unless_order_factory_access(request, order, merchant, 'factory_list')
        if denied:
            return denied
        if order.factory_id != factory.id:
            messages.error(request, '订单不属于当前工厂')
            return redirect(redirect_name, **redirect_kwargs)
        order.production_completed_at = timezone.now()
        order.save(update_fields=['production_completed_at'])
        if request.FILES.get('photo'):
            ProductionPhoto.objects.create(
                order=order, photo_type='inspection',
                image=request.FILES['photo'], uploaded_by=request.user,
            )
        OrderStatusLog.objects.create(
            order=order, from_status='in_production', to_status='in_production',
            operator=request.user, remark='工厂生产完成',
        )
        messages.success(request, f'订单 {order.sn} 已标记生产完成')

    elif action == 'ship':
        order = get_object_or_404(
            Order, pk=request.POST.get('order_id'), merchant=merchant,
            status='in_production', production_completed_at__isnull=False,
        )
        denied = deny_unless_order_factory_access(request, order, merchant, 'factory_list')
        if denied:
            return denied
        if order.factory_id != factory.id:
            messages.error(request, '订单不属于当前工厂')
            return redirect(redirect_name, **redirect_kwargs)
        ship_mode = request.POST.get('ship_mode', 'normal')
        ok, msg = _ship_order_from_board(order, ship_mode, request.POST, request.FILES, request.user)
        if ok:
            messages.success(request, msg)
        else:
            messages.error(request, msg)

    elif action == 'extend_delivery':
        order = get_object_or_404(
            Order, pk=request.POST.get('order_id'), merchant=merchant, status='in_production',
        )
        denied = deny_unless_order_factory_access(request, order, merchant, 'factory_list')
        if denied:
            return denied
        if order.factory_id != factory.id:
            messages.error(request, '订单不属于当前工厂')
            return redirect(redirect_name, **redirect_kwargs)
        new_date_str = request.POST.get('new_date', '').strip()
        reason = request.POST.get('reason', '').strip()
        if not new_date_str:
            messages.error(request, '请选择新的交货时间')
            return redirect(redirect_name, **redirect_kwargs)
        if not reason:
            messages.error(request, '请填写延长原因')
            return redirect(redirect_name, **redirect_kwargs)
        from datetime import datetime
        try:
            new_date = datetime.strptime(new_date_str, '%Y-%m-%dT%H:%M')
            if timezone.is_naive(new_date):
                new_date = timezone.make_aware(new_date)
        except ValueError:
            messages.error(request, '交货时间格式不正确')
            return redirect(redirect_name, **redirect_kwargs)
        original_date = order.delivery_date
        DeliveryExtension.objects.create(
            order=order, original_date=original_date, new_date=new_date,
            reason=reason, created_by=request.user,
        )
        order.delivery_date = new_date
        order.save(update_fields=['delivery_date'])
        OrderStatusLog.objects.create(
            order=order, from_status='in_production', to_status='in_production',
            operator=request.user,
            remark=f'延长交货: {original_date} -> {new_date}，原因: {reason}',
        )
        messages.success(request, f'订单 {order.sn} 交货时间已延长至 {new_date.strftime("%m-%d %H:%M")}')

    elif action == 'upload_production_photo':
        order = get_object_or_404(Order, pk=request.POST.get('order_id'), merchant=merchant)
        denied = deny_unless_order_factory_access(request, order, merchant, 'factory_list')
        if denied:
            return denied
        if order.factory_id != factory.id:
            messages.error(request, '订单不属于当前工厂')
            return redirect(redirect_name, **redirect_kwargs)
        photo = request.FILES.get('photo')
        if photo:
            ProductionPhoto.objects.create(
                order=order, photo_type='production',
                image=photo, uploaded_by=request.user,
            )
            messages.success(request, f'订单 {order.sn} 生产照片已上传')
        else:
            messages.warning(request, '未选择照片')

    elif action == 'batch_ship':
        shipped_count = 0
        errors = []
        for key in request.POST:
            if not key.startswith('ship_order_'):
                continue
            order_id = key[11:]
            try:
                order = Order.objects.get(
                    pk=order_id, merchant=merchant, status='in_production',
                    production_completed_at__isnull=False, factory_id=factory.id,
                )
            except Order.DoesNotExist:
                continue
            if not staff_can_access_factory(request.user, order.factory, merchant):
                errors.append(f'{order.sn}：无权操作该工厂订单')
                continue
            ship_mode = request.POST.get(f'ship_mode_{order_id}', 'self')
            if ship_mode == 'private':
                errors.append(f'{order.sn}：批量发货不支持扫码填地址，请单独发货')
                continue
            prefix_data = {
                'tracking_number': request.POST.get(f'tracking_number_{order_id}', ''),
                'tracking_company': request.POST.get(f'tracking_company_{order_id}', '顺丰速运'),
            }
            ok, msg = _ship_order_from_board(
                order, ship_mode, prefix_data, request.FILES, request.user,
                file_key=f'photo_{order_id}',
            )
            if ok:
                shipped_count += 1
            else:
                errors.append(msg)
        if shipped_count > 0:
            messages.success(request, f'已成功批量发货 {shipped_count} 个订单')
        if errors:
            for err in errors[:3]:
                messages.warning(request, err)
        if shipped_count == 0 and not errors:
            messages.warning(request, '未选中任何订单，请勾选需要发货的订单')

    return redirect(redirect_name, **redirect_kwargs)


@login_required
@merchant_required
@staff_permission('order_production', 'factory_manage')
def factory_detail(request, pk):
    """工厂生产工作台：按厂看单、下载文件、核要求、开产/完工/发货"""
    merchant = get_merchant(request)
    factory = get_object_or_404(Factory, pk=pk, merchant=merchant)
    denied = deny_unless_factory_access(request, factory, merchant)
    if denied:
        return denied

    if request.method == 'POST':
        return _handle_workbench_post(request, merchant, factory)

    from datetime import timedelta
    now = timezone.now()
    base_qs = Order.objects.filter(
        merchant=merchant, factory_id=factory.id, status='in_production',
    ).prefetch_related('items', 'items__plate_batch', 'customer')

    pending_orders = list(base_qs.filter(production_started_at__isnull=True).order_by('created_at'))
    active_orders = list(base_qs.filter(
        production_started_at__isnull=False, production_completed_at__isnull=True,
    ).order_by('production_started_at'))
    completed_orders = list(base_qs.filter(
        production_completed_at__isnull=False,
    ).order_by('-production_completed_at'))

    _annotate_workbench_orders(pending_orders + active_orders + completed_orders, now)

    stage = request.GET.get('stage', 'pending')
    if stage not in ('pending', 'active', 'completed', 'batches'):
        stage = 'pending'

    # 拼版批次（智能拼版在线工具导出落库）：本厂批次全员可见；
    # 未指派工厂的批次仅总管理员可见（多半还没按文件名指派，需要客服确认）
    factory_batches = list(
        PlateBatch.objects.filter(merchant=merchant, factory=factory)
        .prefetch_related('items').order_by('-created_at')[:50]
    )
    unassigned_batches = []
    if request.user.user_type == 'merchant_admin':
        unassigned_batches = list(
            PlateBatch.objects.filter(merchant=merchant, factory__isnull=True)
            .prefetch_related('items').order_by('-created_at')[:50]
        )
    batch_count = len(factory_batches) + len(unassigned_batches)

    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    today_end = today_start + timedelta(days=1)
    today_completed = base_qs.filter(
        production_completed_at__gte=today_start, production_completed_at__lt=today_end,
    )
    today_started = base_qs.filter(
        production_started_at__gte=today_start, production_started_at__lt=today_end,
    )
    today_shipped = merchant.orders.filter(
        factory_id=factory.id, shipped_at__gte=today_start, shipped_at__lt=today_end,
    )

    def calc_area(order_qs):
        from django.db.models import Sum
        return OrderItem.objects.filter(order__in=order_qs).aggregate(s=Sum('area'))['s'] or 0

    return render(request, 'merchant/factory_workbench.html', {
        'factory': factory,
        'pending_orders': pending_orders,
        'active_orders': active_orders,
        'completed_orders': completed_orders,
        'stage': stage,
        'is_merchant_admin': request.user.user_type == 'merchant_admin',
        'can_design_layout': staff_has_permission(request.user, 'design_layout'),
        'factory_batches': factory_batches,
        'unassigned_batches': unassigned_batches,
        'stats': {
            'pending': len(pending_orders),
            'active': len(active_orders),
            'completed': len(completed_orders),
            'batches': batch_count,
        },
        'today_stats': {
            'completed_count': today_completed.count(),
            'completed_area': calc_area(today_completed),
            'started_count': today_started.count(),
            'started_area': calc_area(today_started),
            'shipped_count': today_shipped.count(),
            'shipped_area': calc_area(today_shipped),
        },
    })


@login_required
@merchant_admin_required
def factory_settings(request, pk):
    """工厂设置：设备状态 + 库存（仅总管理员）"""
    merchant = get_merchant(request)
    factory = get_object_or_404(Factory, pk=pk, merchant=merchant)

    equipment_status, _ = FactoryEquipmentStatus.objects.get_or_create(
        factory=factory,
        defaults={'status_text': '一切正常'},
    )

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'update_equipment':
            equipment_status.status_text = request.POST.get('status_text', '一切正常')
            equipment_status.notes = request.POST.get('notes', '')
            equipment_status.save()
            messages.success(request, '设备状态已更新')

        elif action == 'add_inventory':
            FactoryInventory.objects.create(
                factory=factory,
                name=request.POST.get('name', ''),
                category=request.POST.get('category', ''),
                quantity=request.POST.get('quantity', ''),
                unit=request.POST.get('unit', ''),
                notes=request.POST.get('notes', ''),
            )
            messages.success(request, '库存项已添加')

        elif action == 'update_inventory':
            inv_id = request.POST.get('inventory_id')
            inv = get_object_or_404(FactoryInventory, pk=inv_id, factory=factory)
            inv.name = request.POST.get('name', inv.name)
            inv.category = request.POST.get('category', inv.category)
            inv.quantity = request.POST.get('quantity', inv.quantity)
            inv.unit = request.POST.get('unit', inv.unit)
            inv.notes = request.POST.get('notes', inv.notes)
            inv.save()
            messages.success(request, '库存项已更新')

        elif action == 'delete_inventory':
            inv_id = request.POST.get('inventory_id')
            inv = get_object_or_404(FactoryInventory, pk=inv_id, factory=factory)
            inv.delete()
            messages.success(request, '库存项已删除')

        return redirect('factory_settings', pk=pk)

    return render(request, 'merchant/factory_detail.html', {
        'factory': factory,
        'equipment_status': equipment_status,
        'inventories': factory.inventories.all(),
    })


@login_required
@merchant_admin_required
def export_inventory(request, pk):
    """导出工厂库存盘点表Excel"""
    import openpyxl
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter
    from io import BytesIO

    merchant = get_merchant(request)
    factory = get_object_or_404(Factory, pk=pk, merchant=merchant)
    inventories = factory.inventories.all().order_by('category', 'name')

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '库存盘点表'

    # ===== 样式定义 =====
    title_font = Font(name='微软雅黑', size=16, bold=True)
    subtitle_font = Font(name='微软雅黑', size=10, color='666666')
    header_font = Font(name='微软雅黑', size=11, bold=True, color='FFFFFF')
    normal_font = Font(name='微软雅黑', size=10)
    category_font = Font(name='微软雅黑', size=11, bold=True, color='1a56db')
    thin_border = Border(
        left=Side(style='thin', color='000000'),
        right=Side(style='thin', color='000000'),
        top=Side(style='thin', color='000000'),
        bottom=Side(style='thin', color='000000')
    )
    center_align = Alignment(horizontal='center', vertical='center', wrap_text=True)
    left_align = Alignment(horizontal='left', vertical='center', wrap_text=True)
    header_fill = PatternFill(start_color='2563eb', end_color='2563eb', fill_type='solid')
    category_fill = PatternFill(start_color='dbeafe', end_color='dbeafe', fill_type='solid')

    # ===== 第1行：标题 =====
    ws.merge_cells('A1:H1')
    ws['A1'] = f'{factory.name} — 库存盘点表'
    ws['A1'].font = title_font
    ws['A1'].alignment = center_align
    ws.row_dimensions[1].height = 32

    # ===== 第2行：信息 =====
    ws.merge_cells('A2:H2')
    ws['A2'] = f'导出时间：{timezone.now().strftime("%Y年%m月%d日 %H:%M")}    共 {inventories.count()} 项'
    ws['A2'].font = subtitle_font
    ws['A2'].alignment = Alignment(horizontal='center', vertical='center')
    ws.row_dimensions[2].height = 22

    # 空行
    ws.row_dimensions[3].height = 8

    # ===== 第4行：表头 =====
    headers = ['序号', '名称', '分类', '系统数量', '单位', '盘点数量', '差异', '备注']
    col_widths = [6, 38, 14, 14, 8, 14, 14, 30]
    for idx, (header, width) in enumerate(zip(headers, col_widths), 1):
        cell = ws.cell(row=4, column=idx, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_align
        cell.border = thin_border
        ws.column_dimensions[get_column_letter(idx)].width = width
    ws.row_dimensions[4].height = 26

    # ===== 数据行 =====
    current_row = 5
    current_category = None
    seq = 0

    for inv in inventories:
        # 分类分隔行（新分类时插入）
        if inv.category != current_category:
            if current_category is not None:
                current_row += 1  # 空一行
            ws.merge_cells(f'A{current_row}:H{current_row}')
            cell = ws.cell(row=current_row, column=1, value=f'▸ {inv.category or "未分类"}')
            cell.font = category_font
            cell.fill = category_fill
            cell.alignment = left_align
            cell.border = thin_border
            for c in range(2, 9):
                ws.cell(row=current_row, column=c).border = thin_border
            ws.row_dimensions[current_row].height = 24
            current_row += 1
            current_category = inv.category

        seq += 1
        row_data = [
            seq,
            inv.name,
            inv.category or '',
            inv.quantity or '',
            inv.unit or '',
            '',  # 盘点数量（空白供手写）
            '',  # 差异（空白）
            inv.notes or '',
        ]

        for idx, val in enumerate(row_data, 1):
            cell = ws.cell(row=current_row, column=idx, value=val)
            cell.font = normal_font
            cell.border = thin_border
            if idx == 1:
                cell.alignment = center_align
            elif idx in (6, 7):
                cell.fill = PatternFill(start_color='fffbeb', end_color='fffbeb', fill_type='solid')
                cell.alignment = center_align
            else:
                cell.alignment = left_align

        ws.row_dimensions[current_row].height = 22
        current_row += 1

    # ===== 底部签名区 =====
    current_row += 1
    ws.merge_cells(f'A{current_row}:D{current_row}')
    ws.cell(row=current_row, column=1, value='盘点人签字：__________________')
    ws.cell(row=current_row, column=1).font = normal_font
    ws.cell(row=current_row, column=1).alignment = left_align

    ws.merge_cells(f'E{current_row}:H{current_row}')
    ws.cell(row=current_row, column=5, value='审核人签字：__________________')
    ws.cell(row=current_row, column=5).font = normal_font
    ws.cell(row=current_row, column=5).alignment = left_align

    # ===== 冻结窗格 & 打印设置 =====
    ws.freeze_panes = 'A5'
    ws.sheet_properties.pageSetUpPr = openpyxl.worksheet.properties.PageSetupProperties(fitToPage=True)
    ws.page_setup.orientation = 'landscape'
    ws.page_setup.fitToWidth = 1
    ws.print_options.gridLines = False

    # ===== 输出 =====
    output = BytesIO()
    wb.save(output)
    output.seek(0)

    filename = f"库存盘点表_{factory.name}_{timezone.now().strftime('%Y%m%d')}.xlsx"
    response = HttpResponse(
        output.read(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


# ==================== 商品规格管理 ====================

@login_required
@merchant_required
def spec_list(request):
    """商品规格列表"""
    merchant = get_merchant(request)
    # 平台预设规格
    preset_specs = ProductSpec.objects.filter(is_platform_preset=True)
    # 商家自己的规格状态（上下架）
    merchant_specs = {s.product_name+'_'+s.material+'_'+s.thickness: s for s in ProductSpec.objects.filter(merchant=merchant)}
    specs = []
    from utils.pricing_tiers import is_etching_product, TIER_PRICES, should_include_product_spec
    show_platform_reference = bool(getattr(merchant, 'allow_platform_price_reference', False))
    for ps in preset_specs:
        if not should_include_product_spec(ps.product_name, ps.material):
            continue
        key = ps.product_name+'_'+ps.material+'_'+ps.thickness
        ms = merchant_specs.get(key)
        # 价格显示文本
        if not show_platform_reference:
            price_display = '商家自定'
        elif is_etching_product(ps.product_name):
            price_1 = TIER_PRICES[1].get(ps.thickness, '-')
            price_2 = TIER_PRICES[2].get(ps.thickness, '-')
            price_3 = TIER_PRICES[3].get(ps.thickness, '-')
            price_display = f'1档¥{price_1} / 2档¥{price_2} / 3档¥{price_3}/cm²'
        else:
            price_display = f'¥{ps.unit_price}/cm²'
        specs.append({
            'preset': ps,
            'merchant': ms,
            'is_active': ms.is_active if ms else True,
            'price_display': price_display,
        })
    custom_requests = CustomSpecRequest.objects.filter(merchant=merchant).order_by('-created_at')[:5]
    return render(request, 'merchant/spec_list.html', {
        'specs': specs,
        'custom_requests': custom_requests,
        'show_platform_reference': show_platform_reference,
    })


@login_required
@merchant_required
def spec_toggle(request):
    """上架/下架规格"""
    if request.method == 'POST':
        merchant = get_merchant(request)
        spec_id = request.POST.get('spec_id')
        preset = get_object_or_404(ProductSpec, pk=spec_id, is_platform_preset=True)
        # 查找或创建商家规格记录
        spec, created = ProductSpec.objects.get_or_create(
            merchant=merchant, product_name=preset.product_name, material=preset.material,
            thickness=preset.thickness,
            defaults={
                'unit_price': preset.unit_price if getattr(merchant, 'allow_platform_price_reference', False) else Decimal('0'),
                'is_platform_preset': False,
                'is_active': True,
            }
        )
        spec.is_active = not spec.is_active
        spec.save(update_fields=['is_active'])
        return JsonResponse({'success': True, 'is_active': spec.is_active})
    return JsonResponse({'success': False}, status=400)


@login_required
@merchant_required
def spec_custom_request(request):
    """申请非标规格"""
    merchant = get_merchant(request)
    if request.method == 'POST':
        CustomSpecRequest.objects.create(
            merchant=merchant,
            material=request.POST.get('material'),
            process_type=request.POST.get('process_type', ''),
            thickness=request.POST.get('thickness'),
            description=request.POST.get('description', ''),
        )
        messages.success(request, '非标规格申请已提交，等待平台审核')
        return redirect('spec_list')
    return render(request, 'merchant/spec_custom_request.html')


# ==================== 订单管理 ====================

ORDER_EXPORT_MAX = 5000


def _merchant_order_date_range_from_request(request):
    """解析日期筛选；支持 date_preset=today|week|month|year，覆盖 date_from/date_to。"""
    from datetime import timedelta

    today = timezone.now().date()
    preset = (request.GET.get('date_preset') or '').strip()
    date_from = (request.GET.get('date_from') or '').strip()
    date_to = (request.GET.get('date_to') or '').strip()

    if preset == 'today':
        date_from = date_to = today.isoformat()
    elif preset == 'week':
        date_from = (today - timedelta(days=today.weekday())).isoformat()
        date_to = today.isoformat()
    elif preset == 'month':
        date_from = today.replace(day=1).isoformat()
        date_to = today.isoformat()
    elif preset == 'year':
        date_from = today.replace(month=1, day=1).isoformat()
        date_to = today.isoformat()
    else:
        preset = ''

    return date_from, date_to, preset


def _unprocessed_order_ids(merchant):
    """
    【2026-08-07 新口径】"未处理"订单 id 子查询：
    状态处于客服待处理区间（CS_UNPROCESSED_STATUSES），
    且存在"有源文件但尚未关联制版文件"的订单明细。
    已下载制版文件不再算已处理；全部明细关联制版文件才算已处理。
    """
    from django.db.models import Q
    return Order.objects.filter(
        merchant=merchant, is_submitted=True,
        status__in=CS_UNPROCESSED_STATUSES,
    ).filter(
        Q(items__file__isnull=False) & ~Q(items__file=''),
    ).filter(
        Q(items__plate_file__isnull=True) | Q(items__plate_file=''),
    ).values_list('id', flat=True)


def _order_is_unprocessed(order):
    """单订单"未处理"判定（与 _unprocessed_order_ids 同口径，内存版）。"""
    return (
        order.status in CS_UNPROCESSED_STATUSES
        and any(bool(it.file) and not bool(it.plate_file) for it in order.items.all())
    )


def _filter_merchant_orders(request, merchant):
    """
    按 GET 参数过滤商家已提交订单，供列表与导出共用。
    返回 (queryset, filters_dict)。
    """
    from django.db.models import Q

    status_filter = (request.GET.get('status') or '').strip()
    statement_status = (request.GET.get('statement_status') or '').strip()
    customer_query = (request.GET.get('customer') or '').strip()
    order_sn = (request.GET.get('order_sn') or '').strip()
    factory_id = (request.GET.get('factory') or '').strip()
    need_invoice = (request.GET.get('need_invoice') or '').strip()
    unprocessed_only = (request.GET.get('unprocessed') or '').strip()
    date_from, date_to, date_preset = _merchant_order_date_range_from_request(request)

    orders = merchant.orders.filter(is_submitted=True).select_related(
        'customer__customer_profile', 'factory', 'statement',
    ).prefetch_related('items', 'plate_layout', 'complaints')

    if status_filter:
        orders = orders.filter(status=status_filter)
    if date_from:
        orders = orders.filter(created_at__date__gte=date_from)
    if date_to:
        orders = orders.filter(created_at__date__lte=date_to)
    if customer_query:
        orders = orders.filter(
            Q(customer__phone__icontains=customer_query)
            | Q(customer__customer_profile__company_name__icontains=customer_query)
            | Q(customer__customer_profile__real_name__icontains=customer_query)
        )
    if order_sn:
        orders = orders.filter(sn__icontains=order_sn)
    if factory_id:
        orders = orders.filter(factory_id=factory_id)
    if need_invoice == '1':
        orders = orders.filter(customer__customer_profile__need_invoice=True)
    elif need_invoice == '0':
        orders = orders.filter(
            Q(customer__customer_profile__need_invoice=False)
            | Q(customer__customer_profile__isnull=True)
        )
    if unprocessed_only == '1':
        orders = orders.filter(id__in=_unprocessed_order_ids(merchant))

    if statement_status == 'unsettled':
        orders = orders.filter(status='received', is_settled=False, statement__isnull=True)
    elif statement_status == 'statemented':
        orders = orders.filter(statement__isnull=False, is_settled=False)
    elif statement_status == 'settled':
        orders = orders.filter(is_settled=True)

    filters = {
        'status_filter': status_filter,
        'statement_status': statement_status,
        'customer_query': customer_query,
        'order_sn': order_sn,
        'factory_id': factory_id,
        'need_invoice': need_invoice,
        'unprocessed_only': unprocessed_only,
        'date_from': date_from,
        'date_to': date_to,
        'date_preset': date_preset,
    }
    return orders, filters


def _aggregate_merchant_order_stats(orders_qs):
    """当前筛选结果的金额/面积/对账统计（补版单金额按 0，与列表展示一致）。"""
    from django.db.models import Sum, Count, Q
    from django.db.models.functions import Coalesce

    billable = orders_qs.exclude(order_type='remake')
    zero = Decimal('0')

    order_count = orders_qs.count()
    total_amount = billable.aggregate(s=Sum('total_amount'))['s'] or zero
    unsettled_amount = billable.filter(
        status='received', is_settled=False, statement__isnull=True,
    ).aggregate(s=Sum('total_amount'))['s'] or zero
    statemented_amount = billable.filter(
        statement__isnull=False, is_settled=False,
    ).aggregate(s=Sum('total_amount'))['s'] or zero
    settled_amount = billable.filter(is_settled=True).aggregate(s=Sum('total_amount'))['s'] or zero
    total_area = OrderItem.objects.filter(order__in=orders_qs).aggregate(
        s=Coalesce(Sum('area'), zero),
    )['s'] or zero

    return {
        'order_count': order_count,
        'total_amount': total_amount,
        'total_area': total_area,
        'unsettled_amount': unsettled_amount,
        'statemented_amount': statemented_amount,
        'settled_amount': settled_amount,
    }


def _order_reconcile_label(order):
    """列表/导出用对账状态文案。"""
    if order.is_settled:
        return '已结清'
    if order.statement_id:
        return '已对账'
    if order.status == 'received':
        return '未对账'
    return '-'


@login_required
@merchant_required
def merchant_orders(request):
    """商家订单列表：筛选、统计、对账展示"""
    from django.db.models import Case, IntegerField, Value, When

    merchant = get_merchant(request)
    orders, filters = _filter_merchant_orders(request, merchant)
    order_stats = _aggregate_merchant_order_stats(orders)

    orders = orders.annotate(
        unprocessed_rank=Case(
            When(
                id__in=_unprocessed_order_ids(merchant),
                then=Value(0),
            ),
            default=Value(1),
            output_field=IntegerField(),
        )
    ).order_by('unprocessed_rank', '-created_at')

    from utils.kuaidi100 import query_order_tracking, format_tracking_data
    now = timezone.now()
    for order in orders:
        order.is_unprocessed = _order_is_unprocessed(order)
        order.sla_status = None
        order.sla_label = '-'
        order.sla_class = ''
        order.reconcile_label = _order_reconcile_label(order)

        order.tracking_summary = None
        if order.status in ('shipped', 'received') and order.tracking_number:
            if order.tracking_status and order.tracking_last_context:
                order.tracking_summary = order.get_tracking_summary()
            else:
                try:
                    result = query_order_tracking(order)
                    if result['success']:
                        tracking_data = format_tracking_data(result['data'])
                        order.update_tracking_cache(tracking_data)
                        order.tracking_summary = order.get_tracking_summary()
                except Exception:
                    pass

        if order.status == 'pending_confirm' and order.file_uploaded_at:
            elapsed = (now - order.file_uploaded_at).total_seconds() / 60
            if order.customer_service_processed_at:
                order.sla_status = 'done'
                order.sla_label = '已处理'
                order.sla_class = 'bg-secondary'
            elif elapsed > 30:
                order.sla_status = 'overdue'
                order.sla_label = f'已超{int(elapsed - 30)}分'
                order.sla_class = 'bg-danger'
            elif elapsed > 15:
                order.sla_status = 'warning'
                order.sla_label = f'剩{int(30 - elapsed)}分'
                order.sla_class = 'bg-warning text-dark'
            else:
                order.sla_status = 'normal'
                order.sla_label = '正常'
                order.sla_class = 'bg-success'
        elif order.status == 'in_production' and order.factory_notified_at:
            if order.factory_downloaded_at:
                order.sla_status = 'done'
                order.sla_label = '已下载'
                order.sla_class = 'bg-secondary'
            else:
                elapsed = (now - order.factory_notified_at).total_seconds() / 60
                if elapsed > 30:
                    order.sla_status = 'overdue'
                    order.sla_label = f'已超{int(elapsed - 30)}分'
                    order.sla_class = 'bg-danger'
                elif elapsed > 15:
                    order.sla_status = 'warning'
                    order.sla_label = f'剩{int(30 - elapsed)}分'
                    order.sla_class = 'bg-warning text-dark'
                else:
                    order.sla_status = 'normal'
                    order.sla_label = '正常'
                    order.sla_class = 'bg-success'

    factories = Factory.objects.filter(merchant=merchant, is_active=True).order_by('name')
    more_open = any([
        filters['order_sn'],
        filters['factory_id'],
        filters['need_invoice'],
        filters['unprocessed_only'] == '1',
        filters['date_preset'],
    ])

    return render(request, 'merchant/orders.html', {
        'orders': orders,
        'status_choices': Order.STATUS_CHOICES,
        'status_filter': filters['status_filter'],
        'statement_status': filters['statement_status'],
        'customer_query': filters['customer_query'],
        'order_sn': filters['order_sn'],
        'factory_id': filters['factory_id'],
        'need_invoice': filters['need_invoice'],
        'unprocessed_only': filters['unprocessed_only'],
        'date_from': filters['date_from'],
        'date_to': filters['date_to'],
        'date_preset': filters['date_preset'],
        'order_stats': order_stats,
        'factories': factories,
        'more_filters_open': more_open,
        'can_order_delete': staff_has_permission(request.user, 'order_delete'),
        'export_query': request.GET.urlencode(),
    })


@login_required
@merchant_required
@staff_permission('order_view', 'order_edit', 'order_production', 'design_layout', 'finance_manage')
def merchant_orders_export(request):
    """按当前筛选导出订单 + 明细 Excel。"""
    import io
    import openpyxl
    from openpyxl.styles import Font, Alignment, Border, Side, PatternFill

    merchant = get_merchant(request)
    orders_qs, _filters = _filter_merchant_orders(request, merchant)
    count = orders_qs.count()
    if count == 0:
        messages.warning(request, '当前筛选下没有可导出的订单')
        return redirect(f"{reverse('merchant_orders')}?{request.GET.urlencode()}")
    if count > ORDER_EXPORT_MAX:
        messages.error(
            request,
            f'当前筛选共 {count} 单，超过导出上限 {ORDER_EXPORT_MAX}，请缩小筛选范围后再导出',
        )
        return redirect(f"{reverse('merchant_orders')}?{request.GET.urlencode()}")

    orders = list(orders_qs.order_by('-created_at'))

    wb = openpyxl.Workbook()
    ws_orders = wb.active
    ws_orders.title = '订单'
    header_font = Font(name='微软雅黑', size=11, bold=True)
    normal_font = Font(name='微软雅黑', size=10)
    border = Border(
        left=Side(style='thin', color='CCCCCC'),
        right=Side(style='thin', color='CCCCCC'),
        top=Side(style='thin', color='CCCCCC'),
        bottom=Side(style='thin', color='CCCCCC'),
    )
    fill = PatternFill(start_color='E3F2FD', end_color='E3F2FD', fill_type='solid')
    center = Alignment(horizontal='center', vertical='center')

    order_headers = [
        '订单号', '客户公司', '客户手机', '状态', '对账状态', '金额',
        '下单时间', '工厂', '是否需开票', '对账单号',
    ]
    for col, h in enumerate(order_headers, 1):
        cell = ws_orders.cell(row=1, column=col, value=h)
        cell.font = header_font
        cell.fill = fill
        cell.border = border
        cell.alignment = center

    for row_idx, order in enumerate(orders, start=2):
        profile = safe_get_related(order.customer, 'customer_profile')
        company = ''
        need_inv = '否'
        if profile:
            company = profile.company_name or profile.real_name or ''
            need_inv = '是' if profile.need_invoice else '否'
        amount = Decimal('0') if order.order_type == 'remake' else (order.total_amount or Decimal('0'))
        values = [
            order.sn or '',
            company,
            order.customer.phone if order.customer_id else '',
            order.get_status_display(),
            _order_reconcile_label(order),
            float(amount),
            timezone.localtime(order.created_at).strftime('%Y-%m-%d %H:%M') if order.created_at else '',
            order.factory.name if order.factory_id else '',
            need_inv,
            order.statement.sn if order.statement_id else '',
        ]
        for col, val in enumerate(values, 1):
            cell = ws_orders.cell(row=row_idx, column=col, value=val)
            cell.font = normal_font
            cell.border = border

    ws_items = wb.create_sheet('明细')
    item_headers = [
        '订单号', '品名', '材质', '厚度(mm)', '尺寸(mm)', '数量', '面积(cm²)', '小计',
    ]
    for col, h in enumerate(item_headers, 1):
        cell = ws_items.cell(row=1, column=col, value=h)
        cell.font = header_font
        cell.fill = fill
        cell.border = border
        cell.alignment = center

    item_row = 2
    for order in orders:
        for item in order.items.all():
            values = [
                order.sn or '',
                item.get_product_name_display(),
                item.get_material_display(),
                str(item.thickness or ''),
                f'{item.length_mm}×{item.width_mm}',
                item.quantity,
                float(item.area or 0),
                float(item.subtotal or 0),
            ]
            for col, val in enumerate(values, 1):
                cell = ws_items.cell(row=item_row, column=col, value=val)
                cell.font = normal_font
                cell.border = border
            item_row += 1

    for ws in (ws_orders, ws_items):
        for col in ws.columns:
            max_len = 10
            col_letter = col[0].column_letter
            for cell in col[:200]:
                try:
                    max_len = max(max_len, min(len(str(cell.value or '')), 40))
                except Exception:
                    pass
            ws.column_dimensions[col_letter].width = max_len + 2

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    stamp = timezone.now().strftime('%Y%m%d_%H%M')
    filename = f'订单导出_{stamp}.xlsx'
    response = HttpResponse(
        buffer.read(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@login_required
@merchant_required
@staff_permission('order_delete')
@require_POST
@transaction.atomic
def merchant_delete_order(request, order_id):
    """总管理员删除订单（硬删除，用于清理测试单等）。已支付未结清时退回信用额度。"""
    merchant = get_merchant(request)
    order = get_object_or_404(Order, pk=order_id, merchant=merchant, is_submitted=True)
    order_sn = order.sn
    if order.status == 'paid' and not order.is_settled:
        from utils.credit import release_credit
        release_credit(order.customer, order.total_amount)
    order.delete()
    messages.success(request, f'已删除订单 {order_sn}')
    return redirect('merchant_orders')


@login_required
@merchant_required
def merchant_order_detail(request, order_id):
    """商家订单详情"""
    merchant = get_merchant(request)
    order = get_object_or_404(
        Order.objects.select_related(
            'delivery_address', 'customer', 'customer__customer_profile', 'factory',
        ).prefetch_related('communications__sender'),
        pk=order_id, merchant=merchant,
    )
    factories = get_staff_accessible_factories(request.user, merchant)
    designers = StaffProfile.objects.filter(merchant=merchant, is_active=True, role__name='designer')
    if request.method == 'POST':
        action = request.POST.get('action')

        def _deny(*perm_codes):
            if staff_has_permission(request.user, *perm_codes):
                return None
            messages.error(request, '您没有访问此功能的权限')
            return redirect('merchant_order_detail', order_id=order_id)

        def _deny_unpriced_order():
            unpriced_items = list(order.items.filter(unit_price__lte=0))
            if unpriced_items:
                try:
                    profile = order.customer.get_effective_customer_profile()
                    from utils.pricing_tiers import get_customer_price
                    refreshed = False
                    for item in unpriced_items:
                        unit_price = get_customer_price(
                            profile,
                            item.product_name,
                            item.material,
                            item.thickness,
                        )
                        if unit_price and unit_price > 0:
                            item.unit_price = unit_price
                            item.save(update_fields=['unit_price'])
                            refreshed = True
                    if refreshed:
                        order.update_total()
                except Exception:
                    logger.exception('刷新未报价订单价格失败 order=%s', order.sn)

            if order.items.filter(unit_price__lte=0).exists() or order.total_amount <= 0:
                messages.error(request, '该订单存在未报价明细，请先为客户维护报价后再确认生产。')
                return redirect('merchant_order_detail', order_id=order_id)
            return None

        if action == 'communicate':
            denied = _deny('order_view', 'order_edit', 'order_production', 'design_layout')
            if denied:
                return denied
            content = request.POST.get('content', '').strip()
            if content:
                CommunicationLog.objects.create(order=order, sender=request.user, content=content)
                messages.success(request, '订单留言已发送')
            else:
                messages.error(request, '请填写留言内容')
            return redirect('merchant_order_detail', order_id=order_id)
        elif action == 'audit':
            denied = _deny('order_audit')
            if denied:
                return denied
            denied = _deny_unpriced_order()
            if denied:
                return denied
            # 审核通过 -> 待设计/已确认
            from django.utils import timezone
            order.transition_status('design_confirmed', operator=request.user, remark='商家审核通过')
            order.customer_service_processed_at = timezone.now()  # 【新增】记录客服处理时间
            # 自动拼版：为该订单生成拼版建议
            auto_generate_plate_layout_for_order(order)
            order.plate_status = 'auto_generated'
            order.save(update_fields=['plate_status', 'customer_service_processed_at'])
            messages.success(request, '订单已审核通过，系统已自动拼版，请设计师确认')
        elif action == 'assign_design':
            denied = _deny('order_audit', 'design_layout')
            if denied:
                return denied
            denied = _deny_unpriced_order()
            if denied:
                return denied
            designer_id = request.POST.get('designer_id')
            if designer_id:
                order.design_assigned_to_id = designer_id
                order.save(update_fields=['design_assigned_to'])
                order.transition_status('design_confirmed', operator=request.user, remark='已分配设计岗')
                messages.success(request, '已分配给设计人员')
        elif action == 'arrange_production':
            denied = _deny('order_production')
            if denied:
                return denied
            if order.status not in ('paid', 'design_confirmed'):
                messages.error(request, '当前订单状态不支持安排生产')
                return redirect('merchant_order_detail', order_id=order_id)
            denied = _deny_unpriced_order()
            if denied:
                return denied
            factory_id = request.POST.get('factory_id')
            cycle = request.POST.get('production_cycle')
            if factory_id and cycle:
                # 检查是否已完成拼版（兼容旧版 PlateLayout 和 新版 PlateBatch）
                has_layout = False
                plate_layout = getattr(order, 'plate_layout', None)
                if plate_layout and plate_layout.layout_data:
                    has_layout = True
                if order.plate_batch_items.exists():
                    has_layout = True
                if not has_layout:
                    messages.error(request, '该订单尚未完成拼版，请先安排设计师拼版')
                    return redirect('merchant_order_detail', order_id=order_id)
                if order.plate_status != 'confirmed':
                    messages.error(request, '请先确认拼版后再安排生产')
                    return redirect('merchant_order_detail', order_id=order_id)
                factory = get_object_or_404(Factory, pk=factory_id, merchant=merchant, is_active=True)
                if not staff_can_access_factory(request.user, factory, merchant):
                    messages.error(request, '您没有该工厂的操作权限')
                    return redirect('merchant_order_detail', order_id=order_id)
                from django.utils import timezone
                order.production_cycle = int(cycle)
                order.factory_notified_at = timezone.now()
                apply_factory_to_order(order, factory)
                order.save(update_fields=['production_cycle', 'factory_notified_at'])
                order.transition_status('in_production', operator=request.user, remark=f'已安排生产（{factory.name}）')
                # 同步更新 PlateBatch
                for pbi in order.plate_batch_items.all():
                    pb = pbi.plate_batch
                    if pb.status in ('auto_generated', 'confirmed'):
                        pb.status = 'in_production'
                        pb.factory_id = factory.id
                        pb.save(update_fields=['status', 'factory'])
                messages.success(request, f'生产已安排至{factory.name}，工厂将在下个整点收到订单')
        elif action == 'reject':
            denied = _deny('order_audit')
            if denied:
                return denied
            reason = request.POST.get('rejection_reason', '')
            order.rejection_reason = reason
            order.save(update_fields=['rejection_reason'])
            order.transition_status('info_error', operator=request.user, remark=f'无法生产: {reason}')
            messages.info(request, '订单已驳回')
        elif action == 'ship':
            denied = _deny('order_ship')
            if denied:
                return denied
            ship_mode = request.POST.get('ship_mode', 'normal')
            ok, msg = _ship_order_from_board(
                order, ship_mode, request.POST, request.FILES, request.user,
            )
            if ok:
                messages.success(request, msg)
            else:
                messages.error(request, msg)
        elif action in ('mark_paid', 'retry_credit_payment'):
            denied = _deny('finance_manage')
            if denied:
                return denied
            from utils.credit import retry_pending_payment_order

            if action == 'mark_paid' and order.status != 'pending_payment':
                order.transition_status('paid', operator=request.user, remark='线下支付已确认')
                messages.success(request, '已标记为已支付')
            else:
                ok, msg = retry_pending_payment_order(order, request.user)
                if ok:
                    messages.success(request, msg)
                else:
                    messages.error(request, msg)
                return redirect('merchant_order_detail', order_id=order_id)
        elif action == 'mark_offline_file_processed':
            denied = _deny('order_edit')
            if denied:
                return denied
            # 客服已线下处理文件：仅打标，不结清、不释放额度
            if order.customer_service_processed_at:
                messages.info(request, '该订单已标记为线下处理过文件')
            else:
                order.customer_service_processed_at = timezone.now()
                order.save(update_fields=['customer_service_processed_at'])
                messages.success(request, '已标记：已线下处理文件（未结清、未释放额度）')
        elif action == 'reupload_file':
            denied = _deny('design_layout')
            if denied:
                return denied
            # 设计师重新上传处理后的文件
            item_id = request.POST.get('item_id')
            item = get_object_or_404(OrderItem, pk=item_id, order=order)
            if request.FILES.get('pdf_file'):
                file = request.FILES['pdf_file']
                ext = os.path.splitext(file.name)[1].lower()
                if ext not in ('.pdf', '.ai'):
                    messages.error(request, '仅支持PDF或AI格式文件')
                    return redirect('merchant_order_detail', order_id=order_id)
                # 保存新文件
                import uuid
                filename = f"order_files/{order.customer.id}/{uuid.uuid4().hex}{ext}"
                path = default_storage.save(filename, file)
                item.file = path
                item.save(update_fields=['file'])
                # 自动重新拼版
                try:
                    auto_generate_plate_layout_for_order(order)
                    order.plate_status = 'auto_generated'
                    order.save(update_fields=['plate_status'])
                    messages.success(request, f'文件已重新上传，系统已自动重新拼版，请设计师确认')
                except Exception as e:
                    messages.success(request, f'文件已重新上传，但自动拼版失败，请手动处理')
            else:
                messages.error(request, '请选择PDF文件')
        elif action == 'update_red_box':
            messages.error(request, '商户无权修改客户红框尺寸')
            return redirect('merchant_order_detail', order_id=order_id)
        elif action == 'merchant_cancel':
            denied = _deny('order_edit')
            if denied:
                return denied
            from utils.order_edit_policy import get_merchant_edit_policy
            policy = get_merchant_edit_policy(order)
            if not policy.can_cancel:
                messages.error(request, '当前订单状态不允许取消')
                return redirect('merchant_order_detail', order_id=order_id)
            reason = request.POST.get('cancel_reason', '').strip()
            if not reason:
                messages.error(request, '请填写取消原因')
                return redirect('merchant_order_detail', order_id=order_id)
            if order.status == 'paid' and not order.is_settled:
                from utils.credit import release_credit
                release_credit(order.customer, order.total_amount)
            order.transition_status(
                'cancelled', operator=request.user,
                remark=f'商户客服取消：{reason}',
            )
            messages.success(request, '订单已取消')
        elif action == 'update_order_info':
            denied = _deny('order_edit')
            if denied:
                return denied
            from utils.order_edit_policy import get_merchant_edit_policy
            from apps.accounts.models import Address
            policy = get_merchant_edit_policy(order)
            if not policy.can_edit_any:
                messages.error(request, '当前订单状态不允许修改')
                return redirect('merchant_order_detail', order_id=order_id)
            changes = []
            update_fields = []
            customer_message = request.POST.get('customer_message', '').strip()
            if policy.can_edit_order_notes:
                new_notes = request.POST.get('special_requests', order.special_requests or '')
                if new_notes != (order.special_requests or ''):
                    changes.append('订单备注')
                    order.special_requests = new_notes
                    update_fields.append('special_requests')
            if policy.can_edit_delivery:
                delivery_type = request.POST.get('delivery_type')
                if delivery_type in ('express', 'flash') and delivery_type != order.delivery_type:
                    changes.append('配送方式')
                    order.delivery_type = delivery_type
                    update_fields.append('delivery_type')
                addr_id = request.POST.get('delivery_address_id', '').strip()
                if addr_id:
                    addr = Address.objects.filter(pk=addr_id, user=order.customer).first()
                    if addr and order.delivery_address_id != addr.id:
                        changes.append('收货地址')
                        order.delivery_address = addr
                        update_fields.append('delivery_address')
            if policy.can_edit_urgent:
                urgent = request.POST.get('urgent') == 'on'
                if urgent != order.urgent:
                    changes.append('加急')
                    order.urgent = urgent
                    update_fields.append('urgent')
            if update_fields:
                order.save(update_fields=update_fields + ['updated_at'])
                if 'urgent' in update_fields:
                    order.update_total()
            for item in order.items.all():
                item_changed = False
                item_updates = []
                if policy.can_edit_item_notes:
                    key = f'item_special_{item.id}'
                    if key in request.POST:
                        val = request.POST.get(key, '')
                        if val != (item.special_requests or ''):
                            item.special_requests = val
                            item_updates.append('special_requests')
                            item_changed = True
                if policy.can_edit_depth:
                    key = f'item_depth_{item.id}'
                    if key in request.POST:
                        val = request.POST.get(key, '').strip()
                        if val and val != (item.depth or ''):
                            item.depth = val
                            item_updates.append('depth')
                            item_changed = True
                if item_changed:
                    item.save(update_fields=item_updates)
                    changes.append(f'明细#{str(item.id)[:8]}')
            if changes:
                if update_fields:
                    change_summary = ', '.join(changes)
                else:
                    change_summary = ', '.join(changes)
                OrderStatusLog.objects.create(
                    order=order,
                    from_status=order.status,
                    to_status=order.status,
                    operator=request.user,
                    remark=f'客服改单：{change_summary}',
                )
                if customer_message:
                    communication_content = f'订单信息已调整：{change_summary}\n{customer_message}'
                else:
                    communication_content = f'订单信息已调整：{change_summary}'
                CommunicationLog.objects.create(
                    order=order,
                    sender=request.user,
                    content=communication_content,
                )
                messages.success(request, f'已保存修改并同步到订单留言：{change_summary}')
            elif customer_message:
                CommunicationLog.objects.create(order=order, sender=request.user, content=customer_message)
                messages.success(request, '订单留言已发送')
            else:
                messages.info(request, '未检测到变更')
        return redirect('merchant_order_detail', order_id=order_id)

    # GET: 生成预检报告供商户/设计师参考
    import os
    from django.conf import settings
    from utils.pdf_preflight import preflight_pdf, generate_preflight_report_html
    preflight_reports = []
    has_file_issues = False
    for item in order.items.all():
        if item.file:
            try:
                from utils.pdf_processor import _get_pdf_local_path, cleanup_temp_pdf_path
                rel_name = item.file.name
                local_path = _get_pdf_local_path(rel_name)
                if local_path:
                    try:
                        report = preflight_pdf(local_path, min_line_width_mm=0.12)
                        preflight_reports.append({
                            'item_id': str(item.id),
                            'item_label': f"{item.get_product_name_display()} #{str(item.id)[:8]}",
                            'report_html': generate_preflight_report_html(report),
                            'pass': report['pass'],
                        })
                        if not report['pass']:
                            has_file_issues = True
                    finally:
                        cleanup_temp_pdf_path(local_path, rel_name)
            except Exception:
                pass

    # 【新增】为没有预览图的旧订单生成预览图
    for item in order.items.all():
        if item.file and not item.preview_image:
            try:
                from utils.pdf_processor import generate_pdf_preview
                preview_filename = f"previews/{item.id}.png"
                preview_path = os.path.join(settings.MEDIA_ROOT, preview_filename)
                if not os.path.exists(preview_path):
                    generate_pdf_preview(item.file.name, preview_filename, dpi=150)
                if os.path.exists(preview_path):
                    item.preview_image = preview_filename
                    item.save(update_fields=['preview_image'])
            except Exception:
                pass

        # 红框预览与计费同源：清洗说明标签框后按 red_box_data 精确裁剪
        if item.file:
            try:
                from utils.pdf_processor import heal_order_item_red_box_previews
                heal_order_item_red_box_previews(item)
            except Exception:
                pass
        


    # 查询快递100物流轨迹
    tracking_data = None
    tracking_query_error = ''
    if order.tracking_number:
        from utils.kuaidi100 import query_order_tracking, format_tracking_data
        result = query_order_tracking(order)
        if result['success']:
            tracking_data = format_tracking_data(result['data'])
            if tracking_data:
                order.update_tracking_cache(tracking_data)
        else:
            tracking_query_error = result.get('message', '查询失败')

    # 计算时效追踪数据（分钟）
    from django.utils import timezone
    now = timezone.now()
    cs_elapsed = None
    cs_overdue = None
    cs_remaining = None
    if order.file_uploaded_at and not order.customer_service_processed_at:
        cs_elapsed = int((now - order.file_uploaded_at).total_seconds() / 60)
        if cs_elapsed > 30:
            cs_overdue = cs_elapsed - 30
        elif cs_elapsed > 15:
            cs_remaining = 30 - cs_elapsed
    fd_elapsed = None
    fd_overdue = None
    fd_remaining = None
    if order.factory_notified_at and not order.factory_downloaded_at:
        fd_elapsed = int((now - order.factory_notified_at).total_seconds() / 60)
        if fd_elapsed > 30:
            fd_overdue = fd_elapsed - 30
        elif fd_elapsed > 15:
            fd_remaining = 30 - fd_elapsed

    from utils.order_edit_policy import get_merchant_edit_policy
    from apps.accounts.models import Address
    from utils.credit import get_billing_profile

    customer_billing = get_billing_profile(order.customer)

    if request.method != 'POST':
        order.sync_items_pricing_with_red_boxes()

    from utils.order_preview import enrich_merchant_order_items
    enrich_merchant_order_items(order)

    # 【修复】使用本地代理 URL 显示红框预览图，避免 OSS 跨域问题
    from django.core.files.storage import default_storage
    order_items_list = list(order.items.all())
    for idx, item in enumerate(order_items_list):
        if item.red_box_previews and isinstance(item.red_box_previews, list):
            for i, preview in enumerate(item.red_box_previews):
                file_path = preview.get('file_path', '')
                if file_path.startswith('previews/'):
                    preview['file_path'] = default_storage.url(file_path)

    edit_policy = get_merchant_edit_policy(order)
    source_file_items = list(order.items.filter(file__isnull=False).exclude(file=''))

    return render(request, 'merchant/order_detail.html', {
        'order': order,
        'order_items': order_items_list,
        'factories': factories,
        'designers': designers,
        'preflight_reports': preflight_reports,
        'has_file_issues': has_file_issues,
        'tracking_data': tracking_data,
        'tracking_query_error': tracking_query_error,
        'cs_elapsed': cs_elapsed,
        'cs_overdue': cs_overdue,
        'cs_remaining': cs_remaining,
        'fd_elapsed': fd_elapsed,
        'fd_overdue': fd_overdue,
        'fd_remaining': fd_remaining,
        'edit_policy': edit_policy,
        'can_order_edit': staff_has_permission(request.user, 'order_edit'),
        'can_order_message': staff_has_permission(request.user, 'order_view', 'order_edit', 'order_production', 'design_layout'),
        'can_order_production': staff_has_permission(request.user, 'order_production'),
        'can_finance_manage': staff_has_permission(request.user, 'finance_manage'),
        'can_order_delete': staff_has_permission(request.user, 'order_delete'),
        'customer_billing': customer_billing,
        'customer_profile': safe_get_related(order.customer, 'customer_profile'),
        'customer_addresses': Address.objects.filter(user=order.customer),
        'source_file_count': len(source_file_items),
    })


@login_required
@merchant_required
@staff_permission('order_production')
def upload_production_photo(request, order_id):
    """上传生产/质检照片"""
    merchant = get_merchant(request)
    order = get_object_or_404(Order, pk=order_id, merchant=merchant)
    if request.method == 'POST' and request.FILES.get('photo'):
        ProductionPhoto.objects.create(
            order=order,
            photo_type=request.POST.get('photo_type', 'front'),
            image=request.FILES['photo'],
            uploaded_by=request.user,
        )
        messages.success(request, '照片已上传')
    return redirect('merchant_order_detail', order_id=order_id)


@login_required
@merchant_required
@staff_permission('order_view', 'order_ship', 'order_production')
def api_merchant_tracking_query(request, order_id):
    """商户端 AJAX：查询订单物流轨迹（快递100）"""
    merchant = get_merchant(request)
    order = get_object_or_404(
        Order.objects.select_related('delivery_address', 'customer'),
        pk=order_id, merchant=merchant,
    )
    if not order.tracking_number:
        return JsonResponse({'success': False, 'message': '该订单暂无物流单号', 'data': None})

    from utils.kuaidi100 import query_order_tracking, format_tracking_data
    try:
        result = query_order_tracking(order, force_refresh=(request.method == 'POST'))
        if result['success']:
            tracking_data = format_tracking_data(result['data'])
            if tracking_data:
                order.update_tracking_cache(tracking_data)
            return JsonResponse({
                'success': True,
                'message': '查询成功',
                'data': tracking_data,
            })
        return JsonResponse({
            'success': False,
            'message': result.get('message', '查询失败'),
            'data': None,
        })
    except Exception:
        logger.exception('商户物流查询失败 order=%s', order_id)
        return JsonResponse({'success': False, 'message': '查询异常，请稍后再试', 'data': None})


@login_required
@merchant_required
@staff_permission('order_audit')
def batch_process_orders(request):
    """批量处理订单（二级页面）：支持审核、拼版确认、安排生产、上传文件"""
    merchant = get_merchant(request)
    factories = get_staff_accessible_factories(request.user, merchant)

    if request.method == 'POST':
        order_ids_str = request.POST.get('order_ids', '')
        order_ids = [oid.strip() for oid in order_ids_str.split(',') if oid.strip()]
        if not order_ids:
            messages.warning(request, '未选择任何订单')
            return redirect('merchant_orders')

        success_count = 0
        error_msgs = []

        for oid in order_ids:
            try:
                order = Order.objects.get(pk=oid, merchant=merchant, is_submitted=True)
            except Order.DoesNotExist:
                continue

            action = None
            if request.POST.get(f'do_audit_{oid}'):
                action = 'audit'
            elif request.POST.get(f'do_confirm_{oid}'):
                action = 'confirm_plate'
            elif request.POST.get(f'do_arrange_{oid}'):
                action = 'arrange_production'
            elif request.POST.get(f'do_ship_{oid}'):
                action = 'ship'

            # 文件上传单独检测（不需要 checkbox）
            file_uploaded = False
            for item in order.items.all():
                file_key = f'file_{oid}_{item.id}'
                if file_key in request.FILES:
                    uploaded = request.FILES[file_key]
                    ext = os.path.splitext(uploaded.name)[1].lower()
                    if ext not in ('.pdf', '.ai'):
                        error_msgs.append(f'{order.sn}: 仅支持PDF或AI格式')
                        continue
                    import uuid
                    filename = f"order_files/{order.customer.id}/{uuid.uuid4().hex}{ext}"
                    path = default_storage.save(filename, uploaded)
                    item.file = path
                    item.save(update_fields=['file'])
                    file_uploaded = True
            if file_uploaded:
                try:
                    auto_generate_plate_layout_for_order(order)
                    order.plate_status = 'auto_generated'
                    order.save(update_fields=['plate_status'])
                except Exception:
                    pass
                success_count += 1
                # 如果同时有其他 action，也继续执行

            if not action:
                continue

            try:
                if action == 'audit':
                    if order.status == 'pending_confirm':
                        from django.utils import timezone
                        order.transition_status('design_confirmed', operator=request.user, remark='批量审核通过')
                        order.customer_service_processed_at = timezone.now()
                        auto_generate_plate_layout_for_order(order)
                        order.plate_status = 'auto_generated'
                        order.save(update_fields=['plate_status', 'customer_service_processed_at'])
                        success_count += 1
                    else:
                        error_msgs.append(f'{order.sn}: 当前状态不支持审核通过')

                elif action == 'confirm_plate':
                    if order.plate_status == 'auto_generated':
                        has_layout = False
                        layout = getattr(order, 'plate_layout', None)
                        if layout and layout.layout_data:
                            has_layout = True
                        if order.plate_batch_items.exists():
                            has_layout = True
                        if has_layout:
                            order.plate_status = 'confirmed'
                            order.save(update_fields=['plate_status'])
                            order.transition_status(
                                order.status, operator=request.user,
                                remark='拼版已确认，待安排生产工厂',
                            )
                            for pbi in order.plate_batch_items.all():
                                pb = pbi.plate_batch
                                if pb.status == 'auto_generated':
                                    pb.status = 'confirmed'
                                    pb.save(update_fields=['status'])
                            success_count += 1
                        else:
                            error_msgs.append(f'{order.sn}: 尚未生成拼版数据')
                    else:
                        error_msgs.append(f'{order.sn}: 拼版状态不支持确认')

                elif action == 'arrange_production':
                    if order.status in ('paid', 'design_confirmed'):
                        factory_id = request.POST.get(f'factory_{oid}')
                        cycle = request.POST.get(f'cycle_{oid}')
                        if factory_id and cycle:
                            has_layout = False
                            plate_layout = getattr(order, 'plate_layout', None)
                            if plate_layout and plate_layout.layout_data:
                                has_layout = True
                            if order.plate_batch_items.exists():
                                has_layout = True
                            if not has_layout:
                                error_msgs.append(f'{order.sn}: 该订单尚未完成拼版')
                                continue
                            factory = get_object_or_404(Factory, pk=factory_id, merchant=merchant, is_active=True)
                            if not staff_can_access_factory(request.user, factory, merchant):
                                error_msgs.append(f'{order.sn}: 无该工厂权限')
                                continue
                            if order.plate_status != 'confirmed':
                                error_msgs.append(f'{order.sn}: 请先确认拼版')
                                continue
                            from django.utils import timezone
                            order.production_cycle = int(cycle)
                            order.factory_notified_at = timezone.now()
                            apply_factory_to_order(order, factory)
                            order.save(update_fields=['production_cycle', 'factory_notified_at'])
                            order.transition_status('in_production', operator=request.user, remark=f'批量安排生产（{factory.name}）')
                            for pbi in order.plate_batch_items.all():
                                pb = pbi.plate_batch
                                if pb.status in ('auto_generated', 'confirmed'):
                                    pb.status = 'in_production'
                                    pb.factory_id = factory.id
                                    pb.save(update_fields=['status', 'factory'])
                            success_count += 1
                        else:
                            error_msgs.append(f'{order.sn}: 请选择工厂和发货时效')
                    else:
                        error_msgs.append(f'{order.sn}: 当前状态不支持安排生产')

                elif action == 'ship':
                    if order.status == 'in_production':
                        tracking = request.POST.get(f'tracking_{oid}', '')
                        company = request.POST.get(f'company_{oid}', '')
                        order.tracking_number = tracking
                        order.tracking_company = company
                        order.shipped_at = timezone.now()
                        order.save(update_fields=['tracking_number', 'tracking_company', 'shipped_at'])
                        order.transition_status('shipped', operator=request.user, remark='批量发货')
                        success_count += 1
                    else:
                        error_msgs.append(f'{order.sn}: 当前状态不支持发货')

            except Exception as e:
                error_msgs.append(f'{order.sn}: 处理失败 ({str(e)})')

        if success_count > 0:
            messages.success(request, f'成功处理 {success_count} 个订单')
        if error_msgs:
            for msg in error_msgs[:5]:
                messages.warning(request, msg)
            if len(error_msgs) > 5:
                messages.warning(request, f'还有 {len(error_msgs) - 5} 个订单处理失败')
        return redirect('merchant_orders')

    # GET
    order_ids_str = request.GET.get('order_ids', '')
    order_ids = [oid.strip() for oid in order_ids_str.split(',') if oid.strip()]
    if not order_ids:
        messages.warning(request, '未选择任何订单')
        return redirect('merchant_orders')

    orders = Order.objects.filter(
        pk__in=order_ids, merchant=merchant, is_submitted=True
    ).prefetch_related('items', 'plate_layout')

    # 按状态分组统计
    status_counts = {}
    for o in orders:
        status_counts[o.status] = status_counts.get(o.status, 0) + 1

    return render(request, 'merchant/batch_process_orders.html', {
        'orders': orders,
        'factories': factories,
        'status_counts': status_counts,
        'order_ids_str': order_ids_str,
    })


# ==================== 拼版工具 ====================

@login_required
@merchant_required
def plate_layout_orders(request):
    """设计岗：获取待拼版/待确认订单"""
    merchant = get_merchant(request)
    # 需要拼版的订单状态：design_confirmed（商家审核后）或 paid（客户信用额度支付后直接到账）
    eligible_statuses = ['design_confirmed', 'paid']
    # 设计岗只能看到自己的，管理员看到所有
    if request.user.user_type == 'merchant_staff' and request.user.staff_profile.role.name == 'designer':
        orders = merchant.orders.filter(design_assigned_to=request.user, status__in=eligible_statuses)
    else:
        orders = merchant.orders.filter(status__in=eligible_statuses)
    orders = orders.order_by('-created_at')
    # 分组：待确认拼版（系统自动生成） vs 待手动拼版（还未生成）
    pending_confirm = orders.filter(plate_status='auto_generated')
    pending_work = orders.filter(plate_status='none')
    return render(request, 'merchant/plate_layout_orders.html', {
        'pending_confirm': pending_confirm,
        'pending_work': pending_work,
    })


@login_required
@merchant_required
def plate_layout_work(request, order_id):
    """拼版工作台（支持多种拼版算法切换）"""
    merchant = get_merchant(request)
    order = get_object_or_404(Order, pk=order_id, merchant=merchant)
    items = order.items.all()
    
    # 算法选择
    ALGORITHMS = [
        ('shelf', '原生日志算法 (Shelf)'),
        ('maxrects', 'MaxRects（推荐·利用率最高）'),
        ('guillotine', 'Guillotine（平衡型）'),
        ('skyline', 'Skyline（快速型）'),
    ]
    algorithm = request.GET.get('algorithm', 'maxrects')
    if algorithm not in [a[0] for a in ALGORITHMS]:
        algorithm = 'maxrects'
    
    # 获取尺寸信息用于拼版算法
    rects = []
    for item in items:
        if item.length_mm and item.width_mm:
            rects.append({
                'id': str(item.id),
                'width': float(item.length_mm),
                'height': float(item.width_mm),
                'label': f"{item.get_material_display()}",
            })
    # 拼版建议
    suggestion = None
    if rects:
        suggestion = calculate_plate_layout_rectpack(rects, plate_width=600, plate_height=1000, algorithm=algorithm)
    layout = getattr(order, 'plate_layout', None)

    # 解析已保存的拼版数据（JSON字符串 -> dict）用于模板展示
    layout_data_parsed = {}
    if layout and layout.layout_data:
        try:
            layout_data_parsed = json.loads(layout.layout_data)
        except Exception:
            layout_data_parsed = {}
    # 如果已有保存的拼版数据，优先用它作为画布展示
    if layout_data_parsed:
        suggestion = layout_data_parsed

    # 计算画布缩放比例（画布固定高度500px，宽度按col-md-8约750px估算）
    CANVAS_WIDTH = 750
    CANVAS_HEIGHT = 500
    scaled_rectangles = []
    scaled_plate_width = 0
    scaled_plate_height = 0
    scale = 1.0
    
    # 预生成每个订单项的PDF预览图（用于拼版画布显示实际内容，带版类视觉效果）
    item_previews = {}
    for item in items:
        if item.file:
            try:
                file_path = os.path.join(settings.MEDIA_ROOT, item.file.name)
                if os.path.exists(file_path):
                    preview_filename = f"previews/plate_{order.id}_{item.id}.png"
                    from utils.plate_preview_effects import generate_effect_preview
                    preview_path = generate_effect_preview(
                        file_path, preview_filename,
                        product_name=item.product_name,
                        plate_type_key=getattr(item, 'plate_type', None),
                        dpi=150
                    )
                    if preview_path:
                        item_previews[str(item.id)] = settings.MEDIA_URL + preview_filename
            except Exception:
                pass
    
    if suggestion and suggestion.get('plate_width') and suggestion.get('plate_height'):
        pw = float(suggestion['plate_width'])
        ph = float(suggestion['plate_height'])
        scale_w = CANVAS_WIDTH / pw
        scale_h = CANVAS_HEIGHT / ph
        scale = min(scale_w, scale_h)
        scaled_plate_width = round(pw * scale, 1)
        scaled_plate_height = round(ph * scale, 1)
        for rect in suggestion.get('rectangles', []):
            rect_id = rect.get('id', '')
            scaled_rectangles.append({
                'id': rect_id,
                'x': round(float(rect.get('x', 0)) * scale, 1),
                'y': round(float(rect.get('y', 0)) * scale, 1),
                'width': round(float(rect.get('width', 0)) * scale, 1),
                'height': round(float(rect.get('height', 0)) * scale, 1),
                'label': rect.get('label', ''),
                'preview_url': item_previews.get(rect_id, ''),
            })

    if request.method == 'POST':
        action = request.POST.get('action', 'save')

        if action == 'save':
            data = json.loads(request.POST.get('layout_data', '{}'))
            note = request.POST.get('designer_note', '')
            layout_json = json.dumps(data, ensure_ascii=False)
            if layout:
                layout.layout_data = layout_json
                layout.designer_note = note
                layout.designer = request.user
                layout.save()
            else:
                PlateLayout.objects.create(order=order, layout_data=layout_json, designer_note=note, designer=request.user)
            messages.success(request, '拼版布局已保存')
            return redirect('plate_layout_orders')

        elif action == 'confirm_plate':
            # 设计师确认拼版：保存当前布局，确认拼版，自动下发到工厂
            data = json.loads(request.POST.get('layout_data', '{}'))
            note = request.POST.get('designer_note', '')
            layout_json = json.dumps(data, ensure_ascii=False)
            if layout:
                layout.layout_data = layout_json
                layout.designer_note = note
                layout.designer = request.user
                layout.save()
            else:
                PlateLayout.objects.create(order=order, layout_data=layout_json, designer_note=note, designer=request.user)
            # 确认拼版状态（工厂由「安排生产」环节指定）
            order.plate_status = 'confirmed'
            order.save(update_fields=['plate_status'])
            order.transition_status(
                order.status, operator=request.user,
                remark='设计师已确认拼版，待安排生产工厂',
            )
            messages.success(request, f'订单 {order.sn} 拼版已确认，请安排生产工厂')
            return redirect('plate_layout_orders')

        elif action == 'reject_plate':
            reason = request.POST.get('reject_reason', '')
            order.plate_status = 'rejected'
            order.save(update_fields=['plate_status'])
            OrderStatusLog.objects.create(
                order=order, from_status=order.status, to_status=order.status,
                operator=request.user, remark=f'设计师驳回拼版: {reason}'
            )
            messages.warning(request, f'订单 {order.sn} 拼版已驳回，原因：{reason}')
            return redirect('plate_layout_orders')

    # PDF预检报告
    preflight_reports = []
    import os
    from django.conf import settings
    from utils.pdf_preflight import preflight_pdf, generate_preflight_report_html
    for item in items:
        if item.file:
            try:
                file_path = os.path.join(settings.MEDIA_ROOT, item.file.name)
                if os.path.exists(file_path):
                    report = preflight_pdf(file_path, min_line_width_mm=0.12)
                    preflight_reports.append({
                        'item_id': str(item.id),
                        'item_label': f"{item.get_product_name_display()} #{item.id[:8]}",
                        'report_html': generate_preflight_report_html(report),
                        'pass': report['pass'],
                    })
            except Exception as e:
                pass

    return render(request, 'merchant/plate_layout_work.html', {
        'order': order,
        'items': items,
        'suggestion': suggestion,
        'suggestion_json': json.dumps(suggestion, ensure_ascii=False) if suggestion else '{}',
        'layout': layout,
        'layout_data_parsed': layout_data_parsed,
        'preflight_reports': preflight_reports,
        'scaled_rectangles': scaled_rectangles,
        'scaled_plate_width': scaled_plate_width,
        'scaled_plate_height': scaled_plate_height,
        'algorithm': algorithm,
        'algorithms': ALGORITHMS,
    })


# ==================== 岗位权限与子账号 ====================

@login_required
@merchant_admin_required
def staff_login_logs(request):
    merchant = get_merchant(request)
    logs = MerchantLoginLog.objects.select_related('user', 'role', 'staff_profile').filter(
        merchant=merchant,
    )

    keyword = (request.GET.get('q') or '').strip()
    role_name = (request.GET.get('role') or '').strip()
    login_method = (request.GET.get('method') or '').strip()

    if keyword:
        logs = logs.filter(
            models.Q(user__username__icontains=keyword)
            | models.Q(user__phone__icontains=keyword)
            | models.Q(ip_address__icontains=keyword)
        )
    if role_name:
        logs = logs.filter(role_name=role_name)
    if login_method:
        logs = logs.filter(login_method=login_method)

    paginator = Paginator(logs, 30)
    page_obj = paginator.get_page(request.GET.get('page'))
    roles = merchant.roles.all().order_by('name')

    return render(request, 'merchant/staff_login_logs.html', {
        'page_obj': page_obj,
        'logs': page_obj.object_list,
        'roles': roles,
        'keyword': keyword,
        'selected_role': role_name,
        'selected_method': login_method,
        'method_choices': MerchantLoginLog.LOGIN_METHOD_CHOICES,
    })


@login_required
@merchant_admin_required
def role_list(request):
    """岗位与权限管理"""
    merchant = get_merchant(request)
    roles = merchant.roles.all()
    return render(request, 'merchant/role_list.html', {'roles': roles})


@login_required
@merchant_admin_required
def role_edit(request, role_id):
    """编辑角色权限"""
    merchant = get_merchant(request)
    role = get_object_or_404(Role, pk=role_id, merchant=merchant)
    if request.method == 'POST':
        perms = request.POST.getlist('permissions')
        role.set_permissions(perms)
        role.save(update_fields=['permissions'])
        messages.success(request, '权限已更新')
        return redirect('role_list')
    all_permissions = [
        ('order_view', '查看订单'),
        ('order_audit', '审核订单'),
        ('order_edit', '改单/取消（客服）'),
        ('order_delete', '删除订单（总管理员）'),
        ('order_production', '安排生产'),
        ('order_ship', '发货管理'),
        ('design_layout', '拼版设计'),
        ('member_manage', '客户管理'),
        ('factory_manage', '工厂管理'),
        ('spec_manage', '商品管理'),
        ('subaccount_manage', '子账号管理'),
        ('finance_manage', '财务管理'),
    ]
    current_perms = role.permissions or {}
    return render(request, 'merchant/role_edit.html', {
        'role': role,
        'all_permissions': all_permissions,
        'current_perms': current_perms,
    })


@login_required
@merchant_admin_required
def subaccount_list(request):
    """子账号管理"""
    merchant = get_merchant(request)
    staff = merchant.staff.filter(user__user_type='merchant_staff')
    return render(request, 'merchant/subaccount_list.html', {
        'staff': staff,
        'max_count': merchant.max_sub_accounts,
        'current_count': staff.count(),
    })


@login_required
@merchant_admin_required
def subaccount_add(request):
    """新增子账号"""
    merchant = get_merchant(request)
    if merchant.staff.filter(user__user_type='merchant_staff').count() >= merchant.max_sub_accounts:
        messages.error(request, f'子账号数量已达上限 ({merchant.max_sub_accounts})')
        return redirect('subaccount_list')
    roles = merchant.roles.all()
    if request.method == 'POST':
        phone = request.POST.get('phone')
        username = request.POST.get('username')
        password = request.POST.get('password')
        role_id = request.POST.get('role_id')
        from apps.accounts.user_utils import phone_taken_for_type, suggest_username
        if phone_taken_for_type(phone, 'merchant_staff'):
            messages.error(request, '该手机号已注册商家员工账号')
        else:
            username = suggest_username(phone, 'merchant_staff', username or phone)
            user = User.objects.create_user(
                username=username, phone=phone, password=password,
                user_type='merchant_staff', is_approved=True
            )
            role = None
            if role_id:
                role = merchant.roles.filter(pk=role_id).first()
            if not role:
                role = merchant.roles.filter(name='customer_service').first()
            StaffProfile.objects.create(
                user=user, merchant=merchant, role=role,
            )
            staff = StaffProfile.objects.get(user=user)
            staff.allowed_factories.set(request.POST.getlist('allowed_factories'))
            messages.success(request, '子账号创建成功')
            return redirect('subaccount_list')
    factories = merchant.factories.filter(is_active=True)
    return render(request, 'merchant/subaccount_form.html', {'roles': roles, 'factories': factories, 'title': '新增子账号'})


@login_required
@merchant_admin_required
def subaccount_edit(request, staff_id):
    """编辑子账号"""
    merchant = get_merchant(request)
    staff = get_object_or_404(StaffProfile, pk=staff_id, merchant=merchant)
    roles = merchant.roles.all()
    if request.method == 'POST':
        username = (request.POST.get('username') or '').strip()
        if not username:
            messages.error(request, '请填写显示名称 / 用户名')
        elif (
            User.objects.filter(username=username)
            .exclude(pk=staff.user_id)
            .exists()
        ):
            messages.error(request, '该用户名已被占用，请换一个')
        else:
            if staff.user.username != username:
                staff.user.username = username
                staff.user.save(update_fields=['username'])
            staff.is_active = request.POST.get('is_active') == 'on'
            staff.role_id = request.POST.get('role_id') or None
            staff.save()
            staff.allowed_factories.set(request.POST.getlist('allowed_factories'))
            messages.success(request, '子账号已更新')
            return redirect('subaccount_list')
    factories = merchant.factories.filter(is_active=True)
    return render(request, 'merchant/subaccount_form.html', {
        'staff': staff, 'roles': roles, 'factories': factories, 'title': '编辑子账号'
    })


# ==================== 工厂生产看板 ====================

def _ship_order_from_board(order, ship_mode, post_data, files, operator, file_key='photo'):
    """
    生产看板发货：支持常规快递 / 顺丰扫码填地址 / 自行派送。
    返回 (ok: bool, message: str)
    """
    from utils.kuaidi100 import subscribe_order_tracking

    ship_mode = ship_mode or 'normal'
    if ship_mode == 'private':
        label_file = files.get('express_label_image') or files.get(file_key)
        if not label_file:
            return False, f'订单 {order.sn}：请上传顺丰快递单照片（含二维码）'
        tracking_number = (post_data.get('tracking_number') or '').strip()
        if not tracking_number:
            from utils.express_label_scan import scan_express_label_image
            scan = scan_express_label_image(label_file)
            try:
                label_file.seek(0)
            except Exception:
                pass
            if scan.get('ok'):
                tracking_number = scan['tracking_number']
        if not tracking_number:
            return False, f'订单 {order.sn}：请填写顺丰预打印单号，或上传更清晰的面单照片以便自动识别'
        order.is_private_address = True
        order.address_fill_status = 'pending'
        order.tracking_number = tracking_number
        order.tracking_company = post_data.get('tracking_company', '顺丰速运')
        order.delivery_type = 'express'
        order.shipped_at = timezone.now()
        order.express_label_image = label_file
        order.save(update_fields=[
            'is_private_address', 'address_fill_status', 'tracking_number',
            'tracking_company', 'delivery_type', 'shipped_at', 'express_label_image',
        ])
        order.transition_status('shipped', operator=operator, remark='顺丰扫码填地址发货')
        subscribe_order_tracking(order)
        return True, f'订单 {order.sn} 已发货（客户扫码填地址）'

    if ship_mode == 'self':
        order.is_private_address = False
        order.address_fill_status = 'not_required'
        order.delivery_type = 'flash'
        order.tracking_company = ''
        order.tracking_number = ''
        order.shipped_at = timezone.now()
        order.save(update_fields=[
            'is_private_address', 'address_fill_status', 'delivery_type',
            'tracking_company', 'tracking_number', 'shipped_at',
        ])
        photo = files.get(file_key)
        if photo:
            ProductionPhoto.objects.create(
                order=order, photo_type='delivery_photo',
                image=photo, uploaded_by=operator,
            )
        order.transition_status('shipped', operator=operator, remark='自行派送')
        return True, f'订单 {order.sn} 已发货（自行派送）'

    # normal express
    tracking_number = (post_data.get('tracking_number') or '').strip()
    tracking_company = post_data.get('tracking_company', '顺丰速运')
    if not tracking_number:
        return False, f'订单 {order.sn}：请填写快递单号'
    order.is_private_address = False
    order.address_fill_status = 'not_required'
    order.delivery_type = 'express'
    order.tracking_number = tracking_number
    order.tracking_company = tracking_company
    order.shipped_at = timezone.now()
    order.save(update_fields=[
        'is_private_address', 'address_fill_status', 'delivery_type',
        'tracking_number', 'tracking_company', 'shipped_at',
    ])
    photo = files.get(file_key)
    if photo:
        ProductionPhoto.objects.create(
            order=order, photo_type='express_receipt',
            image=photo, uploaded_by=operator,
        )
    order.transition_status('shipped', operator=operator, remark='快递发货')
    subscribe_order_tracking(order)
    return True, f'订单 {order.sn} 已发货（{tracking_company}）'


@login_required
@merchant_required
def recognize_express_label(request):
    """AJAX: scan express label photo and return tracking number."""
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'message': 'method_not_allowed'}, status=405)
    if not staff_has_permission(request.user, 'order_ship'):
        return JsonResponse({'ok': False, 'message': 'permission_denied'}, status=403)
    image = request.FILES.get('image') or request.FILES.get('express_label_image')
    if not image:
        return JsonResponse({'ok': False, 'message': 'no_image'})
    from utils.express_label_scan import scan_express_label_image
    result = scan_express_label_image(image)
    if result.get('ok'):
        result['message'] = 'recognized'
    else:
        result['message'] = 'scan_failed_manual'
    return JsonResponse(result)


@login_required
@merchant_required
@staff_permission('order_production', 'factory_manage')
def factory_production_board(request):
    """旧生产看板入口：重定向到工厂列表（生产工作台）。"""
    return redirect('factory_list')



# ==================== 补版管理 ====================

def _can_initiate_remake(user):
    """判断当前用户是否有权限发起补版（客服/设计/管理员）"""
    if user.user_type == 'merchant_admin':
        return True
    if user.user_type == 'merchant_staff':
        profile = getattr(user, 'staff_profile', None)
        if profile and profile.is_active and profile.role:
            return profile.role.name in ('customer_service', 'designer', 'admin')
    return False


@login_required
@merchant_required
def remake_order_create(request, order_id):
    """发起补版单：复制原订单项，金额设为0，由客服/设计岗操作"""
    merchant = get_merchant(request)
    original_order = get_object_or_404(Order, pk=order_id, merchant=merchant)

    if not _can_initiate_remake(request.user):
        messages.error(request, '仅客服/设计/管理员可发起补版')
        return redirect('merchant_order_detail', order_id=order_id)

    # 补版仅对已完成或已发货的订单开放
    if original_order.status not in ('shipped', 'received', 'in_production'):
        messages.error(request, '当前订单状态不支持补版')
        return redirect('merchant_order_detail', order_id=order_id)

    if request.method == 'POST':
        item_ids = request.POST.getlist('item_ids')
        remake_reason = request.POST.get('remake_reason', '').strip()
        if not item_ids:
            messages.error(request, '请至少选择一项需要补做的产品')
            return redirect('remake_order_create', order_id=order_id)
        if not remake_reason:
            messages.error(request, '请填写补版原因')
            return redirect('remake_order_create', order_id=order_id)

        with transaction.atomic():
            # 创建补版订单
            remake_order = Order.objects.create(
                customer=original_order.customer,
                merchant=merchant,
                order_type='remake',
                original_order=original_order,
                remake_reason=remake_reason,
                remake_initiator=request.user,
                status='pending_confirm',
                is_submitted=True,
                urgent=False,
                delivery_type=original_order.delivery_type,
                delivery_address=original_order.delivery_address,
                total_amount=Decimal('0'),
            )
            # 复制选中的订单明细，金额强制为0
            for item in original_order.items.filter(id__in=item_ids):
                new_item = OrderItem.objects.create(
                    order=remake_order,
                    product_name=item.product_name,
                    material=item.material,
                    thickness=item.thickness,
                    length_mm=item.length_mm,
                    width_mm=item.width_mm,
                    quantity=item.quantity,
                    unit_price=Decimal('0'),
                    area=item.area,  # 面积按原尺寸正常计算
                    subtotal=Decimal('0'),
                    file=item.file,
                    original_file_name=item.original_file_name,
                    file_processed=item.file_processed,
                    file_standard_checked=item.file_standard_checked,
                    is_image_file=item.is_image_file,
                    plate_type=item.plate_type,
                )
            # 记录日志
            OrderStatusLog.objects.create(
                order=remake_order,
                from_status='',
                to_status='pending_confirm',
                operator=request.user,
                remark=f'补版单：关联原订单 {original_order.sn}，原因：{remake_reason}'
            )
            # 同时在原订单也记录
            OrderStatusLog.objects.create(
                order=original_order,
                from_status=original_order.status,
                to_status=original_order.status,
                operator=request.user,
                remark=f'发起补版单 {remake_order.sn}，原因：{remake_reason}'
            )
        messages.success(request, f'补版单 {remake_order.sn} 已创建，金额为0元')
        return redirect('merchant_order_detail', order_id=remake_order.id)

    return render(request, 'merchant/remake_form.html', {
        'original_order': original_order,
        'items': original_order.items.all(),
    })


# ==================== 对账单管理 ====================

@login_required
@merchant_required
@staff_permission('finance_manage')
def statement_list(request):
    """商户：对账单列表"""
    merchant = get_merchant(request)
    status_filter = request.GET.get('status')
    customer_query = request.GET.get('customer')
    statements = merchant.statements.select_related('customer__customer_profile').all()
    if status_filter:
        statements = statements.filter(status=status_filter)
    if customer_query:
        statements = statements.filter(
            models.Q(customer__phone__icontains=customer_query) |
            models.Q(customer__customer_profile__company_name__icontains=customer_query)
        )
    statements = statements.order_by('-created_at')
    return render(request, 'merchant/statement_list.html', {
        'statements': statements,
        'status_choices': Statement.STATUS_CHOICES,
        'status_filter': status_filter,
    })


@login_required
@merchant_required
@staff_permission('finance_manage')
def statement_detail(request, statement_id):
    """商户：对账单详情"""
    merchant = get_merchant(request)
    statement = get_object_or_404(
        Statement.objects.select_related('customer__customer_profile'),
        pk=statement_id, merchant=merchant,
    )
    return render(request, 'merchant/statement_detail.html', {
        'statement': statement,
        'orders': statement.orders.all().order_by('created_at'),
        'customer_profile': safe_get_related(statement.customer, 'customer_profile'),
    })


@login_required
@merchant_required
@staff_permission('finance_manage')
@transaction.atomic
def statement_generate(request):
    """商户：手动生成对账单（汇总客户未结清的已收货订单）"""
    merchant = get_merchant(request)
    if request.method == 'POST':
        order_ids_str = request.POST.get('order_ids', '')
        # 方式1：通过勾选订单批量生成
        if order_ids_str:
            order_ids = [oid.strip() for oid in order_ids_str.split(',') if oid.strip()]
            if not order_ids:
                messages.error(request, '请选择需要对账的订单')
                return redirect('merchant_orders')
            orders = Order.objects.filter(
                id__in=order_ids,
                merchant=merchant,
                status='received',
                is_settled=False,
                statement__isnull=True,
            )
            if not orders.exists():
                messages.warning(request, '选中的订单中没有可对账的订单')
                return redirect('merchant_orders')
            # 检查是否同一客户
            customers = orders.values_list('customer', flat=True).distinct()
            if len(customers) > 1:
                messages.error(request, '请选择同一客户的订单生成对账单')
                return redirect('merchant_orders')
            customer = orders.first().customer
            period_start_dt = orders.aggregate(min_date=models.Min('created_at__date'))['min_date']
            period_end_dt = orders.aggregate(max_date=models.Max('created_at__date'))['max_date']
            statement = Statement.objects.create(
                customer=customer,
                merchant=merchant,
                period_start=period_start_dt,
                period_end=period_end_dt,
            )
            for order in orders:
                order.statement = statement
                order.save(update_fields=['statement'])
            statement.update_total()
            messages.success(request, f'对账单 {statement.sn} 已生成，包含 {orders.count()} 个订单，金额 ¥{statement.total_amount}')
            return redirect('statement_detail', statement_id=statement.id)
        
        # 方式2：通过客户+周期生成
        customer_id = request.POST.get('customer_id')
        period_start = request.POST.get('period_start')
        period_end = request.POST.get('period_end')
        if not all([customer_id, period_start, period_end]):
            messages.error(request, '请填写完整的对账单信息')
            return redirect('statement_list')
        customer = get_object_or_404(User, pk=customer_id)
        from datetime import datetime
        period_start_dt = datetime.strptime(period_start, '%Y-%m-%d').date()
        period_end_dt = datetime.strptime(period_end, '%Y-%m-%d').date()
        # 查找该客户在该周期内已收货且未结清、未关联其他账单的订单
        orders = Order.objects.filter(
            customer=customer,
            merchant=merchant,
            status='received',
            is_settled=False,
            statement__isnull=True,
            created_at__date__gte=period_start_dt,
            created_at__date__lte=period_end_dt,
        )
        if not orders.exists():
            messages.warning(request, '该客户在指定周期内没有可对账的订单')
            return redirect('statement_list')
        statement = Statement.objects.create(
            customer=customer,
            merchant=merchant,
            period_start=period_start_dt,
            period_end=period_end_dt,
        )
        for order in orders:
            order.statement = statement
            order.save(update_fields=['statement'])
        statement.update_total()
        messages.success(request, f'对账单 {statement.sn} 已生成，包含 {orders.count()} 个订单，金额 ¥{statement.total_amount}')
        return redirect('statement_detail', statement_id=statement.id)
    # GET: 显示生成页面
    members = merchant.customers.filter(registration_status='approved')
    from datetime import date, timedelta
    today = date.today()
    # 默认上月周期
    if today.day >= 15:
        default_start = today.replace(day=1).strftime('%Y-%m-%d')
        default_end = today.strftime('%Y-%m-%d')
    else:
        last_month = today.replace(day=1) - timedelta(days=1)
        default_start = last_month.replace(day=1).strftime('%Y-%m-%d')
        default_end = last_month.strftime('%Y-%m-%d')
    return render(request, 'merchant/statement_generate.html', {
        'members': members,
        'default_start': default_start,
        'default_end': default_end,
    })


@login_required
@merchant_required
@staff_permission('finance_manage')
def statement_mark_paid(request, statement_id):
    """商户：标记对账单为已付款（客户确认后，商户核实到账标记）"""
    merchant = get_merchant(request)
    statement = get_object_or_404(Statement, pk=statement_id, merchant=merchant)
    if statement.status != 'confirmed':
        messages.error(request, '该对账单当前状态不支持标记付款')
        return redirect('statement_detail', statement_id=statement.id)
    if request.method == 'POST':
        statement.status = 'paid'
        statement.paid_at = timezone.now()
        statement.remark = request.POST.get('remark', statement.remark)
        statement.save()
        messages.success(request, f'对账单 {statement.sn} 已标记为已付款，可进行结清操作')
    return redirect('statement_detail', statement_id=statement.id)


@login_required
@merchant_required
@staff_permission('finance_manage')
@transaction.atomic
def statement_settle(request, statement_id):
    """商户：确认收款并结清对账单，释放客户额度"""
    merchant = get_merchant(request)
    statement = get_object_or_404(Statement, pk=statement_id, merchant=merchant)
    if statement.status not in ('pending', 'confirmed', 'paid'):
        messages.error(request, '该对账单当前状态不支持结清操作')
        return redirect('statement_detail', statement_id=statement.id)
    if request.method == 'POST':
        statement.status = 'settled'
        statement.settled_at = timezone.now()
        statement.settled_by = request.user
        statement.remark = request.POST.get('remark', statement.remark)
        statement.save()
        # 标记账单下所有订单为已结清
        total_released = Decimal('0')
        for order in statement.orders.all():
            if not order.is_settled:
                order.is_settled = True
                order.save(update_fields=['is_settled'])
                total_released += order.total_amount
        # 释放客户额度（子账号订单归主账号）
        from utils.credit import release_credit, get_billing_profile
        profile = release_credit(statement.customer, total_released)
        billing = profile or get_billing_profile(statement.customer)
        messages.success(
            request,
            f'对账单 {statement.sn} 已结清，释放客户额度 ¥{total_released}，'
            f'客户当前已用额度 ¥{billing.credit_used} / ¥{billing.credit_limit}'
        )
    return redirect('statement_detail', statement_id=statement.id)


# ==================== 对账单导出Excel ====================

def _build_statement_excel(statement):
    """生成对账单Excel工作簿，返回HttpResponse"""
    import openpyxl
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter
    from decimal import Decimal

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '对账单'

    # 样式
    title_font = Font(name='微软雅黑', size=16, bold=True)
    header_font = Font(name='微软雅黑', size=11, bold=True)
    normal_font = Font(name='微软雅黑', size=10)
    small_font = Font(name='微软雅黑', size=9, color='666666')
    border = Border(
        left=Side(style='thin', color='000000'),
        right=Side(style='thin', color='000000'),
        top=Side(style='thin', color='000000'),
        bottom=Side(style='thin', color='000000')
    )
    center_align = Alignment(horizontal='center', vertical='center', wrap_text=True)
    left_align = Alignment(horizontal='left', vertical='center', wrap_text=True)

    # 第1行：商户标题
    ws.merge_cells('A1:L1')
    ws['A1'] = f'{statement.merchant.name} — 对账单'
    ws['A1'].font = title_font
    ws['A1'].alignment = center_align
    ws.row_dimensions[1].height = 30

    # 第2行：空行
    ws.row_dimensions[2].height = 8

    # 第3行：单号
    ws.merge_cells('A3:F3')
    ws['A3'] = f'对账单号：{statement.sn}'
    ws['A3'].font = normal_font
    ws['A3'].alignment = left_align

    ws.merge_cells('G3:L3')
    ws['G3'] = f'账单周期：{statement.period_start.strftime("%Y年%m月%d日")} 至 {statement.period_end.strftime("%Y年%m月%d日")}'
    ws['G3'].font = normal_font
    ws['G3'].alignment = Alignment(horizontal='right', vertical='center')

    # 第4行：客户信息
    ws.merge_cells('A4:F4')
    profile = statement.customer.customer_profile
    ws['A4'] = f'客户名称：{profile.company_name or profile.real_name or statement.customer.phone}'
    ws['A4'].font = normal_font
    ws['A4'].alignment = left_align

    ws.merge_cells('G4:L4')
    ws['G4'] = f'联系方式：{statement.customer.phone}'
    ws['G4'].font = normal_font
    ws['G4'].alignment = Alignment(horizontal='right', vertical='center')

    # 第5行：空行
    ws.row_dimensions[5].height = 8

    # 第6行：表头
    headers = ['序号', '订单号', '产品名称', '材质', '厚度', '长度(mm)', '宽度(mm)', '数量', '单价(元/cm²)', '金额(元)', '文件名称']
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=6, column=col, value=h)
        cell.font = header_font
        cell.alignment = center_align
        cell.border = border
        cell.fill = PatternFill(start_color='E3F2FD', end_color='E3F2FD', fill_type='solid')
    ws.row_dimensions[6].height = 25

    # 数据行：按订单项展开
    row_idx = 7
    seq = 1
    total_amount = Decimal('0')

    for order in statement.orders.all().order_by('created_at'):
        items = order.items.all()
        if not items:
            continue
        for item in items:
            data = [
                seq,
                order.sn,
                item.get_product_name_display(),
                item.get_material_display(),
                item.thickness,
                float(item.length_mm),
                float(item.width_mm),
                item.quantity,
                float(item.unit_price),
                float(item.subtotal),
                item.file.name.split('/')[-1] if item.file else ''
            ]
            for col, val in enumerate(data, 1):
                cell = ws.cell(row=row_idx, column=col, value=val)
                cell.font = normal_font
                cell.border = border
                if col in (1, 2, 4, 5, 8):
                    cell.alignment = center_align
                elif col in (6, 7, 9, 10):
                    cell.alignment = Alignment(horizontal='right', vertical='center')
                else:
                    cell.alignment = left_align
            row_idx += 1
            seq += 1
            total_amount += item.subtotal

    # 如果订单有紧急费，单独列一行
    for order in statement.orders.all().order_by('created_at'):
        if order.urgent:
            urgent_fee = q1(order.total_amount - sum(i.subtotal for i in order.items.all()))
            if urgent_fee > 0:
                data = [
                    seq,
                    order.sn,
                    '加急费',
                    '-',
                    '-',
                    '-',
                    '-',
                    '-',
                    '-',
                    float(urgent_fee),
                    ''
                ]
                for col, val in enumerate(data, 1):
                    cell = ws.cell(row=row_idx, column=col, value=val)
                    cell.font = normal_font
                    cell.border = border
                    if col in (1, 2, 4, 5, 8):
                        cell.alignment = center_align
                    elif col in (6, 7, 9, 10):
                        cell.alignment = Alignment(horizontal='right', vertical='center')
                    else:
                        cell.alignment = left_align
                row_idx += 1
                seq += 1
                total_amount += urgent_fee

    # 合计行
    ws.merge_cells(f'A{row_idx}:I{row_idx}')
    ws.cell(row=row_idx, column=1, value=f'合计金额（大写）：{_num_to_chinese(total_amount)}')
    ws.cell(row=row_idx, column=1).font = Font(name='微软雅黑', size=11, bold=True)
    ws.cell(row=row_idx, column=1).alignment = left_align
    ws.cell(row=row_idx, column=1).border = border
    for c in range(2, 10):
        ws.cell(row=row_idx, column=c).border = border

    ws.cell(row=row_idx, column=10, value=f'¥{total_amount}')
    ws.cell(row=row_idx, column=10).font = Font(name='微软雅黑', size=11, bold=True, color='C00000')
    ws.cell(row=row_idx, column=10).alignment = Alignment(horizontal='right', vertical='center')
    ws.cell(row=row_idx, column=10).border = border
    ws.cell(row=row_idx, column=11).border = border
    ws.row_dimensions[row_idx].height = 28
    row_idx += 1

    # 底部备注
    ws.merge_cells(f'A{row_idx}:L{row_idx}')
    ws.cell(row=row_idx, column=1, value='注：请收货后及时核对产品，若有不符，请于3天内与本公司联系。')
    ws.cell(row=row_idx, column=1).font = small_font
    ws.cell(row=row_idx, column=1).alignment = left_align
    row_idx += 1

    ws.merge_cells(f'A{row_idx}:F{row_idx}')
    ws.cell(row=row_idx, column=1, value='')
    ws.cell(row=row_idx, column=1).font = normal_font
    ws.cell(row=row_idx, column=1).alignment = left_align

    ws.merge_cells(f'G{row_idx}:L{row_idx}')
    ws.cell(row=row_idx, column=7, value='签收人：________________')
    ws.cell(row=row_idx, column=7).font = normal_font
    ws.cell(row=row_idx, column=7).alignment = Alignment(horizontal='right', vertical='center')

    # 列宽
    col_widths = [6, 18, 22, 10, 8, 12, 12, 8, 14, 12, 28]
    for i, w in enumerate(col_widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w

    # 保存到内存
    from io import BytesIO
    output = BytesIO()
    wb.save(output)
    output.seek(0)
    return output


def _num_to_chinese(num):
    """数字金额转中文大写（简化版）"""
    from decimal import Decimal
    num = Decimal(str(num))
    integer_part = int(num)
    decimal_part = (num - integer_part) * 100
    jiao = int(decimal_part // 10)
    fen = int(decimal_part % 10)

    digit_map = ['零', '壹', '贰', '叁', '肆', '伍', '陆', '柒', '捌', '玖']
    unit_map = ['', '拾', '佰', '仟']
    big_unit = ['', '万', '亿']

    def int_to_chinese(n):
        if n == 0:
            return '零'
        s = str(n)
        res = ''
        zero_flag = False
        for i, ch in enumerate(s):
            d = int(ch)
            pos = len(s) - i - 1
            if d == 0:
                if not zero_flag and pos % 4 == 0 and res:
                    pass
                elif not zero_flag:
                    zero_flag = True
            else:
                if zero_flag:
                    res += '零'
                    zero_flag = False
                res += digit_map[d] + unit_map[pos % 4]
            if pos % 4 == 0 and pos > 0 and any(int(c) for c in s[max(0, i-3):i+1]):
                res += big_unit[pos // 4]
        return res

    result = int_to_chinese(integer_part) + '元'
    if jiao == 0 and fen == 0:
        result += '整'
    else:
        if jiao > 0:
            result += digit_map[jiao] + '角'
        if fen > 0:
            result += digit_map[fen] + '分'
    return result


@login_required
@merchant_required
def statement_export(request, statement_id):
    """商户：导出对账单Excel"""
    merchant = get_merchant(request)
    statement = get_object_or_404(Statement, pk=statement_id, merchant=merchant)
    output = _build_statement_excel(statement)
    response = HttpResponse(
        output.read(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    filename = f"对账单_{statement.sn}_{statement.customer.phone}.xlsx"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response



# ==================== 拼版批次管理（跨订单拼版）====================

def _enrich_plate_batch(batch):
    """为拼版批次附加展示用字段。"""
    from apps.orders.models import OrderItem
    from utils.plate_batch import batch_is_manual_layout
    material_map = dict(OrderItem.MATERIAL_CHOICES)
    batch.short_id = batch.id.hex[:8].upper()
    batch.product_label = batch.get_product_name_display()
    batch.material_label = material_map.get(batch.material, batch.material or '')
    batch.spec_summary = f"{batch.product_label} · {batch.material_label} {batch.thickness}mm".strip()
    batch.item_count = batch.items.count()
    customer_ids = set()
    for bi in batch.items.all():
        if bi.order and bi.order.customer_id:
            customer_ids.add(bi.order.customer_id)
    batch.customer_count = len(customer_ids)
    batch.has_production_pdf = bool(batch.production_pdf)
    batch.has_layout_image = bool(batch.layout_image)
    batch.is_manual_layout = batch_is_manual_layout(batch)
    return batch


def _resolve_plate_batch_factory(request, merchant, factory_id):
    if not factory_id:
        return None, '请选择做版工厂（上海 / 南通 / 广州）'
    try:
        factory = Factory.objects.get(pk=factory_id, merchant=merchant, is_active=True)
    except Factory.DoesNotExist:
        return None, '所选工厂无效或已停用'
    if not staff_can_access_factory(request.user, factory, merchant):
        return None, '您没有该工厂的操作权限'
    return factory, None


@login_required
@merchant_required
@staff_permission('design_layout')
def plate_batch_list(request):
    """拼版批次列表页"""
    merchant = get_merchant(request)
    all_batches = PlateBatch.objects.filter(merchant=merchant).prefetch_related(
        'items', 'items__order', 'items__order_item',
    )

    status_filter = request.GET.get('status', '')
    batches = all_batches
    if status_filter:
        batches = batches.filter(status=status_filter)
    batches = batches.order_by('-created_at')

    stats = {
        'total': all_batches.count(),
        'auto_generated': all_batches.filter(status='auto_generated').count(),
        'confirmed': all_batches.filter(status='confirmed').count(),
        'in_production': all_batches.filter(status='in_production').count(),
    }

    batch_list = [_enrich_plate_batch(batch) for batch in batches]

    return render(request, 'merchant/plate_batch_list.html', {
        'batches': batch_list,
        'stats': stats,
        'status_filter': status_filter,
    })


@login_required
@merchant_required
@staff_permission('design_layout')
def plate_batch_generate(request):
    """触发自动跨订单拼版"""
    if request.method != 'POST':
        return redirect('plate_batch_list')

    merchant = get_merchant(request)
    from utils.plate_batch import auto_generate_plate_batches

    try:
        results = auto_generate_plate_batches(merchant, algorithm='auto')
        if results:
            messages.success(request, f'成功生成 {len(results)} 个拼版批次')
        else:
            messages.info(request, '当前没有待拼版的订单')
    except Exception as e:
        messages.error(request, f'拼版生成失败: {str(e)}')

    return redirect('plate_batch_list')


@login_required
@merchant_required
@staff_permission('design_layout')
def plate_batch_detail(request, batch_id):
    """拼版批次详情/工作台（支持拖拽微调）"""
    merchant = get_merchant(request)
    batch = get_object_or_404(PlateBatch, pk=batch_id, merchant=merchant)

    # 算法选择
    ALGORITHMS = [
        ('maxrects', 'MaxRects（推荐·利用率最高）'),
        ('guillotine', 'Guillotine（平衡型）'),
        ('skyline', 'Skyline（快速型）'),
    ]
    algorithm = request.GET.get('algorithm', 'maxrects')
    if algorithm not in [a[0] for a in ALGORITHMS]:
        algorithm = 'maxrects'

    # 重新生成建议（如果点击了重新计算）
    suggestion = None
    if request.GET.get('recalculate') == '1' and batch.status == 'auto_generated':
        from utils.plate_type_rules import get_spacing_mm
        from utils.plate_batch import build_rects_from_items, pack_rects_into_plates
        batch_items = [bi.order_item for bi in batch.items.all()]
        if batch_items:
            spacing = get_spacing_mm(batch.thickness, batch.thickness, batch.material, batch.material)
            rects = build_rects_from_items(batch_items, spacing_mm=spacing)
            plates = pack_rects_into_plates(rects, algorithm=algorithm)
            if plates:
                suggestion = plates[0]

    # 解析已保存的布局数据
    layout_data_parsed = {}
    if batch.layout_data:
        try:
            layout_data_parsed = json.loads(batch.layout_data)
        except Exception:
            pass

    # 画布缩放（增大画布让预览图更清晰）
    CANVAS_WIDTH = 1400
    CANVAS_HEIGHT = 1200
    scaled_rectangles = []
    scaled_plate_width = 0
    scaled_plate_height = 0
    scale = 1.0

    # 预加载文件信息用于生成预览图（优先使用制版文件）
    batch_items_qs = batch.items.select_related('order_item').all()
    item_file_map = {}
    for bi in batch_items_qs:
        if bi.order_item_id:
            oi = bi.order_item
            # 优先使用 plate_file，其次使用客户源文件 file
            path = None
            if hasattr(oi, 'plate_file') and oi.plate_file:
                path = oi.plate_file.name
            elif oi.file:
                path = oi.file.name
            if path:
                key = str(bi.order_item_id)
                item_file_map[key] = path
                item_file_map[key.lower()] = path

    from utils.plate_batch import batch_is_manual_layout
    is_manual_batch = batch_is_manual_layout(batch)

    display_data = layout_data_parsed or suggestion
    if display_data and not is_manual_batch:
        pw = float(display_data.get('plate_width', batch.plate_width) or 0)
        ph = float(display_data.get('plate_height', batch.plate_height) or 0)
        if pw > 0 and ph > 0:
            scale_w = CANVAS_WIDTH / pw
            scale_h = CANVAS_HEIGHT / ph
            scale = min(scale_w, scale_h)
            scaled_plate_width = round(pw * scale, 1)
            scaled_plate_height = round(ph * scale, 1)

            order_hues = {}
            hue_idx = 0
            from utils.plate_batch import parse_layout_rect_id
            for rect in display_data.get('rectangles', []):
                order_sn = rect.get('order_sn', '')
                if order_sn not in order_hues:
                    order_hues[order_sn] = (hue_idx * 47) % 360
                    hue_idx += 1
                rotation = int(rect.get('rotation', 0)) % 360
                rw = round(float(rect.get('width', 0)) * scale, 1)
                rh = round(float(rect.get('height', 0)) * scale, 1)
                # 若旋转90/270度，画布上交换宽高显示
                if rotation in (90, 270):
                    rw, rh = rh, rw

                # 生成带版类视觉效果的预览图
                preview_url = None
                rid = rect.get('id', '')
                order_item_id, _box_index, _copy_index = parse_layout_rect_id(rid)
                file_name = item_file_map.get(order_item_id) or item_file_map.get(order_item_id.lower())
                if file_name:
                    preview_rel = f"plate_previews/{batch.id.hex}/{order_item_id}.png"
                    preview_path = os.path.join(settings.MEDIA_ROOT, preview_rel)
                    need_generate = not os.path.exists(preview_path)
                    if need_generate:
                        try:
                            from django.core.files.storage import default_storage
                            need_generate = not default_storage.exists(preview_rel)
                        except Exception:
                            pass
                    if need_generate:
                        order_item = None
                        for bi in batch_items_qs:
                            if str(bi.order_item_id) == order_item_id:
                                order_item = bi.order_item
                                break
                        try:
                            if order_item:
                                from utils.plate_preview_effects import generate_effect_preview
                                generate_effect_preview(
                                    file_name, preview_rel,
                                    product_name=order_item.product_name,
                                    plate_type_key=getattr(order_item, 'plate_type', None),
                                    dpi=150,
                                )
                            else:
                                from utils.pdf_processor import generate_pdf_preview
                                generate_pdf_preview(file_name, preview_rel, dpi=150)
                        except Exception:
                            logger.exception(
                                '拼版详情预览图生成失败 batch=%s item=%s',
                                batch.id.hex[:8], order_item_id,
                            )
                    try:
                        from django.core.files.storage import default_storage
                        if default_storage.exists(preview_rel):
                            preview_url = default_storage.url(preview_rel)
                        elif os.path.exists(preview_path):
                            preview_url = settings.MEDIA_URL + preview_rel
                    except Exception:
                        if os.path.exists(preview_path):
                            preview_url = settings.MEDIA_URL + preview_rel

                scaled_rectangles.append({
                    'id': rid,
                    'x': round(float(rect.get('x', 0)) * scale, 1),
                    'y': round(float(rect.get('y', 0)) * scale, 1),
                    'width': rw,
                    'height': rh,
                    'mm_width': float(rect.get('width', 0)),
                    'mm_height': float(rect.get('height', 0)),
                    'label': rect.get('label', ''),
                    'order_sn': order_sn,
                    'customer_phone': rect.get('customer_phone', ''),
                    'color_hue': order_hues[order_sn],
                    'rotation': rotation,
                    'preview_url': preview_url,
                })

    if request.method == 'POST':
        action = request.POST.get('action', 'save')

        if action == 'save':
            data = json.loads(request.POST.get('layout_data', '{}'))
            note = request.POST.get('designer_note', '')
            batch.layout_data = json.dumps(data, ensure_ascii=False)
            batch.designer_note = note
            batch.designer = request.user
            batch.save()
            messages.success(request, '拼版布局已保存')
            return redirect('plate_batch_detail', batch_id=batch.id)

        elif action == 'confirm':
            data = json.loads(request.POST.get('layout_data', '{}'))
            note = request.POST.get('designer_note', '')
            factory, factory_err = _resolve_plate_batch_factory(
                request, merchant, request.POST.get('factory_id'),
            )
            if factory_err:
                messages.error(request, factory_err)
                return redirect('plate_batch_detail', batch_id=batch.id)
            production_cycle = request.POST.get('production_cycle', 24)

            batch.layout_data = json.dumps(data, ensure_ascii=False)
            batch.designer_note = note
            batch.designer = request.user
            batch.status = 'confirmed'
            batch.save()

            # === 阶段4：确认时重新生成高清生产PDF和效果图 ===
            try:
                from utils.plate_batch import regenerate_plate_batch_files
                pdf_ok, img_ok = regenerate_plate_batch_files(batch, layout_data=data, use_plate_file=True)
                if not pdf_ok:
                    logger.error('[生产PDF生成失败] batch=%s', batch.id.hex[:8])
                if not img_ok:
                    logger.error('[高清效果图生成失败] batch=%s', batch.id.hex[:8])
            except Exception as e:
                logger.error(
                    '[拼版文件重新生成失败] batch=%s error=%s', batch.id.hex[:8], e, exc_info=True,
                )

            affected_orders = set()
            for bi in batch.items.all():
                bi.order_item.order.plate_status = 'confirmed'
                bi.order_item.order.save(update_fields=['plate_status'])
                affected_orders.add(bi.order_item.order)

            from utils.plate_batch import dispatch_plate_batch_to_factory
            dispatched, skipped = dispatch_plate_batch_to_factory(
                batch, factory, request.user, production_cycle=production_cycle,
            )
            msg = f'拼版已确认并下发至{factory.name}，{len(dispatched)} 个订单已进入工厂工作台'
            if skipped:
                msg += f'（{len(skipped)} 个订单状态不符已跳过）'
            messages.success(request, msg)
            return redirect('plate_batch_list')

        elif action == 'dispatch_factory':
            if batch.status != 'confirmed':
                messages.error(request, '仅「已确认」且未下发的批次可安排工厂')
                return redirect('plate_batch_detail', batch_id=batch.id)
            factory, factory_err = _resolve_plate_batch_factory(
                request, merchant, request.POST.get('factory_id'),
            )
            if factory_err:
                messages.error(request, factory_err)
                return redirect('plate_batch_detail', batch_id=batch.id)
            from utils.plate_batch import dispatch_plate_batch_to_factory
            dispatched, skipped = dispatch_plate_batch_to_factory(
                batch,
                factory,
                request.user,
                production_cycle=request.POST.get('production_cycle', 24),
            )
            if not dispatched:
                messages.warning(request, '没有可下发的订单，请检查订单状态')
            else:
                messages.success(
                    request,
                    f'已下发至{factory.name}，{len(dispatched)} 个订单已进入工厂工作台',
                )
            return redirect('factory_list')

        elif action == 'regenerate_files':
            try:
                from utils.plate_batch import regenerate_plate_batch_files
                layout = json.loads(batch.layout_data) if batch.layout_data else {}
                pdf_ok, img_ok = regenerate_plate_batch_files(batch, layout_data=layout, use_plate_file=True)
                if pdf_ok or img_ok:
                    parts = []
                    if pdf_ok:
                        parts.append('生产PDF')
                    if img_ok:
                        parts.append('效果图')
                    messages.success(request, f'已重新生成：{"、".join(parts)}')
                else:
                    messages.error(request, '重新生成失败，请检查订单文件是否存在于 OSS')
            except Exception as e:
                import logging
                logging.getLogger(__name__).error(
                    '[拼版文件重新生成失败] batch=%s error=%s', batch.id.hex[:8], e, exc_info=True,
                )
                messages.error(request, f'重新生成失败：{e}')
            return redirect('plate_batch_detail', batch_id=batch.id)

        elif action == 'repack':
            """按当前批次订单项重新运行二维拼版算法并刷新预览/生产PDF。"""
            if batch.status != 'auto_generated':
                messages.error(request, '仅「待确认」批次可重新拼版')
                return redirect('plate_batch_detail', batch_id=batch.id)
            try:
                from utils.plate_type_rules import get_spacing_mm
                from utils.plate_batch import (
                    build_rects_from_items, pack_rects_into_plates,
                    _layout_rectangles_from_placed, regenerate_plate_batch_files,
                    select_best_plate_layout,
                )
                algorithm = request.POST.get('algorithm', 'auto')
                batch_items = [bi.order_item for bi in batch.items.select_related('order_item').all()]
                if not batch_items:
                    messages.error(request, '批次内无订单项')
                    return redirect('plate_batch_detail', batch_id=batch.id)
                spacing = get_spacing_mm(batch.thickness, batch.thickness, batch.material, batch.material)
                rects = build_rects_from_items(batch_items, spacing_mm=spacing)
                if algorithm in ('auto', 'best', ''):
                    plates, selected_algorithm = select_best_plate_layout(rects)
                else:
                    plates = pack_rects_into_plates(rects, algorithm=algorithm)
                    selected_algorithm = algorithm
                if not plates or not plates[0].get('placed'):
                    messages.error(request, '重新拼版失败，矩形无法放入板材')
                    return redirect('plate_batch_detail', batch_id=batch.id)
                plate = plates[0]
                spec = plate['spec']
                layout_data = {
                    'plate_width': spec['width'],
                    'plate_height': spec['height'],
                    'plate_spec_name': spec['name'],
                    'placed_count': len(plate['placed']),
                    'usage_rate': plate.get('usage_rate', 0),
                    'algorithm': selected_algorithm,
                    'rectangles': _layout_rectangles_from_placed(plate['placed']),
                }
                batch.plate_spec_name = spec['name']
                batch.plate_width = spec['width']
                batch.plate_height = spec['height']
                batch.usage_rate = plate.get('usage_rate', 0)
                batch.layout_data = json.dumps(layout_data, ensure_ascii=False)
                batch.save()

                batch.items.all().delete()
                affected_orders = set()
                for r in plate['placed']:
                    item = r['original_item']
                    PlateBatchItem.objects.create(
                        plate_batch=batch,
                        order=item.order,
                        order_item=item,
                        x=r['x'],
                        y=r['y'],
                        width=r['orig_width'],
                        height=r['orig_height'],
                        rotation=r.get('rotation', 0),
                    )
                    item.plate_batch = batch
                    item.save(update_fields=['plate_batch'])
                    affected_orders.add(item.order)

                pdf_ok, img_ok = regenerate_plate_batch_files(batch, layout_data=layout_data, use_plate_file=True)
                msg = f'重新拼版完成，利用率 {batch.usage_rate:.1f}%'
                if pdf_ok and img_ok:
                    msg += '，已更新预览图与生产 PDF'
                messages.success(request, msg)
            except Exception as e:
                logger.exception('重新拼版失败 batch=%s', batch.id.hex[:8])
                messages.error(request, f'重新拼版失败：{e}')
            return redirect('plate_batch_detail', batch_id=batch.id)

        elif action == 'reject':
            reason = request.POST.get('reject_reason', '')
            batch.status = 'rejected'
            batch.save(update_fields=['status'])

            affected_orders = set()
            for bi in batch.items.all():
                bi.order_item.order.plate_status = 'rejected'
                bi.order_item.order.save(update_fields=['plate_status'])
                affected_orders.add(bi.order_item.order)

            for order in affected_orders:
                OrderStatusLog.objects.create(
                    order=order, from_status=order.status, to_status=order.status,
                    operator=request.user, remark=f'拼版批次被驳回: {reason}'
                )

            messages.warning(request, f'拼版批次已驳回，原因：{reason}')
            return redirect('plate_batch_list')

        elif action == 'upload_manual':
            if batch.status not in ('auto_generated', 'confirmed'):
                messages.error(request, '当前批次状态不支持上传拼版文件')
                return redirect('plate_batch_detail', batch_id=batch_id)

            uploaded_file = request.FILES.get('manual_plate_file')
            if not uploaded_file:
                messages.error(request, '请选择要上传的文件')
                return redirect('plate_batch_detail', batch_id=batch_id)

            try:
                from utils.plate_batch import save_manual_production_pdf, dispatch_plate_batch_to_factory
                confirm = batch.status == 'auto_generated'
                affected_orders = save_manual_production_pdf(
                    batch,
                    uploaded_file,
                    user=request.user,
                    note=request.POST.get('manual_note', ''),
                    confirm_batch=confirm,
                )
                for order in affected_orders:
                    order.transition_status(
                        order.status,
                        operator=request.user,
                        remark=f'拼版批次 {batch.id.hex[:8]} 已手动上传确认，待安排生产工厂',
                    )

                factory_id = request.POST.get('factory_id')
                if factory_id and (confirm or batch.status == 'confirmed'):
                    factory, factory_err = _resolve_plate_batch_factory(request, merchant, factory_id)
                    if factory_err:
                        messages.warning(request, f'PDF 已保存，但下发工厂失败：{factory_err}')
                        return redirect('plate_batch_detail', batch_id=batch.id)
                    dispatched, skipped = dispatch_plate_batch_to_factory(
                        batch,
                        factory,
                        request.user,
                        production_cycle=request.POST.get('production_cycle', 24),
                    )
                    if dispatched:
                        messages.success(
                            request,
                            f'拼版 PDF 已上传并下发至{factory.name}，{len(dispatched)} 个订单已进入工厂工作台',
                        )
                        return redirect('factory_list')

                if affected_orders:
                    messages.success(
                        request,
                        f'拼版 PDF 已上传并确认，共 {len(affected_orders)} 个订单；请选择工厂下发',
                    )
                else:
                    messages.success(request, '拼版 PDF 已更新')
                return redirect('plate_batch_detail', batch_id=batch.id)
            except ValueError as exc:
                messages.error(request, str(exc))
                return redirect('plate_batch_detail', batch_id=batch_id)
            except Exception:
                logger.exception('手动上传拼版 PDF 失败 batch=%s', batch.id.hex[:8])
                messages.error(request, '上传失败，请稍后重试')
                return redirect('plate_batch_detail', batch_id=batch_id)

    # 为侧边栏订单列表生成颜色 + 计算客户数
    sidebar_items = []
    sidebar_hue_idx = 0
    seen_orders = set()
    customer_ids = set()
    for bi in batch.items.select_related('order', 'order_item').all():
        # 智能拼版本地上传的件可能没有关联订单，用来源文件名做侧栏标签
        key = bi.order_id or ('file:' + (bi.source_filename or ''))
        if key not in seen_orders:
            seen_orders.add(key)
            sidebar_items.append({
                'order_sn': bi.order.sn if bi.order_id else (bi.source_filename or '未关联'),
                'length_mm': bi.order_item.length_mm if bi.order_item else bi.height,
                'width_mm': bi.order_item.width_mm if bi.order_item else bi.width,
                'color_hue': (sidebar_hue_idx * 47) % 360,
            })
            sidebar_hue_idx += 1
        if bi.order and bi.order.customer_id:
            customer_ids.add(bi.order.customer_id)
    batch.customer_count = len(customer_ids)

    _enrich_plate_batch(batch)
    factories = get_staff_accessible_factories(request.user, merchant)

    return render(request, 'merchant/plate_batch_detail.html', {
        'batch': batch,
        'factories': factories,
        'suggestion': suggestion,
        'layout_data_parsed': layout_data_parsed,
        'scaled_rectangles': scaled_rectangles,
        'scaled_plate_width': scaled_plate_width,
        'scaled_plate_height': scaled_plate_height,
        'algorithm': algorithm,
        'algorithms': ALGORITHMS,
        'scale': scale,
        'sidebar_items': sidebar_items,
    })


@login_required
@merchant_required
@staff_permission('design_layout')
def plate_batch_confirm(request, batch_id):
    """确认拼版批次（快捷操作，仅 action=confirm 时生效）"""
    if request.method != 'POST':
        return redirect('plate_batch_detail', batch_id=batch_id)

    action = request.POST.get('action', 'confirm')
    if action == 'regenerate_files':
        merchant = get_merchant(request)
        batch = get_object_or_404(PlateBatch, pk=batch_id, merchant=merchant)
        try:
            from utils.plate_batch import regenerate_plate_batch_files
            layout = json.loads(batch.layout_data) if batch.layout_data else {}
            pdf_ok, img_ok = regenerate_plate_batch_files(batch, layout_data=layout, use_plate_file=True)
            if pdf_ok or img_ok:
                messages.success(request, '已重新生成拼版文件')
            else:
                messages.error(request, '重新生成失败，请检查制版文件')
        except Exception as exc:
            logger.exception('[plate_batch_confirm] 重新生成失败: %s', exc)
            messages.error(request, f'重新生成失败: {exc}')
        return redirect('plate_batch_detail', batch_id=batch.id)

    if action != 'confirm':
        messages.error(request, '无效的操作')
        return redirect('plate_batch_detail', batch_id=batch_id)

    merchant = get_merchant(request)
    batch = get_object_or_404(PlateBatch, pk=batch_id, merchant=merchant)

    if batch.status != 'auto_generated':
        messages.warning(request, '该拼版批次状态不允许确认')
        return redirect('plate_batch_list')

    factory, factory_err = _resolve_plate_batch_factory(
        request, merchant, request.POST.get('factory_id'),
    )
    if factory_err:
        messages.error(request, factory_err)
        return redirect('plate_batch_detail', batch_id=batch.id)

    try:
        from utils.plate_batch import regenerate_plate_batch_files, dispatch_plate_batch_to_factory
        layout = json.loads(batch.layout_data) if batch.layout_data else {}
        regenerate_plate_batch_files(batch, layout_data=layout, use_plate_file=True)
    except Exception:
        logger.exception('[plate_batch_confirm] 生产文件生成失败 batch=%s', batch.id.hex[:8])

    batch.status = 'confirmed'
    batch.designer = request.user
    batch.save()

    for bi in batch.items.all():
        order = bi.order_item.order
        order.plate_status = 'confirmed'
        order.save(update_fields=['plate_status'])

    dispatched, skipped = dispatch_plate_batch_to_factory(
        batch,
        factory,
        request.user,
        production_cycle=request.POST.get('production_cycle', 24),
    )
    msg = f'拼版批次已确认并下发至{factory.name}，{len(dispatched)} 个订单已进入工厂工作台'
    if skipped:
        msg += f'（{len(skipped)} 个订单已跳过）'
    messages.success(request, msg)
    return redirect('plate_batch_list')


@login_required
@merchant_required
@staff_permission('design_layout')
def plate_batch_reject(request, batch_id):
    """驳回拼版批次"""
    if request.method != 'POST':
        return redirect('plate_batch_detail', batch_id=batch_id)

    merchant = get_merchant(request)
    batch = get_object_or_404(PlateBatch, pk=batch_id, merchant=merchant)
    reason = request.POST.get('reject_reason', '')

    batch.status = 'rejected'
    batch.save(update_fields=['status'])

    affected_orders = set()
    for bi in batch.items.all():
        order = bi.order_item.order
        order.plate_status = 'rejected'
        order.save(update_fields=['plate_status'])
        affected_orders.add(order)

    for order in affected_orders:
        OrderStatusLog.objects.create(
            order=order, from_status=order.status, to_status=order.status,
            operator=request.user, remark=f'拼版批次被驳回: {reason}'
        )

    messages.warning(request, f'拼版批次已驳回')
    return redirect('plate_batch_list')


@login_required
@merchant_required
@staff_permission('design_layout')
def plate_batch_update_layout(request, batch_id):
    """AJAX：更新拼版布局坐标（拖拽微调后保存）"""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': '仅支持POST'})

    merchant = get_merchant(request)
    batch = get_object_or_404(PlateBatch, pk=batch_id, merchant=merchant)

    try:
        data = json.loads(request.body)
        rectangles = data.get('rectangles', [])

        # 更新 layout_data 中的坐标
        layout_data = {}
        if batch.layout_data:
            try:
                layout_data = json.loads(batch.layout_data)
            except Exception:
                pass

        existing_rects = {r['id']: r for r in layout_data.get('rectangles', [])}
        for rect in rectangles:
            rid = rect.get('id')
            if rid in existing_rects:
                existing_rects[rid]['x'] = rect.get('x', existing_rects[rid]['x'])
                existing_rects[rid]['y'] = rect.get('y', existing_rects[rid]['y'])
                if 'width' in rect:
                    existing_rects[rid]['width'] = rect['width']
                if 'height' in rect:
                    existing_rects[rid]['height'] = rect['height']
                if 'rotation' in rect:
                    existing_rects[rid]['rotation'] = rect['rotation']

        layout_data['rectangles'] = list(existing_rects.values())
        batch.layout_data = json.dumps(layout_data, ensure_ascii=False)
        batch.designer = request.user
        batch.save()

        return JsonResponse({'success': True})
    except Exception:
        logger.exception('拼版布局保存失败')
        return JsonResponse({'success': False, 'error': '保存失败，请稍后重试'})


@login_required
@merchant_required
@staff_permission('order_view', 'order_edit', 'order_production', 'design_layout')
def batch_download_order_files(request):
    """跨订单批量下载客户源文件为一个 zip，并写入合并下载记录。"""
    if request.method != 'POST':
        messages.error(request, '请使用批量下载按钮提交')
        return redirect('merchant_orders')

    merchant = get_merchant(request)
    if not merchant:
        messages.error(request, '无权访问')
        return redirect('merchant_dashboard')

    raw_ids = (request.POST.get('order_ids') or '').strip()
    if not raw_ids:
        messages.error(request, '请先勾选要下载的订单')
        return redirect('merchant_orders')

    from utils.factory_access import staff_can_access_factory

    id_list = [x.strip() for x in raw_ids.replace(';', ',').split(',') if x.strip()]
    orders = list(
        Order.objects.filter(id__in=id_list, merchant=merchant, is_submitted=True)
        .select_related('factory')
        .prefetch_related('items')
    )
    order_map = {str(o.id): o for o in orders}
    ordered = [order_map[i] for i in id_list if i in order_map]

    allowed = []
    denied_sns = []
    for order in ordered:
        if order.factory_id and not staff_can_access_factory(request.user, order.factory, merchant):
            denied_sns.append(order.sn or str(order.id))
            continue
        allowed.append(order)

    if denied_sns:
        messages.warning(request, f'以下订单无工厂权限已跳过：{", ".join(denied_sns[:8])}')

    if not allowed:
        messages.error(request, '没有可下载的订单')
        return redirect('merchant_orders')

    stamp = timezone.now().strftime('%Y%m%d_%H%M%S')
    zip_name = f'batch_source_{stamp}.zip'
    try:
        response = _build_orders_source_zip_response(
            allowed, zip_name, request_user=request.user, merchant=merchant, create_record=True,
        )
    except Exception as e:
        logger.error(f'跨订单批量下载失败: {e}', exc_info=True)
        messages.error(request, '文件打包失败，请稍后重试')
        return redirect('merchant_orders')

    if response is None:
        messages.error(request, '所选订单没有可下载的源文件')
        return redirect('merchant_orders')
    return response


@login_required
@merchant_required
@staff_permission('order_view', 'order_edit', 'order_production', 'design_layout')
def batch_download_order_files_again(request, record_id):
    """按合并下载记录再次打包下载源文件。"""
    merchant = get_merchant(request)
    if not merchant:
        messages.error(request, '无权访问')
        return redirect('merchant_dashboard')

    record = get_object_or_404(OrderSourceBatchDownload, id=record_id, merchant=merchant)
    id_list = [str(x) for x in (record.order_ids or [])]
    orders = list(
        Order.objects.filter(id__in=id_list, merchant=merchant)
        .select_related('factory')
        .prefetch_related('items')
    )
    order_map = {str(o.id): o for o in orders}
    ordered = [order_map[i] for i in id_list if i in order_map]

    from utils.factory_access import staff_can_access_factory
    allowed = []
    for order in ordered:
        if order.factory_id and not staff_can_access_factory(request.user, order.factory, merchant):
            continue
        allowed.append(order)

    if not allowed:
        messages.error(request, '该合并包内订单已不可下载或无权访问')
        return redirect('pending_plate_orders')

    stamp = timezone.now().strftime('%Y%m%d_%H%M%S')
    zip_name = f'batch_source_{stamp}.zip'
    try:
        response = _build_orders_source_zip_response(
            allowed, zip_name, request_user=request.user, merchant=merchant, create_record=False,
        )
    except Exception as e:
        logger.error(f'再次下载合并包失败: {e}', exc_info=True)
        messages.error(request, '文件打包失败，请稍后重试')
        return redirect('pending_plate_orders')

    if response is None:
        messages.error(request, '该合并包内已无源文件')
        return redirect('pending_plate_orders')
    return response


@login_required
@merchant_required
@staff_permission('order_view', 'order_edit', 'order_production', 'design_layout')
def download_order_files(request, order_id):
    """
    批量下载订单全部客户源文件。
    单文件订单保持原文件下载；多文件订单打包 zip，避免只下载第一份导致漏做板。
    """
    merchant = get_merchant(request)
    if not merchant:
        messages.error(request, '无权访问')
        return redirect('merchant_dashboard')

    order = get_object_or_404(Order, id=order_id, merchant=merchant)
    denied = deny_unless_order_factory_access(request, order, merchant)
    if denied:
        return denied

    items = _order_items_with_source_files(order)
    if not items:
        messages.error(request, '该订单没有可下载的源文件')
        return redirect('merchant_order_detail', order_id=order.id)
    if len(items) == 1:
        return redirect('download_order_file', order_id=order.id, item_id=items[0].id)

    if order.status == 'in_production' and order.factory_notified_at and not order.factory_downloaded_at:
        order.factory_downloaded_at = timezone.now()
        order.save(update_fields=['factory_downloaded_at'])
    mark_customer_service_processed_by_download(order)

    tmp = tempfile.TemporaryFile()
    try:
        with zipfile.ZipFile(tmp, mode='w', compression=zipfile.ZIP_DEFLATED) as zf:
            _write_order_source_files_to_zip(zf, order, items, folder_prefix=None)
        tmp.seek(0)
        zip_name = f'{order.sn or order.id}_source_files.zip'
        return FileResponse(tmp, as_attachment=True, filename=zip_name, content_type='application/zip')
    except Exception as e:
        tmp.close()
        logger.error(f"批量下载源文件失败: {e}", exc_info=True)
        messages.error(request, '文件打包失败，请逐个下载或稍后重试')
        return redirect('merchant_order_detail', order_id=order.id)


@login_required
@merchant_required
@staff_permission('order_view', 'order_edit', 'order_production', 'design_layout')
def download_order_file(request, order_id, item_id):
    """
    安全下载订单文件
    验证当前用户是订单所属商家的员工后才允许下载
    支持 OSS 存储和本地存储两种模式
    """
    merchant = get_merchant(request)
    if not merchant:
        messages.error(request, '无权访问')
        return redirect('merchant_dashboard')

    order = get_object_or_404(Order, id=order_id, merchant=merchant)
    denied = deny_unless_order_factory_access(request, order, merchant)
    if denied:
        return denied
    item = get_object_or_404(OrderItem, id=item_id, order=order)

    if not item.file:
        messages.error(request, '该订单没有上传文件')
        return redirect('merchant_order_detail', order_id=order.id)

    from urllib.parse import quote
    from utils.plate_type_rules import build_order_item_download_basename
    filename = build_order_item_download_basename(order, item)

    # 检测是否使用 OSS 存储
    storage_class_name = item.file.storage.__class__.__name__
    is_oss = 'OSS' in storage_class_name

    # OSS 或本地存储：统一通过服务器读取文件内容返回
    # 避免浏览器直接访问 OSS 内网 URL
    try:
        # 【新增】记录工厂下载时间（如果订单已在生产中）
        from django.utils import timezone
        if order.status == 'in_production' and order.factory_notified_at and not order.factory_downloaded_at:
            order.factory_downloaded_at = timezone.now()
            order.save(update_fields=['factory_downloaded_at'])
        mark_customer_service_processed_by_download(order)
        
        with item.file.open('rb') as f:
            # 根据文件扩展名设置正确的 Content-Type
            ext = os.path.splitext(filename)[1].lower()
            content_type_map = {
                '.pdf': 'application/pdf',
                '.ai': 'application/postscript',
                '.jpg': 'image/jpeg',
                '.jpeg': 'image/jpeg',
                '.png': 'image/png',
                '.gif': 'image/gif',
                '.zip': 'application/zip',
            }
            content_type = content_type_map.get(ext, 'application/octet-stream')
            
            response = HttpResponse(f.read(), content_type=content_type)
            # 使用安全的文件名编码
            safe_filename = quote(filename)
            response['Content-Disposition'] = f"attachment; filename*=UTF-8''{safe_filename}"
            # 添加安全头，避免浏览器拦截
            response['X-Content-Type-Options'] = 'nosniff'
            response['Cache-Control'] = 'private, max-age=0'
            return response
    except Exception as e:
        import logging
        logger = logging.getLogger(__name__)
        logger.error(f"下载文件失败: {e}", exc_info=True)
        messages.error(request, '文件不存在或已被删除')
        return redirect('merchant_order_detail', order_id=order.id)


@login_required
@merchant_required
def serve_red_box_preview(request, item_id, index):
    """
    代理服务红框预览图，避免 OSS 跨域问题
    从 OSS 读取文件内容，通过服务器返回给浏览器
    """
    merchant = get_merchant(request)
    if not merchant:
        return HttpResponse(status=403)

    item = get_object_or_404(OrderItem, id=item_id)
    if item.order.merchant != merchant:
        return HttpResponse(status=403)

    if not item.red_box_previews or index >= len(item.red_box_previews):
        return HttpResponse(status=404)

    preview = item.red_box_previews[index]
    file_path = preview.get('file_path', '')
    
    if not file_path:
        return HttpResponse(status=404)

    from urllib.parse import unquote
    import re
    
    rel_path = file_path
    if 'oss-cn-shanghai.aliyuncs.com' in file_path:
        decoded_path = unquote(file_path)
        match = re.search(r'(previews/red_boxes/[^?]+)', decoded_path)
        if match:
            rel_path = match.group(1)
        else:
            return HttpResponse(status=404)

    try:
        with default_storage.open(rel_path, 'rb') as f:
            content = f.read()
            response = HttpResponse(content, content_type='image/png')
            response['Cache-Control'] = 'public, max-age=86400'
            return response
    except Exception as e:
        logger.error(f"服务红框预览图失败: {e}", exc_info=True)
        return HttpResponse(status=404)


@login_required
@merchant_required
@staff_permission('design_layout', 'order_production')
def download_plate_batch_file(request, batch_id, field_name):
    """
    安全下载拼版批次文件（production_pdf 或 layout_image）
    """
    ALLOWED_FIELDS = {'production_pdf', 'layout_image'}
    if field_name not in ALLOWED_FIELDS:
        messages.error(request, '无效的文件类型')
        return redirect('merchant_dashboard')

    merchant = get_merchant(request)
    if not merchant:
        messages.error(request, '无权访问')
        return redirect('merchant_dashboard')

    batch = get_object_or_404(PlateBatch, id=batch_id, merchant=merchant)
    if batch.factory_id:
        denied = deny_unless_factory_access(request, batch.factory, merchant)
        if denied:
            return denied
    file_field = getattr(batch, field_name, None)
    if not file_field:
        messages.error(request, '文件不存在')
        return redirect('plate_batch_detail', batch_id=batch.id)

    try:
        with file_field.open('rb') as f:
            # 根据文件类型设置content_type
            ext = os.path.splitext(file_field.name)[1].lower()
            content_type = 'application/pdf' if ext == '.pdf' else 'image/png' if ext in ('.png', '.jpg', '.jpeg') else 'application/octet-stream'
            response = HttpResponse(f.read(), content_type=content_type)
            from urllib.parse import quote
            filename = os.path.basename(file_field.name)
            response['Content-Disposition'] = f"inline; filename*=UTF-8''{quote(filename)}"
            return response
    except Exception:
        messages.error(request, '文件不存在或已被删除')
        return redirect('merchant_dashboard')


# ==================== 制版文件上传功能（阶段1）====================

def _order_sn_short_text(sn):
    """与模板过滤器 order_sn_short 同口径。"""
    if not sn:
        return ''
    text = str(sn).strip()
    matched = re.search(r'(\d{8}-\d{3,})$', text)
    if matched:
        return matched.group(1)
    return text


def _basename_only(name):
    if not name:
        return ''
    return os.path.basename(str(name).replace('\\', '/')).strip()


def _stem_lower(name):
    base = _basename_only(name)
    stem, _ext = os.path.splitext(base)
    return stem.lower()


def _collect_pending_plate_items(merchant, status_filter=''):
    """返回 [(order, item), ...]：有源文件且尚无制版文件（供匹配上传）。"""
    return [
        (order, item)
        for order, item in _iter_order_items_with_source(merchant, status_filter, only_without_plate=True)
    ]


def _collect_uploaded_plate_items(merchant):
    """返回已上传制版文件的明细，按上传时间倒序（供列表展示）。"""
    pairs = list(_iter_order_items_with_source(merchant, only_without_plate=False, only_with_plate=True))
    pairs.sort(
        key=lambda pair: pair[1].plate_file_uploaded_at or pair[1].created_at,
        reverse=True,
    )
    return pairs


def _iter_order_items_with_source(merchant, status_filter='', only_without_plate=False, only_with_plate=False):
    """遍历商家已提交订单中有客户源文件的明细（匹配范围含生产中等状态）。"""
    orders = merchant.orders.filter(
        is_submitted=True,
    ).exclude(
        status__in=['draft', 'cancelled'],
    ).select_related(
        'customer__customer_profile', 'original_order', 'factory',
    ).prefetch_related('items').order_by('-created_at')
    if status_filter:
        orders = orders.filter(status=status_filter)
    for order in orders:
        for item in order.items.all():
            if not item.file:
                continue
            if only_without_plate and item.plate_file:
                continue
            if only_with_plate and not item.plate_file:
                continue
            yield order, item


def _plate_preview_relpath(plate_file_name):
    """plate_files/.../uuid.pdf -> plate_previews/.../uuid.png"""
    if not plate_file_name:
        return ''
    name = str(plate_file_name).replace('\\', '/')
    stem, _ext = os.path.splitext(name)
    if stem.startswith('plate_files/'):
        return 'plate_previews/' + stem[len('plate_files/'):] + '.png'
    return stem + '_preview.png'


def _ensure_plate_preview_url(plate_file_name, generate_if_missing=True):
    """返回制版 PDF 预览图 URL；可按需生成。"""
    if not plate_file_name:
        return None
    preview_rel = _plate_preview_relpath(plate_file_name)
    if not preview_rel:
        return None
    try:
        if default_storage.exists(preview_rel):
            return default_storage.url(preview_rel)
        if not generate_if_missing:
            return None
        from utils.pdf_processor import generate_pdf_preview
        return generate_pdf_preview(plate_file_name, preview_rel, dpi=72, black_only=True)
    except Exception:
        logger.exception('制版预览图处理失败 plate=%s', plate_file_name)
        return None


def _save_plate_file_to_item(item, uploaded_file, user):
    """保存制版 PDF 到 OrderItem；成功返回 (True, display_name)，失败返回 (False, error)。"""
    ext = os.path.splitext(uploaded_file.name)[1].lower()
    if ext != '.pdf':
        return False, '仅支持 PDF 格式文件'
    try:
        filename = f"plate_files/{item.order.customer.id}/{uuid.uuid4().hex}{ext}"
        path = default_storage.save(filename, uploaded_file)
        item.plate_file = path
        item.plate_file_uploaded_at = timezone.now()
        item.plate_file_uploaded_by = user
        item.save(update_fields=['plate_file', 'plate_file_uploaded_at', 'plate_file_uploaded_by'])
        # 【2026-08-07 起】分切截图改为商户手动上传，不再从制版 PDF 自动生成
        return True, uploaded_file.name
    except Exception:
        logger.exception('制版文件上传失败 item=%s', item.id)
        return False, '上传失败，请稍后重试'


def _download_name_prefix(order, item):
    """下载命名去掉原文件名后的前缀（订单号_材质_厚度_阴阳片_）。"""
    from utils.plate_type_rules import build_order_item_download_basename
    full = build_order_item_download_basename(order, item)
    raw = _basename_only(item.original_file_name) or 'download'
    full_base = _basename_only(full)
    if full_base.lower().endswith('_' + raw.lower()):
        return full_base[: -(len(raw) + 1)]
    # 兜底：去掉最后一个下划线分段
    if '_' in full_base:
        return full_base.rsplit('_', 1)[0]
    return full_base


def _extract_short_sns_from_filename(name):
    """从文件名中提取所有 YYYYMMDD-序号 片段。"""
    return re.findall(r'\d{8}-\d{3,}', _basename_only(name) or '')


def _match_plate_upload_to_item(upload_name, candidates, used_item_ids):
    """
    按优先级将上传文件名匹配到待上传明细。
    返回 (order, item) 或 (None, reason)。
    """
    from utils.plate_type_rules import build_order_item_download_basename

    upload_base = _basename_only(upload_name)
    upload_stem = _stem_lower(upload_name)
    upload_lower = upload_base.lower()
    if not upload_base:
        return None, '文件名为空'

    available = [(o, it) for o, it in candidates if str(it.id) not in used_item_ids]
    if not available:
        return None, '没有可匹配的待上传明细'

    exact = []
    for order, item in available:
        orig = _basename_only(item.original_file_name)
        if orig and orig.lower() == upload_lower:
            exact.append((order, item))
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        return None, '原文件名匹配到多条明细，无法自动归属'

    prefix_hits = []
    for order, item in available:
        dl_name = build_order_item_download_basename(order, item)
        dl_stem = _stem_lower(dl_name)
        dl_base = _basename_only(dl_name).lower()
        prefix = _download_name_prefix(order, item).lower()
        if (
            upload_stem.startswith(dl_stem)
            or upload_lower.startswith(dl_base)
            or (prefix and upload_lower.startswith(prefix))
            or (prefix and upload_stem.startswith(prefix))
        ):
            prefix_hits.append((order, item))
    if len(prefix_hits) == 1:
        return prefix_hits[0]
    if len(prefix_hits) > 1:
        return None, '下载命名匹配到多条明细，无法自动归属'

    short_orig_hits = []
    for order, item in available:
        short_sn = _order_sn_short_text(order.sn)
        orig_stem = _stem_lower(item.original_file_name)
        if short_sn and short_sn in upload_base and orig_stem and orig_stem in upload_stem:
            short_orig_hits.append((order, item))
    if len(short_orig_hits) == 1:
        return short_orig_hits[0]
    if len(short_orig_hits) > 1:
        return None, '短单号+原名匹配到多条明细，无法自动归属'

    file_sns = set(_extract_short_sns_from_filename(upload_base))
    sn_hits = []
    for order, item in available:
        short_sn = _order_sn_short_text(order.sn)
        full_sn = (order.sn or '').strip()
        if (short_sn and (short_sn in upload_base or short_sn in file_sns)) or (
            full_sn and full_sn in upload_base
        ):
            sn_hits.append((order, item))
    if not sn_hits:
        return None, '未能匹配到订单明细'

    by_order = {}
    for order, item in sn_hits:
        by_order.setdefault(str(order.id), []).append((order, item))
    if len(by_order) != 1:
        return None, '文件名命中多个订单，无法自动归属'
    order_id = next(iter(by_order.values()))[0][0].id
    pending_for_order = [(o, it) for o, it in available if o.id == order_id]
    if len(pending_for_order) == 1:
        return pending_for_order[0]
    return None, '该订单有多条待上传明细，请按原文件名或下载命名上传'


@login_required
@merchant_required
@ensure_csrf_cookie
def pending_plate_orders(request):
    """
    制版文件页：
    - 顶部统计卡片：今日订单数 / 累计完成（传成品照片即完成）/ 累计做版面积（周/月/年/所有可切换）/ 最紧急加急单；
    - 每行支持按明细上传成品照片（最多 MAX_FINISHED_PHOTOS_PER_ITEM 张，服务端压缩）；
    - 加急订单行单号红色高亮。
    【2026-08-07 第二批调整】
    - 列表含"待上传"行（有源文件、未关联制版文件的明细，排在前面），每行手动上传制版文件即关联，
      不再使用顶部批量文件名自动匹配；
    - 分切截图改为每行手动上传（不再从制版 PDF 自动生成）；
    - 新增"生产工厂"列，"客户名"列改为"关联订单号"（完整单号）；
    - 总管理员可解除制版文件关联（需输入完整订单号二次确认）。
    """
    try:
        merchant = request.user.managed_merchant if request.user.user_type == 'merchant_admin' else request.user.staff_profile.merchant
    except AttributeError:
        messages.error(request, '无权访问')
        return redirect('merchant_dashboard')

    # 待上传行在前（需要操作），已上传行在后
    all_pairs = (
        [('pending', o, it) for o, it in _collect_pending_plate_items(merchant)]
        + [('uploaded', o, it) for o, it in _collect_uploaded_plate_items(merchant)]
    )

    # 分页（每页 20 行；待上传行整体排在前面）
    paginator = Paginator(all_pairs, 20)
    page_obj = paginator.get_page(request.GET.get('page'))
    page_pairs = list(page_obj.object_list)

    # 每行的成品照片（按明细分组，一次查询避免 N+1）
    item_ids = [it.id for _s, _o, it in page_pairs]
    photos_by_item = {}
    if item_ids:
        for p in ProductionPhoto.objects.filter(order_item_id__in=item_ids).order_by('uploaded_at'):
            photos_by_item.setdefault(p.order_item_id, []).append(p)

    is_merchant_admin = request.user.user_type == 'merchant_admin'
    order_items_data = []
    for state, o, it in page_pairs:
        # 旧的自动分切预览仅作历史展示（不再新生成）
        preview_url = None
        if it.plate_file:
            preview_url = _ensure_plate_preview_url(it.plate_file.name, generate_if_missing=False)
        cut_screenshot_url = None
        if it.cut_screenshot:
            try:
                cut_screenshot_url = default_storage.url(it.cut_screenshot.name)
            except Exception:
                cut_screenshot_url = None
        photos = []
        if state == 'uploaded':
            for p in photos_by_item.get(it.id, []):
                try:
                    url = default_storage.url(p.image.name)
                except Exception:
                    url = ''
                photos.append({
                    'id': p.id,
                    'url': url,
                    'can_delete': is_merchant_admin or (p.uploaded_by_id == request.user.id),
                })
        order_items_data.append({
            'state': state,
            'order': o,
            'item': it,
            'plate_preview_url': preview_url,
            'cut_screenshot_url': cut_screenshot_url,
            'photos': photos,
            'photo_count': len(photos),
            'max_photos': MAX_FINISHED_PHOTOS_PER_ITEM,
            'completed': state == 'uploaded' and len(photos) > 0,
        })

    stats = _plate_page_stats(merchant, request.GET.get('area_range', 'month'))

    return render(request, 'merchant/pending_plate_orders.html', {
        'order_items_data': order_items_data,
        'page_obj': page_obj,
        'pending_count': sum(1 for s, _o, _it in all_pairs if s == 'pending'),
        'is_merchant_admin': is_merchant_admin,
        **stats,
    })


# 每块版（订单明细）最多上传的成品照片数
MAX_FINISHED_PHOTOS_PER_ITEM = 3


def _plate_page_stats(merchant, area_range='month'):
    """
    制版文件页顶部统计卡片数据：
    - 今日订单数（今天创建，排除草稿/已取消）；
    - 累计完成（有 >=1 张成品照片的版数及其涉及订单数）；
    - 累计做版面积 cm²（按订单创建时间归集，周/月/年/所有）；
    - 最紧急单号（加急 + 有已上传制版但未全部传成品照片 + 下单最早）。
    """
    today = timezone.localdate()
    base_orders = merchant.orders.filter(is_submitted=True).exclude(status__in=['draft', 'cancelled'])

    today_order_count = base_orders.filter(created_at__date=today).count()

    # 累计做版面积
    range_start = None
    if area_range == 'week':
        range_start = today - timedelta(days=today.weekday())
    elif area_range == 'month':
        range_start = today.replace(day=1)
    elif area_range == 'year':
        range_start = today.replace(month=1, day=1)
    else:
        area_range = 'all'
    area_qs = OrderItem.objects.filter(order__in=base_orders)
    if range_start:
        area_qs = area_qs.filter(order__created_at__date__gte=range_start)
    total_area_cm2 = area_qs.aggregate(s=models.Sum('area'))['s'] or Decimal('0')

    # 累计完成
    finished_items = OrderItem.objects.filter(
        order__in=base_orders, finished_photos__isnull=False,
    ).distinct()
    finished_item_count = finished_items.count()
    finished_order_count = finished_items.values('order_id').distinct().count()

    # 最紧急加急单
    most_urgent = None
    most_urgent_waiting = ''
    urgent_open_count = 0
    now = timezone.now()
    urgent_orders = base_orders.filter(urgent=True).prefetch_related(
        'items__finished_photos',
    ).order_by('created_at')
    for o in urgent_orders:
        plate_items = [it for it in o.items.all() if it.plate_file]
        if not plate_items:
            continue  # 未上传制版的单不在本页范围
        if all(it.finished_photos.all() for it in plate_items):
            continue  # 已全部传完成品照片 = 已完成
        urgent_open_count += 1
        if most_urgent is None:
            most_urgent = o
            delta = now - o.created_at
            if delta.days >= 1:
                most_urgent_waiting = f'已等待 {delta.days} 天'
            else:
                most_urgent_waiting = f'已等待 {max(delta.seconds // 3600, 1)} 小时'

    return {
        'today_order_count': today_order_count,
        'finished_item_count': finished_item_count,
        'finished_order_count': finished_order_count,
        'total_area_cm2': total_area_cm2,
        'area_range': area_range,
        'most_urgent_order': most_urgent,
        'most_urgent_waiting': most_urgent_waiting,
        'urgent_open_count': urgent_open_count,
    }


def _compress_finished_photo(uploaded_file, max_side=1600, quality=82):
    """
    服务端压缩成品照片：EXIF 转正 + 最长边限制 + JPEG 重编码。
    无法识别为图片时返回 None。
    """
    import io
    from django.core.files.base import ContentFile
    try:
        from PIL import Image, ImageOps
        img = Image.open(uploaded_file)
        img.load()
        img = ImageOps.exif_transpose(img)
    except Exception:
        return None
    if img.mode != 'RGB':
        img = img.convert('RGB')
    img.thumbnail((max_side, max_side), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format='JPEG', quality=quality, optimize=True)
    return ContentFile(buf.getvalue())


@login_required
@merchant_required
def upload_plate_item_photo(request):
    """
    AJAX接口：按行（订单明细）上传成品照片。
    每块版最多 MAX_FINISHED_PHOTOS_PER_ITEM 张；服务端自动压缩；传照片即视为该版完成。
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': '请使用POST请求'})

    try:
        merchant = request.user.managed_merchant if request.user.user_type == 'merchant_admin' else request.user.staff_profile.merchant
    except AttributeError:
        return JsonResponse({'success': False, 'error': '无权访问'})

    item_id = request.POST.get('item_id')
    if not item_id:
        return JsonResponse({'success': False, 'error': '缺少订单项ID'})
    item = get_object_or_404(OrderItem, id=item_id, order__merchant=merchant)

    current = ProductionPhoto.objects.filter(order_item=item).count()
    if current >= MAX_FINISHED_PHOTOS_PER_ITEM:
        return JsonResponse({
            'success': False,
            'error': f'每块版最多上传 {MAX_FINISHED_PHOTOS_PER_ITEM} 张成品照片，请先删除再上传',
        })

    uploaded_file = request.FILES.get('photo')
    if not uploaded_file:
        return JsonResponse({'success': False, 'error': '请选择要上传的照片'})
    if uploaded_file.size > 20 * 1024 * 1024:
        return JsonResponse({'success': False, 'error': '照片文件不能超过 20MB'})

    compressed = _compress_finished_photo(uploaded_file)
    if compressed is None:
        return JsonResponse({'success': False, 'error': '无法识别该图片，请上传 JPG/PNG 格式的照片'})

    photo = ProductionPhoto(
        order=item.order,
        order_item=item,
        photo_type='finished',
        uploaded_by=request.user,
    )
    photo.image.save(f'{uuid.uuid4().hex}.jpg', compressed, save=False)
    photo.save()

    return JsonResponse({
        'success': True,
        'message': '成品照片已上传',
        'photo': {
            'id': str(photo.id),
            'url': default_storage.url(photo.image.name),
            'can_delete': True,
        },
        'count': current + 1,
        'max_photos': MAX_FINISHED_PHOTOS_PER_ITEM,
        'completed': True,
    })


@login_required
@merchant_required
def delete_plate_item_photo(request, photo_id):
    """
    AJAX接口：删除成品照片（上传者本人或商户管理员），同时清理存储文件。
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': '请使用POST请求'})

    try:
        merchant = request.user.managed_merchant if request.user.user_type == 'merchant_admin' else request.user.staff_profile.merchant
    except AttributeError:
        return JsonResponse({'success': False, 'error': '无权访问'})

    photo = get_object_or_404(
        ProductionPhoto, id=photo_id, order__merchant=merchant, photo_type='finished',
    )
    is_merchant_admin = request.user.user_type == 'merchant_admin'
    if not is_merchant_admin and photo.uploaded_by_id != request.user.id:
        return JsonResponse({'success': False, 'error': '只有上传者本人可以删除该照片'})

    item_id = photo.order_item_id
    try:
        photo.image.delete(save=False)
    except Exception:
        pass
    photo.delete()

    remaining = 0
    if item_id:
        remaining = ProductionPhoto.objects.filter(order_item_id=item_id).count()
    return JsonResponse({'success': True, 'message': '照片已删除', 'count': remaining})


@login_required
@merchant_required
def unlink_plate_file(request, order_id, item_id):
    """
    AJAX接口：解除制版文件关联（仅商户总管理员）。
    需在 POST 中传入 confirm_sn（完整订单号）二次确认，防误操作。
    动作：清空该行制版文件（订单本身保留），行回到"待上传"；
    连带清除该行的成品照片与手动分切截图（关联作废，防脏数据）。
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': '请使用POST请求'})
    if request.user.user_type != 'merchant_admin':
        return JsonResponse({'success': False, 'error': '仅总管理员可执行删除操作'}, status=403)
    try:
        merchant = request.user.managed_merchant
    except AttributeError:
        return JsonResponse({'success': False, 'error': '无权访问'})

    order = get_object_or_404(Order, id=order_id, merchant=merchant)
    item = get_object_or_404(OrderItem, id=item_id, order=order)

    confirm_sn = (request.POST.get('confirm_sn') or '').strip()
    if not confirm_sn or confirm_sn != (order.sn or ''):
        return JsonResponse({'success': False, 'error': '订单号输入不一致，已取消操作'})

    if not item.plate_file:
        return JsonResponse({'success': False, 'error': '该行没有已关联的制版文件'})

    # 1) 清除制版文件（存储文件一并删除）
    try:
        item.plate_file.delete(save=False)
    except Exception:
        pass
    item.plate_file = None
    item.plate_file_uploaded_at = None
    item.plate_file_uploaded_by = None
    item.save(update_fields=['plate_file', 'plate_file_uploaded_at', 'plate_file_uploaded_by'])

    # 2) 连带清除该行成品照片
    for p in ProductionPhoto.objects.filter(order_item=item):
        try:
            p.image.delete(save=False)
        except Exception:
            pass
        p.delete()

    # 3) 连带清除手动分切截图
    if item.cut_screenshot:
        try:
            item.cut_screenshot.delete(save=False)
        except Exception:
            pass
        item.save(update_fields=['cut_screenshot'])

    logger.info(f"[制版文件] {request.user} 解除了 {order.sn} 明细 {item_id} 的制版文件关联")
    return JsonResponse({'success': True, 'message': '已解除制版文件关联，该行回到待上传'})


# 禁止删除的订单状态（已支付及以后的环节，避免财务/生产记录灭失）
ORDER_DELETE_BLOCKED_STATUSES = {'paid', 'in_production', 'shipped', 'received'}


@login_required
@merchant_required
def delete_plate_order(request, order_id):
    """
    AJAX接口：真删除制版文件页中的订单（仅商户总管理员）。
    需在 POST 中传入 confirm_sn（完整订单号）二次确认，防误操作。
    动作：删除整个订单（连带全部明细、上传文件、制版文件、分切截图、成品照片）。
    安全边界：已支付 / 生产中 / 已发货 / 已收货 的订单禁止删除。
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': '请使用POST请求'})
    if request.user.user_type != 'merchant_admin':
        return JsonResponse({'success': False, 'error': '仅总管理员可执行删除操作'}, status=403)
    try:
        merchant = request.user.managed_merchant
    except AttributeError:
        return JsonResponse({'success': False, 'error': '无权访问'})

    order = get_object_or_404(Order, id=order_id, merchant=merchant)

    confirm_sn = (request.POST.get('confirm_sn') or '').strip()
    if not confirm_sn or confirm_sn != (order.sn or ''):
        return JsonResponse({'success': False, 'error': '订单号输入不一致，已取消操作'})

    if order.status in ORDER_DELETE_BLOCKED_STATUSES:
        return JsonResponse({
            'success': False,
            'error': f'订单已支付/已进入生产发货环节（{order.get_status_display()}），不允许删除；如需处理请先退款或联系平台',
        })

    # 先尽力清理存储文件，再删记录（级联删除明细与照片记录）
    for item in order.items.all():
        for field in ('file', 'preview_image', 'plate_file', 'cut_screenshot'):
            f = getattr(item, field, None)
            if f:
                try:
                    f.delete(save=False)
                except Exception:
                    pass
        for p in ProductionPhoto.objects.filter(order_item=item):
            try:
                p.image.delete(save=False)
            except Exception:
                pass
    if order.express_label_image:
        try:
            order.express_label_image.delete(save=False)
        except Exception:
            pass

    sn = order.sn
    order.delete()
    logger.info(f"[制版文件] {request.user} 真删除了订单 {sn}（含全部明细与关联文件）")
    return JsonResponse({'success': True, 'message': f'订单 {sn} 已删除'})


@login_required
@merchant_required
def upload_cut_screenshot(request):
    """
    AJAX接口：手动上传/替换某订单明细的分切截图（服务端压缩，重复上传即替换）。
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': '请使用POST请求'})

    try:
        merchant = request.user.managed_merchant if request.user.user_type == 'merchant_admin' else request.user.staff_profile.merchant
    except AttributeError:
        return JsonResponse({'success': False, 'error': '无权访问'})

    item_id = request.POST.get('item_id')
    if not item_id:
        return JsonResponse({'success': False, 'error': '缺少订单项ID'})
    item = get_object_or_404(OrderItem, id=item_id, order__merchant=merchant)

    uploaded_file = request.FILES.get('photo') or request.FILES.get('image')
    if not uploaded_file:
        return JsonResponse({'success': False, 'error': '请选择要上传的截图'})
    if uploaded_file.size > 20 * 1024 * 1024:
        return JsonResponse({'success': False, 'error': '图片文件不能超过 20MB'})

    compressed = _compress_finished_photo(uploaded_file)
    if compressed is None:
        return JsonResponse({'success': False, 'error': '无法识别该图片，请上传 JPG/PNG 格式的截图'})

    # 替换旧截图文件
    if item.cut_screenshot:
        try:
            item.cut_screenshot.delete(save=False)
        except Exception:
            pass
    item.cut_screenshot.save(f'{uuid.uuid4().hex}.jpg', compressed, save=False)
    item.save(update_fields=['cut_screenshot'])

    return JsonResponse({
        'success': True,
        'message': '分切截图已上传',
        'url': default_storage.url(item.cut_screenshot.name),
    })


@login_required
@merchant_required
def upload_plate_file(request):
    """
    AJAX接口：上传制版文件
    接收 order_item_id + 文件，保存到 OrderItem.plate_file
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': '请使用POST请求'})

    try:
        merchant = request.user.managed_merchant if request.user.user_type == 'merchant_admin' else request.user.staff_profile.merchant
    except AttributeError:
        return JsonResponse({'success': False, 'error': '无权访问'})

    item_id = request.POST.get('item_id')
    if not item_id:
        return JsonResponse({'success': False, 'error': '缺少订单项ID'})

    item = get_object_or_404(OrderItem, id=item_id, order__merchant=merchant)

    if 'plate_file' not in request.FILES:
        return JsonResponse({'success': False, 'error': '请选择要上传的文件'})

    uploaded_file = request.FILES['plate_file']
    ok, result = _save_plate_file_to_item(item, uploaded_file, request.user)
    if not ok:
        return JsonResponse({'success': False, 'error': result})

    return JsonResponse({
        'success': True,
        'message': '制版文件上传成功',
        'file_name': result,
        'file_url': default_storage.url(item.plate_file.name) if hasattr(default_storage, 'url') else str(item.plate_file),
    })


@login_required
@merchant_required
def batch_upload_plate_files(request):
    """批量上传制版 PDF，按规则匹配到待上传明细。"""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': '请使用POST请求'})

    try:
        try:
            merchant = request.user.managed_merchant if request.user.user_type == 'merchant_admin' else request.user.staff_profile.merchant
        except AttributeError:
            return JsonResponse({'success': False, 'error': '无权访问'})

        files = request.FILES.getlist('files') or request.FILES.getlist('files[]')
        if not files:
            return JsonResponse({'success': False, 'error': '请选择至少一个 PDF 文件'})

        candidates = _collect_pending_plate_items(merchant)
        used_item_ids = set()
        matched = []
        failed = []

        for uploaded in files:
            name = uploaded.name or 'unknown.pdf'
            ext = os.path.splitext(name)[1].lower()
            if ext != '.pdf':
                failed.append({'filename': name, 'reason': '仅支持 PDF 格式'})
                continue

            hit = _match_plate_upload_to_item(name, candidates, used_item_ids)
            if not isinstance(hit, tuple) or hit[0] is None:
                failed.append({'filename': name, 'reason': hit[1] if isinstance(hit, tuple) else '匹配失败'})
                continue

            order, item = hit
            ok, result = _save_plate_file_to_item(item, uploaded, request.user)
            if not ok:
                failed.append({'filename': name, 'reason': result})
                continue

            used_item_ids.add(str(item.id))
            matched.append({
                'filename': name,
                'order_sn': order.sn or '',
                'order_sn_short': _order_sn_short_text(order.sn),
                'item_id': str(item.id),
            })

        return JsonResponse({
            'success': True,
            'matched': matched,
            'failed': failed,
            'matched_count': len(matched),
            'failed_count': len(failed),
        })
    except Exception:
        logger.exception('批量上传制版文件失败')
        return JsonResponse({'success': False, 'error': '批量上传失败，请稍后重试'}, status=500)

@login_required
@merchant_required
@staff_permission('design_layout', 'order_production')
def download_plate_file(request, order_id, item_id):
    """
    下载制版文件
    """
    merchant = get_merchant(request)
    if not merchant:
        messages.error(request, '无权访问')
        return redirect('merchant_dashboard')

    order = get_object_or_404(Order, id=order_id, merchant=merchant)
    denied = deny_unless_order_factory_access(request, order, merchant, 'pending_plate_orders')
    if denied:
        return denied
    item = get_object_or_404(OrderItem, id=item_id, order=order)
    
    if not item.plate_file:
        messages.error(request, '该订单项没有上传制版文件')
        return redirect('pending_plate_orders')
    
    try:
        # 记录工厂/员工下载制版文件时间（下载提示用）
        if not order.factory_downloaded_at:
            order.factory_downloaded_at = timezone.now()
            order.save(update_fields=['factory_downloaded_at'])

        from utils.plate_type_rules import build_order_item_download_basename
        from urllib.parse import quote

        display_name = build_order_item_download_basename(order, item)
        if not display_name.lower().endswith('.pdf'):
            display_name = f'{display_name}.pdf'

        with item.plate_file.open('rb') as f:
            response = HttpResponse(f.read(), content_type='application/pdf')
            # ASCII 回退名 + UTF-8 可读名，避免中文文件名在部分浏览器乱码
            ascii_name = 'plate.pdf'
            response['Content-Disposition'] = (
                f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(display_name)}"
            )
            return response
    except Exception:
        messages.error(request, '文件不存在或已被删除')
        return redirect('pending_plate_orders')


# ==================== 阶段2：订单选择拼版 ====================

@login_required
@merchant_required
@staff_permission('design_layout')
def pending_layout_orders(request):
    """站内待拼版已停用：引导至待上传制版，使用站外拼版小工具。"""
    messages.info(
        request,
        '站内「待拼版」已停用。请在订单管理下载源文件（文件名已标注厚度与阴阳片），'
        '用站外拼版小工具按相同备注拼版后，再上传制版并下发工厂工作台。',
    )
    return redirect('pending_plate_orders')


@login_required
@merchant_required
@staff_permission('design_layout')
def create_plate_batch(request):
    """
    从勾选的订单项创建拼版批次
    POST参数：
        - item_ids[]: 勾选的OrderItem ID列表
        - algorithm: 拼版算法（默认maxrects）
    """
    if request.method != 'POST':
        return redirect('pending_layout_orders')

    merchant = get_merchant(request)
    if not merchant:
        messages.error(request, '无权访问')
        return redirect('merchant_dashboard')

    item_ids = request.POST.getlist('item_ids')
    algorithm = request.POST.get('algorithm', 'auto')

    if not item_ids:
        messages.error(request, '请至少选择一个订单项进行拼版')
        return redirect('pending_layout_orders')

    from django.db.models import Q
    from utils.plate_batch import item_has_plate_file

    items = OrderItem.objects.filter(
        id__in=item_ids,
        order__merchant=merchant,
    ).exclude(
        Q(plate_file__isnull=True) | Q(plate_file='')
    ).select_related('order')

    if not items.exists():
        missing = OrderItem.objects.filter(
            id__in=item_ids,
            order__merchant=merchant,
        ).count()
        if missing:
            messages.error(
                request,
                '所选订单尚未上传制版文件，请先到「待上传制版」上传处理后的 PDF，再回来拼版',
            )
        else:
            messages.error(request, '所选订单项无效或没有制版文件')
        return redirect('pending_layout_orders')

    for item in items:
        if not item_has_plate_file(item):
            messages.error(
                request,
                f'订单 {item.order.sn} 尚未上传制版文件，请先到「待上传制版」上传',
            )
            return redirect('pending_layout_orders')

    first_item = items.first()
    product_name = first_item.product_name
    material = first_item.material
    thickness = first_item.thickness

    for item in items:
        if (item.product_name, item.material, item.thickness) != (product_name, material, thickness):
            messages.error(request, '请选择相同产品类型、材质和厚度的订单项进行拼版')
            return redirect('pending_layout_orders')
        if item.plate_batch and item.plate_batch.status == 'confirmed':
            messages.error(request, f'订单 {item.order.sn} 已确认拼版，无法重复拼版')
            return redirect('pending_layout_orders')

    layout_mode = request.POST.get('layout_mode', 'auto')

    if layout_mode == 'manual':
        try:
            from utils.plate_batch import create_manual_plate_batch_shell
            batch = create_manual_plate_batch_shell(
                merchant, list(items), designer=request.user,
            )
            if not batch:
                messages.error(request, '创建手动拼版批次失败')
                return redirect('pending_layout_orders')
            messages.success(
                request,
                f'已创建手动拼版批次（{items.count()} 件），请上传线下拼版完成的 PDF',
            )
            return redirect('plate_batch_detail', batch_id=batch.id)
        except Exception:
            logger.exception('创建手动拼版批次失败')
            messages.error(request, '创建手动拼版批次失败，请稍后重试')
            return redirect('pending_layout_orders')

    try:
        from utils.plate_type_rules import get_spacing_mm
        from utils.plate_batch import (
            build_rects_from_items, pack_rects_into_plates,
            persist_plate_batch, select_best_plate_layout,
        )

        spacing_mm = get_spacing_mm(thickness, thickness, material, material)
        rects = build_rects_from_items(items, spacing_mm=spacing_mm)
        if not rects:
            messages.error(request, '无法构建拼版矩形，请检查订单项尺寸')
            return redirect('pending_layout_orders')

        if algorithm in ('auto', 'best', ''):
            plates, selected_algorithm = select_best_plate_layout(rects)
        else:
            plates = pack_rects_into_plates(rects, algorithm=algorithm)
            selected_algorithm = algorithm
        if not plates:
            messages.error(request, '拼版失败，无法放置所有矩形')
            return redirect('pending_layout_orders')

        created_batches = []
        total_unplaced = 0
        for plate in plates:
            if not plate.get('placed'):
                continue
            total_unplaced += len(plate.get('unplaced', []))
            batch = persist_plate_batch(
                merchant, product_name, material, thickness, plate,
                algorithm=selected_algorithm, use_plate_file=True,
            )
            if batch:
                created_batches.append(batch)

        if not created_batches:
            messages.error(request, '拼版失败，未能生成批次')
            return redirect('pending_layout_orders')

        usage = created_batches[0].usage_rate or 0
        msg = f'拼版成功！共 {len(created_batches)} 张版，首张利用率 {usage:.1f}%'
        if total_unplaced:
            msg += f'（{total_unplaced} 件未能放置，请减少数量或换更大板材）'
        messages.success(request, msg)
        return redirect('plate_batch_detail', batch_id=created_batches[0].id)

    except Exception:
        logger.exception('拼版批次创建失败')
        messages.error(request, '拼版失败，请稍后重试或联系客服')
        return redirect('pending_layout_orders')


@login_required
@merchant_required
def complaint_list(request):
    """
    商户投诉列表
    显示当前商户的所有客户投诉，含分类统计
    """
    try:
        merchant = request.user.managed_merchant if request.user.user_type == 'merchant_admin' else request.user.staff_profile.merchant
    except AttributeError:
        messages.error(request, '无权访问')
        return redirect('merchant_dashboard')

    # 获取该商户的所有订单的投诉
    complaints = OrderComplaint.objects.filter(
        order__merchant=merchant
    ).select_related('order', 'customer').order_by('-created_at')

    # 状态统计
    pending_count = complaints.filter(status='pending').count()
    processing_count = complaints.filter(status='processing').count()
    resolved_count = complaints.filter(status='resolved').count()
    rejected_count = complaints.filter(status='rejected').count()
    total_count = complaints.count()

    # 按投诉类型统计（只统计待处理和处理中的）
    from django.db.models import Count
    active_complaints = complaints.filter(status__in=['pending', 'processing'])
    type_stats = []
    type_counts = active_complaints.values('complaint_type').annotate(
        count=Count('id')
    ).order_by('-count')
    
    # 类型分组统计
    file_count = 0
    prod_count = 0
    shipping_count = 0
    other_count = 0
    
    type_map = dict(OrderComplaint.COMPLAINT_TYPE_CHOICES)
    for tc in type_counts:
        ctype = tc['complaint_type'] or 'other'
        label = type_map.get(ctype, ctype)
        type_stats.append({'label': label, 'count': tc['count'], 'code': ctype})
        if ctype.startswith('file_'):
            file_count += tc['count']
        elif ctype.startswith('prod_'):
            prod_count += tc['count']
        elif ctype.startswith('shipping_'):
            shipping_count += tc['count']
        else:
            other_count += tc['count']

    # 近30天投诉趋势
    from django.utils import timezone
    from datetime import timedelta
    thirty_days_ago = timezone.now() - timedelta(days=30)
    recent_complaints = complaints.filter(created_at__gte=thirty_days_ago)
    recent_count = recent_complaints.count()

    return render(request, 'merchant/complaint_list.html', {
        'complaints': complaints,
        'pending_count': pending_count,
        'processing_count': processing_count,
        'resolved_count': resolved_count,
        'rejected_count': rejected_count,
        'total_count': total_count,
        'recent_count': recent_count,
        'type_stats': type_stats,
        'file_count': file_count,
        'prod_count': prod_count,
        'shipping_count': shipping_count,
        'other_count': other_count,
    })


@login_required
@merchant_required
def complaint_detail(request, complaint_id):
    """
    商户投诉详情
    查看投诉详情并处理
    """
    try:
        merchant = request.user.managed_merchant if request.user.user_type == 'merchant_admin' else request.user.staff_profile.merchant
    except AttributeError:
        messages.error(request, '无权访问')
        return redirect('merchant_dashboard')

    complaint = get_object_or_404(
        OrderComplaint, id=complaint_id, order__merchant=merchant
    )

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'process_complaint':
            status = request.POST.get('status')
            merchant_remark = request.POST.get('merchant_remark', '').strip()

            if not merchant_remark:
                messages.error(request, '请填写处理备注')
                return redirect('merchant_complaint_detail', complaint_id=complaint.id)

            complaint.status = status
            complaint.merchant_remark = merchant_remark
            complaint.resolved_at = timezone.now()
            complaint.resolved_by = request.user
            complaint.save()

            messages.success(request, '投诉处理成功')
            return redirect('merchant_complaint_detail', complaint_id=complaint.id)

    return render(request, 'merchant/complaint_detail.html', {
        'complaint': complaint,
    })
