"""
终端用户平台视图
包含：首页、下单流程（多步骤）、订单管理、支付
"""

import json, uuid, os, fitz, logging
from decimal import Decimal
from functools import wraps
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse
from django.db import transaction, models
from django.views.decorators.http import require_POST
from django.views.decorators.cache import never_cache
from django.db.models import Sum, Count
from django.conf import settings
from django.core.files.storage import default_storage
from django.http import HttpResponse
from django.utils import timezone
from apps.accounts.models import User, CustomerProfile, Address
from apps.orders.models import Order, OrderItem, OrderStatusLog, CommunicationLog, Statement, OrderComplaint, OrderUploadTask
from apps.products.models import ProductSpec
from apps.merchant_platform.models import Factory
from utils.delivery_fee import (
    calculate_delivery_fee,
    estimate_order_delivery_fee,
    resolve_address_province,
)
from utils.customer_defaults import apply_customer_defaults_to_order, get_place_order_default_note
from utils.upload_tasks import (
    process_upload_task as _process_upload_task,
    calculate_pdf_area as _calculate_pdf_area,
    get_pdf_page_dimensions as _get_pdf_page_dimensions,
)
from utils.upload_queue import schedule_upload_tasks

logger = logging.getLogger(__name__)


def _safe_order_quantity(value, default=1):
    """Parse quantity from client payload; avoid ValueError on submit."""
    try:
        qty = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(1, min(qty, 99999))


def _sanitize_order_depth(value):
    """Truncate depth note to OrderItem.depth max_length."""
    text = str(value or '').strip()
    return text[:100] if text else '常规深度'


def _parse_thickness_decimal(thickness):
    """Safe thickness for pricing border logic in OrderItem.save."""
    if thickness is None or thickness == '':
        return Decimal('0')
    try:
        return Decimal(str(thickness))
    except Exception:
        return Decimal('0')


# 子账号功能权限：url_name -> 所需权限码（主账号跳过校验）
CUSTOMER_URL_PERMISSION_MAP = {
    'place_order': 'place_order',
    'quick_order': 'place_order',
    'quick_order_upload': 'place_order',
    'batch_upload_files': 'place_order',
    'api_upload_task_status': 'place_order',
    'api_customer_upload_asset': 'place_order',
    'api_pdf_red_boxes': 'place_order',
    'api_preview_effect': 'place_order',
    'api_preview_3d': 'place_order',
    'api_delivery_fee_estimate': 'place_order',
    'api_place_order_draft': 'place_order',
    'order_step1': 'place_order',
    'order_step2': 'place_order',
    'order_step3': 'place_order',
    'order_step4': 'place_order',
    'order_step5': 'place_order',
    'order_step6': 'place_order',
    'order_step7': 'place_order',
    'remove_draft': 'place_order',
    'submit_orders': 'place_order',
    'my_orders': 'view_orders',
    'order_detail': 'view_orders',
    'add_order_message': 'view_orders',
    'download_customer_file': 'view_orders',
    'download_customer_preview': 'view_orders',
    'cancel_order': 'view_orders',
    'delete_cancelled_order': 'view_orders',
    'confirm_receipt': 'view_orders',
    'complaint_create': 'view_orders',
    'complaint_detail': 'view_orders',
    'api_tracking_query': 'view_orders',
    'scan_fill_address': 'view_orders',
    'confirm_address_filled': 'view_orders',
    'customer_frame_tool': 'frame_tool',
    'customer_statements': 'view_statements',
    'customer_statement_detail': 'view_statements',
    'customer_statement_confirm': 'view_statements',
    'customer_statement_mark_paid': 'view_statements',
    'customer_statement_export': 'view_statements',
}


def customer_required(view_func):
    """装饰器：仅终端用户可访问；子账号按 URL 权限拦截"""
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            messages.error(request, '请先以终端用户身份登录')
            return redirect('login')
        if request.user.user_type != 'customer':
            return render(request, 'common/account_unauthorized.html', {
                'message': '请先以终端用户身份登录',
                'can_logout': True,
            })
        # 账号必须激活且已审核
        if not request.user.is_active or not request.user.is_approved:
            return render(request, 'common/account_unauthorized.html', {
                'message': '账号未启用或未审核通过，请联系商家管理员处理。',
                'can_logout': True,
            })
        profile = getattr(request.user, 'customer_profile', None)
        if not profile or profile.registration_status != 'approved':
            msg = '您的账号尚未通过商家审核，请联系商家管理员处理。'
            if profile and profile.registration_status == 'rejected':
                msg = '您的账号审核未通过，请联系商家管理员了解原因。'
            elif profile and profile.registration_status == 'pending':
                msg = '您的账号正在审核中，请耐心等待商家管理员审核。'
            return render(request, 'common/account_unauthorized.html', {
                'message': msg,
                'can_logout': True,
            })
        url_name = getattr(getattr(request, 'resolver_match', None), 'url_name', None)
        required_perm = CUSTOMER_URL_PERMISSION_MAP.get(url_name)
        if required_perm and not profile.has_sub_permission(required_perm):
            messages.error(request, '无权访问该功能，请联系主账号开通权限')
            return redirect('customer_dashboard')
        return view_func(request, *args, **kwargs)
    return wrapper


@login_required
@customer_required
def customer_dashboard(request):
    """终端用户首页"""
    profile = request.user.get_effective_customer_profile()
    recent_orders = request.user.orders.filter(is_submitted=True).order_by('-created_at')[:5]

    # 每日一句（印刷制版行业）
    import datetime
    quotes = [
        "品质是印刷的生命，细节决定成败。",
        "每一张版都是承诺，每一次印刷都是信任。",
        "好的制版，是成功印刷的第一步。",
        "精准制版，成就完美印刷。",
        "用心做版，以质取胜。",
        "工匠精神，铸就卓越品质。",
        "印刷有价，信誉无价。",
        "版材虽轻，责任千斤。",
        "精益求精，版版出色。",
        "以质量求生存，以信誉求发展。",
        "色差一分，客户伤心；精准一毫，客户放心。",
        "好版出好活，精工出细活。",
        "客户的要求是标准，自己的要求是品质。",
        "今天的高品质，是明天的好口碑。",
        "做版如做人，认真是根本。",
    ]
    day_index = datetime.date.today().toordinal() % len(quotes)
    daily_quote = quotes[day_index]

    ctx = {
        'profile': profile,
        'recent_orders': recent_orders,
        'order_count': request.user.orders.filter(is_submitted=True).count(),
        'daily_quote': daily_quote,
    }
    return render(request, 'customer/dashboard.html', ctx)


@login_required
@customer_required
def customer_frame_tool(request):
    """画框小工具：占位页，下载链接由 FRAME_TOOL_DOWNLOAD_URL 配置。"""
    from django.conf import settings as dj_settings
    return render(request, 'customer/frame_tool.html', {
        'download_url': getattr(dj_settings, 'FRAME_TOOL_DOWNLOAD_URL', ''),
    })


# ==================== 下单流程 ====================

PLACE_ORDER_UI_VERSION = '20260708-draft'


@never_cache
def api_place_order_build_info(request):
    """Same-origin ping: browser can verify it hits the live Django app."""
    import subprocess
    from django.conf import settings as dj_settings
    git_head = 'unknown'
    try:
        git_head = subprocess.check_output(
            ['git', 'rev-parse', '--short', 'HEAD'],
            cwd=str(dj_settings.BASE_DIR),
            stderr=subprocess.DEVNULL,
        ).decode().strip()
    except Exception:
        pass
    return JsonResponse({
        'ui_version': PLACE_ORDER_UI_VERSION,
        'git_head': git_head,
        'canonical_host': getattr(dj_settings, 'CANONICAL_HOST', ''),
        'host': request.get_host(),
        'authenticated': request.user.is_authenticated,
        'user_id': str(request.user.pk) if request.user.is_authenticated else None,
        'upload_max_file_mb': getattr(dj_settings, 'UPLOAD_MAX_FILE_MB', 200),
    })


@never_cache
@login_required
@customer_required
def api_place_order_draft(request):
    """GET: 读取/确保草稿；POST: 保存；DELETE: 清除后重新开新单号"""
    from utils.place_order_draft import (
        clear_place_order_draft,
        draft_has_content,
        ensure_place_order_draft,
        get_place_order_draft,
        save_place_order_draft,
    )

    if request.method == 'GET':
        ensure = request.GET.get('ensure') == '1'
        draft = get_place_order_draft(request.user)
        if ensure or not draft or not (draft.draft_sn or '').strip():
            draft = ensure_place_order_draft(request.user)
        has_content = draft_has_content(draft.payload if draft else None)
        return JsonResponse({
            'success': True,
            'draft_sn': draft.draft_sn if draft else '',
            'has_content': has_content,
            'draft': draft.payload if (draft and has_content) else None,
            'updated_at': draft.updated_at.strftime('%Y-%m-%d %H:%M') if draft else '',
        })

    if request.method == 'DELETE':
        clear_place_order_draft(request.user)
        draft = ensure_place_order_draft(request.user)
        return JsonResponse({
            'success': True,
            'draft_sn': draft.draft_sn,
            'has_content': False,
            'draft': None,
        })

    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'error': 'JSON 格式错误'}, status=400)

    if not isinstance(payload, dict):
        return JsonResponse({'success': False, 'error': '数据格式错误'}, status=400)

    draft = save_place_order_draft(request.user, payload)
    return JsonResponse({
        'success': True,
        'saved': draft_has_content(draft.payload),
        'draft_sn': draft.draft_sn,
        'updated_at': draft.updated_at.strftime('%Y-%m-%d %H:%M'),
    })


@never_cache
@login_required
@customer_required
def place_order(request):
    """单页下单：产品选择 -> 上传文件 -> 自动识别尺寸 -> 确认提交"""
    try:
        return _place_order_impl(request)
    except Exception:
        logger.exception(
            'place_order fatal user=%s method=%s host=%s',
            getattr(request.user, 'pk', None),
            request.method,
            request.get_host(),
        )
        messages.error(request, '下单页异常，请刷新后重试；若仍失败请联系客服并告知时间。')
        if request.method == 'POST':
            return redirect('place_order')
        return redirect('customer_dashboard')


def _place_order_impl(request):
    profile = request.user.get_effective_customer_profile()
    if not profile:
        messages.error(request, '客户资料异常，请联系客服。')
        return redirect('customer_dashboard')

    if request.method == 'POST':
        try:
            return _handle_quick_order_post(request, profile, profile.pricing_tier)
        except Exception:
            logger.exception('客户下单提交失败 user=%s', request.user.pk)
            messages.error(request, '订单提交失败，请检查规格与文件后重试；若仍失败请联系客服。')
            return redirect('place_order')

    merchant = getattr(profile, 'merchant', None)
    if not profile.merchant_id or merchant is None:
        messages.error(request, '账号尚未分配商家，无法下单。请等待总平台分配商家并由商家审核开通，或联系客服。')
        return redirect('customer_dashboard')

    # GET: 构建规格数据
    try:
        import json
        from utils.depth_standards import DEPTH_BY_THICKNESS
        from utils.order_spec_catalog import build_order_spec_data, scrub_order_spec_prices
        from utils.pricing_tiers import ETCHING_PRODUCTS
        from utils.product_help_text import PRODUCT_HELP_TEXT, PRODUCT_HOVER_TIPS
        spec_data = build_order_spec_data(profile)
        my_profile = getattr(request.user, 'customer_profile', None)
        show_prices = bool(my_profile and my_profile.has_sub_permission('view_prices'))
        if not show_prices:
            scrub_order_spec_prices(spec_data)
        etching_category_keys = [
            cat_key for cat_key, cat_val in spec_data.items()
            if any(
                str(prod_key).startswith('etching_')
                for prod_key in (cat_val.get('products') or {})
            )
        ]

        addresses = request.user.addresses.all()
        default_address = addresses.filter(is_default=True).first()

        def _json_default(obj):
            if isinstance(obj, Decimal):
                return str(obj)
            raise TypeError(f'Object of type {type(obj).__name__} is not JSON serializable')

        response = render(request, 'customer/place_order.html', {
            'spec_data_json': json.dumps(spec_data, ensure_ascii=False, default=_json_default),
            'depth_standards_json': json.dumps(DEPTH_BY_THICKNESS, ensure_ascii=False),
            'etching_products_json': json.dumps(list(ETCHING_PRODUCTS), ensure_ascii=False),
            'etching_category_keys_json': json.dumps(etching_category_keys, ensure_ascii=False),
            'product_help_text_json': json.dumps(PRODUCT_HELP_TEXT, ensure_ascii=False),
            'product_hover_tips_json': json.dumps(PRODUCT_HOVER_TIPS, ensure_ascii=False),
            'addresses': addresses,
            'default_address': default_address,
            'last_note': get_place_order_default_note(profile),
            'upload_max_file_mb': getattr(settings, 'UPLOAD_MAX_FILE_MB', 200),
            'show_prices': show_prices,
        })
        response['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        return response
    except Exception:
        logger.exception('下单页 GET 加载失败 user=%s', request.user.pk)
        messages.error(request, '下单页暂时无法打开，请稍后重试或联系客服。')
        return redirect('customer_dashboard')


@login_required
@customer_required
def order_step1(request):
    """步骤1：参数规格选择（产品名称→材质→厚度→自动价格）"""
    if request.method == 'POST':
        draft = {
            'id': str(uuid.uuid4()),
            'product_name': request.POST.get('product_name'),
            'material': request.POST.get('material'),
            'thickness': request.POST.get('thickness'),
            'length_mm': request.POST.get('length_mm'),
            'width_mm': request.POST.get('width_mm'),
            'quantity': int(request.POST.get('quantity', 1)),
            'unit_price': request.POST.get('unit_price', '0'),
            'boxes_json': request.POST.get('boxes_json', ''),
        }
        request.session[f"draft_{draft['id']}"] = draft
        return redirect('order_step2', draft_id=draft['id'])
    # 按【产品大类→细分产品→材质→厚度】构建两级规格数据
    from utils.order_spec_catalog import build_order_spec_data
    profile = request.user.get_effective_customer_profile()
    spec_data = build_order_spec_data(profile)
    import json
    return render(request, 'customer/order_step1.html', {'spec_data_json': json.dumps(spec_data)})


@login_required
@customer_required
def order_step2(request, draft_id):
    """步骤2：文件上传"""
    draft = request.session.get(f"draft_{draft_id}")
    if not draft:
        messages.error(request, '订单草稿已过期，请重新下单')
        return redirect('place_order')
    if request.method == 'POST':
        file_type = request.POST.get('file_type', 'processed')
        draft['file_standard_checked'] = (file_type == 'standard')
        draft['file_processed'] = (file_type == 'processed')
        draft['is_image_file'] = (file_type == 'image')
        if request.FILES.get('pdf_file'):
            file = request.FILES['pdf_file']
            ext = os.path.splitext(file.name)[1].lower()
            if ext != '.pdf':
                messages.error(request, '仅支持PDF格式文件')
                return redirect('order_step2', draft_id=draft_id)
            filename = f"order_files/{request.user.id}/{uuid.uuid4().hex}{ext}"
            path = default_storage.save(filename, file)
            # PDF转纯黑处理（制版需要）
            try:
                from utils.pdf_processor import convert_pdf_to_black, _get_pdf_local_path
                local_path = _get_pdf_local_path(path)
                if local_path:
                    convert_pdf_to_black(local_path)
                    # 如果原始文件在 OSS，把处理后的文件上传回去
                    if local_path != os.path.join(settings.MEDIA_ROOT, path):
                        with open(local_path, 'rb') as f:
                            default_storage.save(path, f)
                        os.unlink(local_path)
            except Exception:
                pass
            draft['file_path'] = path
            draft['file_name'] = file.name
        request.session[f"draft_{draft_id}"] = draft
        if draft['file_processed']:
            return redirect('order_step3', draft_id=draft_id)
        else:
            return redirect('order_step5', draft_id=draft_id)
    return render(request, 'customer/order_step2.html', {'draft': draft})


@login_required
@customer_required
def order_step3(request, draft_id):
    """步骤3：面积计算（仅处理文件时）"""
    draft = request.session.get(f"draft_{draft_id}")
    if not draft or not draft.get('file_path'):
        messages.error(request, '文件信息缺失')
        return redirect('place_order')
    # 计算PDF面积（优先红框，其次页面尺寸）
    area = _calculate_pdf_area(draft['file_path'])
    draft['area'] = str(area)
    request.session[f"draft_{draft_id}"] = draft

    # 获取PDF页面尺寸，与用户填写尺寸做差异对比
    pdf_w_mm, pdf_h_mm = _get_pdf_page_dimensions(draft['file_path'])
    user_l = float(draft.get('length_mm', 0) or 0)
    user_w = float(draft.get('width_mm', 0) or 0)

    # 差异预警：如果PDF页面尺寸与用户填写尺寸相差超过20%，提示核对
    size_mismatch = False
    mismatch_msg = ''
    if pdf_w_mm and pdf_h_mm and user_l > 0 and user_w > 0:
        pdf_ratio = max(pdf_w_mm, pdf_h_mm) / min(pdf_w_mm, pdf_h_mm)
        user_ratio = max(user_l, user_w) / min(user_l, user_w)
        # 对比长边和短边
        pdf_sides = sorted([pdf_w_mm, pdf_h_mm])
        user_sides = sorted([user_l, user_w])
        long_diff = abs(pdf_sides[1] - user_sides[1]) / user_sides[1] if user_sides[1] > 0 else 0
        short_diff = abs(pdf_sides[0] - user_sides[0]) / user_sides[0] if user_sides[0] > 0 else 0
        if long_diff > 0.20 or short_diff > 0.20:
            size_mismatch = True
            mismatch_msg = (
                f'PDF页面尺寸为 {pdf_w_mm/10:.1f}×{pdf_h_mm/10:.1f}cm，'
                f'与您填写的 {user_l/10:.1f}×{user_w/10:.1f}cm 差异较大。'
                f'系统优先按红框识别或PDF页面计算参考面积，实际制版尺寸以您填写的规格为准。'
            )

    return render(request, 'customer/order_step3.html', {
        'draft': draft,
        'area': area,
        'pdf_width_cm': round(pdf_w_mm / 10, 1) if pdf_w_mm else None,
        'pdf_height_cm': round(pdf_h_mm / 10, 1) if pdf_h_mm else None,
        'size_mismatch': size_mismatch,
        'mismatch_msg': mismatch_msg,
    })


@login_required
@customer_required
def order_step4(request, draft_id):
    """步骤4：效果预览（仅处理文件时）"""
    draft = request.session.get(f"draft_{draft_id}")
    if not draft or not draft.get('file_path'):
        messages.error(request, '文件信息缺失')
        return redirect('place_order')
    # 生成PDF第一页纯黑预览图
    preview_url = None
    preview_filename = f"previews/{draft_id}.png"
    preview_path = os.path.join(settings.MEDIA_ROOT, preview_filename)
    os.makedirs(os.path.dirname(preview_path), exist_ok=True)
    try:
        from utils.pdf_processor import generate_pdf_preview
        # 【修复】降低DPI到72，减少处理时间
        preview_url = generate_pdf_preview(draft['file_path'], preview_filename, dpi=72, black_only=True)
        draft['preview_url'] = preview_url
        request.session[f"draft_{draft_id}"] = draft
    except Exception:
        pass
    return render(request, 'customer/order_step4.html', {'draft': draft, 'preview_url': preview_url})


@login_required
@customer_required
def order_step5(request, draft_id):
    """步骤5：特殊要求填写"""
    draft = request.session.get(f"draft_{draft_id}")
    if not draft:
        messages.error(request, '订单草稿已过期')
        return redirect('place_order')
    profile = request.user.get_effective_customer_profile()
    preset_options = [
        ('no_cut', '不需要裁切'),
        ('double_check', '要求复检'),
    ]
    if request.method == 'POST':
        draft['special_requests'] = request.POST.get('special_requests', '')
        draft['preset_options'] = [
            opt for opt in request.POST.getlist('preset_options')
            if opt != 'urgent'
        ]
        # 保存最后备注
        if draft['special_requests']:
            profile.last_order_note = draft['special_requests']
            profile.save(update_fields=['last_order_note'])
        request.session[f"draft_{draft_id}"] = draft
        return redirect('order_step6', draft_id=draft_id)
    return render(request, 'customer/order_step5.html', {
        'draft': draft,
        'preset_options': preset_options,
        'last_note': get_place_order_default_note(profile),
    })


@login_required
@customer_required
def order_step6(request, draft_id):
    """步骤6：交货时间选择"""
    draft = request.session.get(f"draft_{draft_id}")
    if not draft:
        messages.error(request, '订单草稿已过期')
        return redirect('place_order')
    if request.method == 'POST':
        draft['urgent'] = False
        request.session[f"draft_{draft_id}"] = draft
        return redirect('order_step7', draft_id=draft_id)
    return render(request, 'customer/order_step6.html', {'draft': draft})


@login_required
@customer_required
def order_step7(request, draft_id):
    """步骤7：配送方式选择"""
    draft = request.session.get(f"draft_{draft_id}")
    if not draft:
        messages.error(request, '订单草稿已过期')
        return redirect('place_order')
    addresses = request.user.addresses.all()
    default_address = addresses.filter(is_default=True).first()
    if request.method == 'POST':
        draft['delivery_type'] = request.POST.get('delivery_type')
        draft['address_id'] = request.POST.get('address_id')
        request.session[f"draft_{draft_id}"] = draft
        # 添加到草稿列表
        session_key = f"order_drafts_{request.user.id}"
        drafts = request.session.get(session_key, [])
        draft_id_str = str(draft_id)
        if draft_id_str not in [str(d['id']) for d in drafts]:
            drafts.append({'id': draft_id_str, 'summary': _draft_summary(draft)})
            request.session[session_key] = drafts
        messages.success(request, '订单草稿已保存')
        return redirect('place_order')
    return render(request, 'customer/order_step7.html', {
        'draft': draft,
        'addresses': addresses,
        'default_address': default_address,
    })


@login_required
@customer_required
@require_POST
def remove_draft(request, draft_id):
    """移除草稿"""
    session_key = f"order_drafts_{request.user.id}"
    drafts = request.session.get(session_key, [])
    drafts = [d for d in drafts if d['id'] != str(draft_id)]
    request.session[session_key] = drafts
    request.session.pop(f"draft_{draft_id}", None)
    messages.success(request, '草稿已移除')
    return redirect('place_order')


@login_required
@customer_required
@transaction.atomic
def submit_orders(request):
    """批量提交所有草稿订单"""
    if request.method != 'POST':
        return redirect('place_order')
    session_key = f"order_drafts_{request.user.id}"
    drafts_meta = request.session.get(session_key, [])
    if not drafts_meta:
        messages.error(request, '没有待提交的订单')
        return redirect('place_order')
    profile = request.user.get_effective_customer_profile()
    merchant = profile.merchant
    created_orders = []
    total_amount = Decimal('0')
    has_unpriced_items = False
    for meta in drafts_meta:
        draft = request.session.get(f"draft_{meta['id']}")
        if not draft:
            continue
        # 获取定价（优先使用商户自定义价格，否则按标准规则）
        from utils.pricing_tiers import get_customer_price
        unit_price = get_customer_price(profile, draft.get('product_name'), draft.get('material'), draft.get('thickness'))
        if unit_price <= 0:
            has_unpriced_items = True
        # 创建订单
        order = Order.objects.create(
            customer=request.user,
            merchant=merchant,
            status='pending_confirm',
            urgent=False,
            delivery_type=draft.get('delivery_type', 'express'),
            preset_options=json.dumps(draft.get('preset_options', []), ensure_ascii=False) if isinstance(draft.get('preset_options'), list) else (draft.get('preset_options') or ''),
            is_submitted=True,
        )
        apply_customer_defaults_to_order(
            order, profile, posted_special_requests=draft.get('special_requests', ''),
        )
        order.save(update_fields=['special_requests', 'ship_deadline', 'customer_category'])
        # 设置地址
        addr_id = draft.get('address_id')
        if addr_id:
            try:
                order.delivery_address = Address.objects.get(pk=addr_id, user=request.user)
                order.save(update_fields=['delivery_address'])
            except Address.DoesNotExist:
                pass
        # 创建订单明细
        item = OrderItem.objects.create(
            order=order,
            product_name=draft.get('product_name'),
            material=draft.get('material'),
            thickness=draft.get('thickness'),
            length_mm=Decimal(draft.get('length_mm', 0)),
            width_mm=Decimal(draft.get('width_mm', 0)),
            quantity=_safe_order_quantity(draft.get('quantity', 1)),
            unit_price=unit_price,
            file=draft.get('file_path', ''),
            original_file_name=draft.get('file_name', ''),
            file_processed=draft.get('file_processed', False),
            file_standard_checked=draft.get('file_standard_checked', False),
            is_image_file=draft.get('is_image_file', False),
            preview_image=None,
            red_box_data=draft.get('boxes_json', ''),
            scale_ratio=Decimal(str(draft.get('scale_ratio', 100) or 100)),
            depth=_sanitize_order_depth(draft.get('depth', '常规深度')),
        )
        order.update_total()
        total_amount += order.total_amount
        created_orders.append(order)
    # 信用额度支付
    if created_orders:
        from utils.credit import try_charge_credit
        if has_unpriced_items or total_amount <= 0:
            messages.success(request, f'成功提交 {len(created_orders)} 个订单，等待商家确认报价。')
        elif try_charge_credit(request.user, total_amount)[0]:
            for o in created_orders:
                o.transition_status('paid', operator=request.user, remark='信用额度支付')
                # 自动拼版：订单支付成功后立即生成拼版建议
                from utils.plate_layout import auto_generate_plate_layout_for_order
                auto_generate_plate_layout_for_order(o)
                o.plate_status = 'auto_generated'
                o.save(update_fields=['plate_status'])
            messages.success(request, f'成功提交 {len(created_orders)} 个订单，已使用信用额度支付。')
        else:
            for o in created_orders:
                o.transition_status('pending_payment', operator=request.user, remark='信用额度不足')
            messages.warning(request, f'成功提交 {len(created_orders)} 个订单，但信用额度不足，订单状态为待支付。')
    # 清理session
    request.session.pop(session_key, None)
    for meta in drafts_meta:
        request.session.pop(f"draft_{meta['id']}", None)
    return redirect('my_orders')


def _draft_summary(draft):
    """生成草稿摘要"""
    materials = dict(OrderItem.MATERIAL_CHOICES)
    products = dict(OrderItem.PRODUCT_NAME_CHOICES)
    return f"{products.get(draft.get('product_name'), '')} {materials.get(draft.get('material'), '')} {draft.get('thickness', '')}mm × {draft.get('quantity', 1)}"


# ==================== 订单管理 ====================

@login_required
@customer_required
def my_orders(request):
    """我的订单列表（带统计看板、日期筛选、自动确认收货）"""
    from django.utils import timezone
    from datetime import timedelta
    from django.core.paginator import Paginator

    status_filter = request.GET.get('status')
    start_date = request.GET.get('start_date')
    end_date = request.GET.get('end_date')

    orders = request.user.orders.filter(is_submitted=True).prefetch_related('items', 'complaints')
    if status_filter:
        orders = orders.filter(status=status_filter)
    if start_date:
        orders = orders.filter(created_at__date__gte=start_date)
    if end_date:
        orders = orders.filter(created_at__date__lte=end_date)
    orders = orders.order_by('-created_at')

    # ===== 当前列表汇总（基于筛选后的全部订单，但不遍历明细） =====
    list_count = orders.count()
    list_amount = orders.aggregate(s=Sum('total_amount'))['s'] or 0

    paginator = Paginator(orders, 10)
    page_obj = paginator.get_page(request.GET.get('page'))
    page_orders = list(page_obj.object_list)

    # 列表页只读缓存数据，不在请求内查外部物流或生成 PDF 缩略图，避免页面超时。
    from utils.order_preview import enrich_customer_order_items
    for order in page_orders:
        order.tracking_summary = None
        if order.status in ('shipped', 'received') and order.tracking_number:
            if order.tracking_status and order.tracking_last_context:
                order.tracking_summary = order.get_tracking_summary()
        enrich_customer_order_items(order)
        for item in order.items.all():
            item.file_exists = bool(item.file)

    # ===== 自动确认收货：已发货超过7天未确认的订单 =====
    seven_days_ago = timezone.now() - timedelta(days=7)
    auto_confirm_orders = request.user.orders.filter(
        status='shipped',
        shipped_at__isnull=False,
        shipped_at__lte=seven_days_ago
    )
    for o in auto_confirm_orders:
        o.transition_status('received', operator=None, remark='系统自动确认收货（发货后7天）')

    # ===== 统计看板数据（基于全部已提交订单） =====
    all_orders = request.user.orders.filter(is_submitted=True)

    # 总订单数、总金额
    total_orders = all_orders.count()
    total_amount = all_orders.aggregate(s=Sum('total_amount'))['s'] or 0

    # 总版数（所有OrderItem的quantity之和）
    from apps.orders.models import OrderItem
    total_plates = OrderItem.objects.filter(
        order__customer=request.user, order__is_submitted=True
    ).aggregate(s=Sum('quantity'))['s'] or 0

    # 产品类型分布（按product_name分组）
    product_stats = OrderItem.objects.filter(
        order__customer=request.user, order__is_submitted=True
    ).values('product_name').annotate(
        order_count=Count('order', distinct=True),
        total_qty=Sum('quantity')
    ).order_by('-total_qty')[:5]
    from utils.product_labels import get_product_display_name
    for s in product_stats:
        s['label'] = get_product_display_name(s['product_name'])

    # 状态分组统计
    status_stats = {
        'pending': all_orders.filter(status__in=['pending_confirm', 'design_confirmed', 'pending_payment']).count(),
        'producing': all_orders.filter(status__in=['paid', 'in_production']).count(),
        'shipped': all_orders.filter(status='shipped').count(),
        'completed': all_orders.filter(status='received').count(),
    }

    import json
    return render(request, 'customer/my_orders.html', {
        'orders': page_orders,
        'page_obj': page_obj,
        'status_choices': Order.STATUS_CHOICES,
        'current_status': status_filter,
        'start_date': start_date,
        'end_date': end_date,
        'total_orders': total_orders,
        'total_amount': total_amount,
        'total_plates': total_plates,
        'product_stats': product_stats,
        'product_stats_json': json.dumps(list(product_stats), ensure_ascii=False),
        'status_stats': status_stats,
        'list_count': list_count,
        'list_amount': list_amount,
    })


@login_required
@customer_required
def order_detail(request, order_id):
    """订单详情（含物流轨迹）"""
    order = get_object_or_404(
        Order.objects.select_related('delivery_address', 'customer').prefetch_related('items', 'communications__sender'),
        pk=order_id, customer=request.user, is_submitted=True,
    )

    if request.method != 'POST':
        order.sync_items_pricing_with_red_boxes()

    from utils.order_preview import enrich_customer_order_items
    enrich_customer_order_items(order)

    # 红框预览与计费同源：清洗说明框并按 red_box_data 精确裁剪
    import os
    from django.conf import settings
    for item in order.items.all():
        if item.file:
            try:
                from utils.pdf_processor import heal_order_item_red_box_previews
                heal_order_item_red_box_previews(item)
            except Exception:
                pass
        
        # 【修复】实时生成红框预览图的签名 URL（支持相对路径和旧签名 URL）
        if item.red_box_previews and isinstance(item.red_box_previews, list):
            try:
                from django.core.files.storage import default_storage
                from urllib.parse import unquote
                import re
                for preview in item.red_box_previews:
                    if 'file_path' in preview:
                        file_path = preview['file_path']
                        if 'oss-cn-shanghai.aliyuncs.com' in file_path:
                            decoded_path = unquote(file_path)
                            match = re.search(r'(previews/red_boxes/[^?]+)', decoded_path)
                            if match:
                                rel_path = match.group(1)
                                preview['file_path'] = default_storage.url(rel_path)
                        elif file_path.startswith('previews/'):
                            preview['file_path'] = default_storage.url(file_path)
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

    return render(request, 'customer/order_detail.html', {
        'order': order,
        'tracking_data': tracking_data,
        'tracking_query_error': tracking_query_error,
    })


@login_required
@customer_required
@require_POST
def add_order_message(request, order_id):
    """客户在订单详情中回复商家留言。"""
    order = get_object_or_404(Order, pk=order_id, customer=request.user, is_submitted=True)
    content = request.POST.get('content', '').strip()
    if content:
        CommunicationLog.objects.create(order=order, sender=request.user, content=content)
        messages.success(request, '订单留言已发送')
    else:
        messages.error(request, '请填写留言内容')
    return redirect('order_detail', order_id=order_id)


@login_required
@customer_required
@require_POST
@transaction.atomic
def cancel_order(request, order_id):
    """取消订单（生产前可取消）"""
    order = get_object_or_404(Order, pk=order_id, customer=request.user)
    if not order.can_cancel():
        messages.error(request, '该订单当前状态无法取消，请联系商家处理')
        return redirect('order_detail', order_id=order_id)
    # 退回信用额度（仅未结清的订单）
    if order.status == 'paid' and not order.is_settled:
        from utils.credit import release_credit
        release_credit(request.user, order.total_amount)
    order.transition_status('cancelled', operator=request.user, remark='用户主动取消')
    messages.success(request, '订单已取消')
    return redirect('my_orders')


@login_required
@customer_required
@require_POST
@transaction.atomic
def delete_cancelled_order(request, order_id):
    """客户仅可删除自己的已取消订单。"""
    order = get_object_or_404(Order, pk=order_id, customer=request.user, is_submitted=True)
    if order.status != 'cancelled':
        messages.error(request, '只有已取消订单可以删除')
        return redirect('order_detail', order_id=order_id)
    order_sn = order.sn
    order.delete()
    messages.success(request, f'已删除订单 {order_sn}')
    return redirect('my_orders')


@login_required
@customer_required
@require_POST
def confirm_receipt(request, order_id):
    """用户确认收货"""
    order = get_object_or_404(Order, pk=order_id, customer=request.user, status='shipped')
    order.transition_status('received', operator=request.user, remark='用户确认收货')
    messages.success(request, '已确认收货')
    return redirect('my_orders')


# ==================== 快捷单页下单 ====================

@login_required
@customer_required
def quick_order(request):
    """兼容旧入口，重定向到统一下单页"""
    return redirect('place_order')


@login_required
@customer_required
def quick_order_upload(request):
    """AJAX：上传PDF并返回识别的尺寸信息"""
    if request.method != 'POST' or not request.FILES.get('pdf_file'):
        return JsonResponse({'success': False, 'error': '请上传PDF文件'})

    file = request.FILES['pdf_file']
    ext = os.path.splitext(file.name)[1].lower()
    if ext != '.pdf':
        return JsonResponse({'success': False, 'error': '仅支持PDF格式文件'})

    try:
        filename = f"order_files/{request.user.id}/{uuid.uuid4().hex}{ext}"
        path = default_storage.save(filename, file)

        # 获取本地文件路径（OSS 文件会下载到临时文件）
        from utils.pdf_processor import _get_pdf_local_path
        local_path = _get_pdf_local_path(path)
        if not local_path:
            return JsonResponse({'success': False, 'error': '文件保存失败'})

        # 【修复】先识别红框（必须在转纯黑之前！）
        from utils.pdf_red_box import smart_extract_boxes_for_order
        box_info = smart_extract_boxes_for_order(local_path)

        # 计算面积（复用已识别的框信息）
        area = _calculate_pdf_area(local_path, box_info)

        # 获取页面尺寸
        pdf_w_mm, pdf_h_mm = _get_pdf_page_dimensions(local_path)

        from utils.customer_media_urls import customer_upload_asset_url

        box_previews = []
        merged_preview_url = None
        try:
            from utils.pdf_processor import extract_box_images, merge_box_images
            boxes_dir = f"order_files/{request.user.id}/box_previews/{uuid.uuid4().hex}"
            boxes_result = extract_box_images(
                local_path,
                boxes_dir,
                dpi=72,
                color_mode="binary",
                box_info=box_info,
            )

            if boxes_result and boxes_result.get('boxes'):
                for box in boxes_result['boxes']:
                    box_url = customer_upload_asset_url(request, box['file_path'])
                    box_previews.append({
                        'index': box['index'],
                        'page': box['page'],
                        'x': box['x'],
                        'y': box['y'],
                        'width': box['width'],
                        'height': box['height'],
                        'width_mm': box['width_mm'],
                        'height_mm': box['height_mm'],
                        'area_mm2': box['area_mm2'],
                        'preview_url': box_url,
                        'file_path': box['file_path'],
                    })

                merged_filename = f"order_files/{request.user.id}/previews/{uuid.uuid4().hex}_merged.png"
                box_images_for_merge = [
                    {'file_path': b['file_path']}
                    for b in box_previews
                ]
                merge_box_images(box_images_for_merge, merged_filename, max_cols=4)
                merged_preview_url = customer_upload_asset_url(request, merged_filename)

            logger.info('框预览图生成成功: %d 个框, 文件: %s', len(box_previews), file.name)
        except Exception:
            logger.exception('框预览图生成失败')

        preview_url = None
        try:
            from utils.pdf_processor import generate_pdf_preview
            from utils.customer_media_urls import customer_preview_storage_path
            preview_path = customer_preview_storage_path(request.user.id)
            preview_result = generate_pdf_preview(
                local_path, preview_path, dpi=72, black_only=True,
            )
            if preview_result:
                preview_url = customer_upload_asset_url(request, preview_path)
            logger.info('整体预览图生成成功: %s, 文件: %s', preview_url, file.name)
        except Exception:
            logger.exception('整体预览图生成失败')

        if local_path != os.path.join(settings.MEDIA_ROOT, path):
            try:
                os.unlink(local_path)
            except Exception:
                logger.warning('清理临时PDF文件失败', exc_info=True)

        response_data = {
            'success': True,
            'file_path': path,
            'file_name': file.name,
            'area': area,
            'pdf_width_mm': pdf_w_mm,
            'pdf_height_mm': pdf_h_mm,
            'preview_url': preview_url,
            'merged_preview_url': merged_preview_url,
            'box_previews': box_previews,
        }

        if box_info:
            response_data['box_count'] = box_info['box_count']
            response_data['first_length'] = box_info['first_length']
            response_data['first_width'] = box_info['first_width']
            response_data['first_quantity'] = box_info['first_quantity']
            response_data['boxes'] = box_info['boxes']

        return JsonResponse(response_data)
    except Exception as e:
        logger.exception('单文件上传处理失败')
        return JsonResponse({'success': False, 'error': f'文件处理失败: {str(e)}'})


@login_required
@customer_required
def batch_upload_files(request):
    """AJAX：接收 PDF 上传，保存文件并立即处理识别结果，不再停留在 pending。"""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': '请使用POST请求'})

    files = request.FILES.getlist('pdf_files')
    if not files:
        return JsonResponse({'success': False, 'error': '请上传PDF文件'})

    max_batch = getattr(settings, 'UPLOAD_MAX_FILES_PER_BATCH', 15)
    max_file_mb = getattr(settings, 'UPLOAD_MAX_FILE_MB', 200)
    max_file_bytes = max_file_mb * 1024 * 1024
    if len(files) > max_batch:
        return JsonResponse({
            'success': False,
            'error': f'单次最多上传 {max_batch} 个 PDF，请分批上传',
        })

    results = []
    for file in files:
        ext = os.path.splitext(file.name)[1].lower()
        if ext != '.pdf':
            results.append({
                'success': False,
                'error': '仅支持PDF格式',
                'file_name': file.name,
            })
            continue

        if file.size > max_file_bytes:
            results.append({
                'success': False,
                'error': f'文件超过 {max_file_mb}MB 上限（当前 {file.size // (1024 * 1024)}MB）',
                'file_name': file.name,
            })
            continue

        try:
            filename = f"order_files/{request.user.id}/{uuid.uuid4().hex}{ext}"
            path = default_storage.save(filename, file)

            task = OrderUploadTask.objects.create(
                user=request.user,
                file_path=path,
                original_name=file.name,
                status='processing',
            )

            _process_upload_task(task.id, already_processing=False)
            task.refresh_from_db()

            result_data = task.result or {}
            if task.status == 'done':
                    from utils.customer_media_urls import rewrite_preview_url
                    result_data = dict(result_data)
                    result_data['preview_url'] = rewrite_preview_url(
                        request,
                        preview_url=result_data.get('preview_url') or '',
                        preview_path=result_data.get('preview_path') or '',
                    )
                    merged_preview_url = None
                    if result_data.get('merged_preview_path'):
                        merged_preview_url = rewrite_preview_url(
                            request,
                            preview_url='',
                            preview_path=result_data.get('merged_preview_path'),
                        )
                    box_previews_with_url = []
                    for bp in result_data.get('box_previews', []):
                        bp_copy = dict(bp)
                        bp_copy['preview_url'] = rewrite_preview_url(
                            request,
                            preview_url='',
                            preview_path=bp.get('file_path', ''),
                        )
                        box_previews_with_url.append(bp_copy)
                    payload = {
                        'success': True,
                        'task_id': str(task.id),
                        'file_path': path,
                        'file_name': file.name,
                        'status': task.status,
                        'preview_url': result_data.get('preview_url'),
                        'preview_path': result_data.get('preview_path'),
                        'merged_preview_url': merged_preview_url,
                        'box_previews': box_previews_with_url,
                        'area': result_data.get('area', 0),
                        'pdf_width_mm': result_data.get('pdf_width_mm'),
                        'pdf_height_mm': result_data.get('pdf_height_mm'),
                        'box_count': result_data.get('box_count', 0),
                        'first_length': result_data.get('first_length', 0),
                        'first_width': result_data.get('first_width', 0),
                        'first_quantity': result_data.get('first_quantity', 1),
                        'boxes': result_data.get('boxes', []),
                    }
            else:
                payload = {
                    'success': False,
                    'task_id': str(task.id),
                    'file_path': path,
                    'file_name': file.name,
                    'status': task.status,
                    'error': task.error or '识别失败',
                }
            results.append(payload)
        except Exception:
            logger.exception('创建上传任务失败: %s', file.name)
            results.append({
                'success': False,
                'error': '文件保存失败，请稍后重试',
                'file_name': file.name,
            })

    return JsonResponse({'success': True, 'files': results})


@login_required
@customer_required
def api_upload_task_status(request):
    """AJAX：查询上传任务处理状态（用于前端轮询）"""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': '请使用POST请求'})

    task_id = request.POST.get('task_id', '').strip()
    if not task_id:
        return JsonResponse({'success': False, 'error': '缺少任务ID'})

    try:
        task = OrderUploadTask.objects.get(id=task_id, user=request.user)
    except OrderUploadTask.DoesNotExist:
        return JsonResponse({'success': False, 'error': '任务不存在'})

    # 安全网：如果任务 pending/processing 超过 10 分钟，可能是 worker 重启导致线程丢失，自动重试
    if task.status in ('pending', 'processing') and task.updated_at < timezone.now() - timezone.timedelta(minutes=10):
        task.status = 'pending'
        task.save(update_fields=['status', 'updated_at'])
        queue_upload_task(task.id)

    result = task.result
    if isinstance(result, dict):
        from utils.customer_media_urls import rewrite_preview_url
        result = dict(result)
        result['preview_url'] = rewrite_preview_url(
            request,
            preview_url=result.get('preview_url') or '',
            preview_path=result.get('preview_path') or '',
        )
        if result.get('merged_preview_path'):
            result['merged_preview_url'] = rewrite_preview_url(
                request,
                preview_url='',
                preview_path=result.get('merged_preview_path'),
            )
        box_previews_with_url = []
        for bp in result.get('box_previews', []):
            bp_copy = dict(bp)
            bp_copy['preview_url'] = rewrite_preview_url(
                request,
                preview_url='',
                preview_path=bp.get('file_path', ''),
            )
            box_previews_with_url.append(bp_copy)
        result['box_previews'] = box_previews_with_url

    return JsonResponse({
        'success': True,
        'task_id': str(task.id),
        'status': task.status,
        'file_name': task.original_name,
        'file_path': task.file_path,
        'result': result,
        'error': task.error,
    })


@login_required
@customer_required
def api_customer_upload_asset(request):
    """同源读取客户上传目录下的预览/PDF（避免 OSS 跨域导致 Canvas 失败）。"""
    path = request.GET.get('path', '').strip().replace('\\', '/').lstrip('/')
    from utils.file_access import assert_customer_file_path
    ok, err = assert_customer_file_path(request.user, path)
    if not ok:
        return HttpResponse(status=404)
    try:
        print(type(default_storage))
        if not default_storage.exists(path):
            return HttpResponse(status=404)
        with default_storage.open(path) as fh:
            data = fh.read()
    except Exception:
        logger.exception('读取客户上传资源失败 path=%s', path)
        return HttpResponse(status=404)
    content_type = 'application/octet-stream'
    lower = path.lower()
    if lower.endswith('.png'):
        content_type = 'image/png'
    elif lower.endswith('.jpg') or lower.endswith('.jpeg'):
        content_type = 'image/jpeg'
    elif lower.endswith('.pdf'):
        content_type = 'application/pdf'
    response = HttpResponse(data, content_type=content_type)
    response['Cache-Control'] = 'private, max-age=3600'
    return response


def _resolve_effect_preview_storage_path(effect_url):
    """Map effect preview URL (same-origin upload-asset or /media/) to storage path."""
    from urllib.parse import parse_qs, unquote, urlparse

    if not effect_url:
        return ''
    raw = str(effect_url).strip()
    if 'upload-asset' in raw:
        parsed = urlparse(raw if '://' in raw else f'http://local{raw}')
        rel = unquote((parse_qs(parsed.query).get('path') or [''])[0])
        if rel and '..' not in rel.replace('\\', '/').split('/'):
            return rel.lstrip('/')
    if raw.startswith(settings.MEDIA_URL):
        return raw[len(settings.MEDIA_URL):].lstrip('/')
    prefix = '/' + settings.MEDIA_URL.lstrip('/')
    if raw.startswith(prefix):
        return raw[len(prefix):].lstrip('/')
    if raw.startswith('order_files/'):
        return raw
    if raw.startswith('http') and settings.MEDIA_URL.lstrip('/') in raw:
        return raw.split(settings.MEDIA_URL.lstrip('/'), 1)[-1].split('?')[0]
    return ''


def _save_effect_preview_as_item_preview(item, effect_url):
    """
    把下单页生成的效果图保存为 OrderItem.preview_image。
    effect_url 可能是完整 URL 或相对路径（/media/customer_previews/xxx.png）。
    保存到 customer_previews/{item.id}.png，方便 my_orders 直接复用。
    """
    from django.core.files.storage import default_storage
    from django.core.files.base import ContentFile
    import shutil

    # 从 URL 中提取相对路径
    relative_path = _resolve_effect_preview_storage_path(effect_url)
    if not relative_path and effect_url.startswith(settings.MEDIA_URL):
        relative_path = effect_url[len(settings.MEDIA_URL):]
    elif not relative_path and effect_url.startswith('/' + settings.MEDIA_URL.lstrip('/')):
        relative_path = effect_url[len('/' + settings.MEDIA_URL.lstrip('/')):]
    elif not relative_path and effect_url.startswith('http'):
        # Full http URL: try MEDIA_URL prefix, else download
        media_url_full = settings.MEDIA_URL
        if media_url_full.startswith('/') and hasattr(settings, 'BASE_URL'):
            media_url_full = settings.BASE_URL.rstrip('/') + media_url_full
        if media_url_full in effect_url:
            relative_path = effect_url.split(media_url_full, 1)[1].split('?')[0]
        else:
            import requests
            response = requests.get(effect_url, timeout=10)
            response.raise_for_status()
            target_rel = f"customer_previews/{item.id}.png"
            default_storage.save(target_rel, ContentFile(response.content))
            item.preview_image = target_rel
            item.save(update_fields=['preview_image'])
            return

    if not relative_path:
        return

    source_path = os.path.join(settings.MEDIA_ROOT, relative_path)
    target_rel = f"customer_previews/{item.id}.png"
    target_path = os.path.join(settings.MEDIA_ROOT, target_rel)

    if os.path.exists(source_path):
        os.makedirs(os.path.dirname(target_path), exist_ok=True)
        shutil.copy2(source_path, target_path)
        item.preview_image = target_rel
        item.save(update_fields=['preview_image'])
    elif default_storage.exists(relative_path):
        # 文件在存储后端（OSS）上，下载后重新保存
        content = default_storage.open(relative_path).read()
        default_storage.save(target_rel, ContentFile(content))
        item.preview_image = target_rel
        item.save(update_fields=['preview_image'])


@transaction.atomic
def _handle_quick_order_post(request, profile, tier):
    """处理单页下单的POST请求（支持规格组模式 / 混合规格下单）"""
    from utils.pricing_tiers import get_customer_price, is_hidden_order_product
    import json

    # 其他字段
    special_requests = request.POST.get('special_requests', '')
    preset_options = json.dumps([
        opt for opt in request.POST.getlist('preset_options')
        if opt != 'urgent'
    ], ensure_ascii=False)
    urgent = False
    delivery_type = request.POST.get('delivery_type', 'express')
    address_id = request.POST.get('address_id')

    # 文件类型（旧兼容）
    file_type = request.POST.get('file_type', 'processed')
    file_processed = (file_type == 'processed')
    file_standard_checked = (file_type == 'standard')
    is_image_file = (file_type == 'image')

    # ========== 尝试规格组模式 ==========
    spec_groups_json = request.POST.get('spec_groups_data', '')
    spec_groups = []
    if spec_groups_json:
        try:
            spec_groups = json.loads(spec_groups_json)
        except json.JSONDecodeError:
            spec_groups = []

    # ========== 回退到旧 files_data 模式 ==========
    if not spec_groups:
        files_data_json = request.POST.get('files_data', '[]')
        try:
            files_data = json.loads(files_data_json)
        except json.JSONDecodeError:
            files_data = []

        # 兼容旧版单文件字段
        if not files_data:
            file_path = request.POST.get('file_path', '')
            if file_path:
                files_data = [{
                    'file_path': file_path,
                    'length_mm': request.POST.get('length_mm', 0) or 0,
                    'width_mm': request.POST.get('width_mm', 0) or 0,
                    'quantity': request.POST.get('quantity', 1),
                }]

        if not files_data:
            messages.error(request, '请上传至少一个文件')
            return redirect('place_order')

        product_name = request.POST.get('product_name')
        material = request.POST.get('material')
        thickness = request.POST.get('thickness')
        unit_price = get_customer_price(profile, product_name, material, thickness)

        spec_groups = [{
            'product_name': product_name,
            'material': material,
            'thickness': thickness,
            'unit_price': float(unit_price) if unit_price else 0,
            'files': files_data,
        }]

    if not spec_groups:
        messages.error(request, '请添加至少一组文件并上传')
        return redirect('place_order')

    merchant = getattr(profile, 'merchant', None)
    if not profile.merchant_id or merchant is None:
        messages.error(request, '账号尚未分配商家，无法下单。请等待总平台分配商家并由商家审核开通，或联系客服。')
        return redirect('place_order')

    # 检查所有规格组数据
    total_files = 0
    for gi, sg in enumerate(spec_groups):
        group_label = f'{gi + 1:03d}号文件'
        if not sg.get('product_name'):
            messages.error(request, f'{group_label}：请选择细分产品')
            return redirect('place_order')
        if is_hidden_order_product(sg.get('product_name')):
            messages.error(request, f'{group_label}：该产品已下架，请重新选择')
            return redirect('place_order')
        if not sg.get('material'):
            messages.error(request, f'{group_label}：请选择材质')
            return redirect('place_order')
        if not sg.get('thickness'):
            messages.error(request, f'{group_label}：请选择厚度')
            return redirect('place_order')
        files = sg.get('files', [])
        if not files:
            messages.error(request, f'{group_label}：请上传至少一个文件')
            return redirect('place_order')
        total_files += len(files)

    # 创建订单（优先占用草稿暂定单号）
    from django.utils import timezone
    from utils.place_order_draft import claim_draft_sn_for_order

    preferred_sn = request.POST.get('draft_sn', '').strip()
    claimed_sn = claim_draft_sn_for_order(request.user, preferred_sn)
    order = Order(
        customer=request.user,
        merchant=merchant,
        status='pending_confirm',
        urgent=urgent,
        delivery_type=delivery_type,
        preset_options=preset_options,
        is_submitted=True,
        submitted_at=timezone.now(),
        file_uploaded_at=timezone.now(),
    )
    if claimed_sn:
        order.sn = claimed_sn
    order.save()
    apply_customer_defaults_to_order(order, profile, posted_special_requests=special_requests)
    order.save(update_fields=['special_requests', 'ship_deadline', 'customer_category'])

    # 地址 + 运费预估
    if address_id:
        address = None
        try:
            address = Address.objects.get(pk=address_id, user=request.user)
            order.delivery_address = address
            fee_result = estimate_order_delivery_fee(
                order_items=spec_groups,
                customer_province=address.province,
                customer_city=address.city or '',
                address=address,
            )
            order.delivery_fee = fee_result['estimated_fee']
            order.delivery_factory = fee_result['factory']
            order.save(update_fields=['delivery_address', 'delivery_fee', 'delivery_factory'])
        except Address.DoesNotExist:
            pass
        except Exception:
            logger.exception('下单运费预估失败 order=%s', order.pk)
            if address is not None:
                order.delivery_address = address
                order.save(update_fields=['delivery_address'])

    # 为每个规格组的每个文件创建订单明细
    from utils.pdf_red_box import filter_instruction_label_boxes

    all_items = []
    has_unpriced_items = False
    for sg in spec_groups:
        product_name = sg.get('product_name')
        material = sg.get('material')
        thickness = sg.get('thickness')
        unit_price = Decimal(str(sg.get('unit_price', 0) or 0))
        # 如果前端没传 unit_price，从定价表获取
        if not unit_price or unit_price <= 0:
            unit_price = get_customer_price(profile, product_name, material, thickness)
            if not unit_price:
                unit_price = Decimal('0')
        add_texture = bool(sg.get('add_texture'))
        from utils.pricing_tiers import apply_texture_surcharge
        unit_price = apply_texture_surcharge(unit_price, product_name, add_texture)
        if unit_price <= 0:
            has_unpriced_items = True

        files = sg.get('files', [])
        group_special_requests = sg.get('special_requests', '')
        if add_texture and '添加底纹' not in (group_special_requests or ''):
            note = '添加底纹（版费+30%）'
            group_special_requests = f'{group_special_requests}；{note}' if group_special_requests else note
        for fd in files:
            item_length = Decimal(str(fd.get('length_mm', 0) or 0))
            item_width = Decimal(str(fd.get('width_mm', 0) or 0))
            item_qty = _safe_order_quantity(fd.get('quantity', 1))
            # 单文件缩放比例（兼容旧版整组统一传入）
            file_scale_ratio = fd.get('scale_ratio')
            if file_scale_ratio is None:
                file_scale_ratio = sg.get('scale_ratio', 100)
            from utils.scale_ratio import sanitize_scale_ratio
            scale_ratio = sanitize_scale_ratio(file_scale_ratio)
            # 深度要求
            depth = _sanitize_order_depth(fd.get('depth', '') or sg.get('depth', ''))
            emboss_direction = fd.get('emboss_direction', '') or sg.get('emboss_direction', '')
            emboss_strength_val = fd.get('emboss_strength') or sg.get('emboss_strength')
            emboss_strength = Decimal(str(emboss_strength_val)) if emboss_strength_val else None

            item = OrderItem.objects.create(
                order=order,
                product_name=product_name,
                material=material,
                thickness=thickness,
                length_mm=item_length,
                width_mm=item_width,
                quantity=item_qty,
                unit_price=unit_price,
                file=fd.get('file_path', ''),
                original_file_name=fd.get('file_name', ''),
                file_processed=file_processed,
                file_standard_checked=file_standard_checked,
                is_image_file=is_image_file,
                red_box_data=json.dumps(
                    filter_instruction_label_boxes(fd.get('boxes') or []),
                    ensure_ascii=False,
                ),
                special_requests=group_special_requests,
                scale_ratio=scale_ratio,
                depth=depth,
                emboss_direction=emboss_direction,
                emboss_strength=emboss_strength,
            )

            # 【修复】如果用户在下单页选中了效果图，保存为订单预览图
            selected_effect_url = fd.get('selected_effect_url', '')
            if selected_effect_url:
                try:
                    _save_effect_preview_as_item_preview(item, selected_effect_url)
                except Exception:
                    logger.exception('保存订单效果图预览失败')

            all_items.append(item)

    order.update_total()

    # 保存常用备注
    if special_requests:
        profile.last_order_note = special_requests
        profile.save(update_fields=['last_order_note'])

    # 信用额度支付
    from utils.credit import try_charge_credit
    if has_unpriced_items or order.total_amount <= 0:
        messages.success(request, f'订单 {order.sn} 提交成功（含{total_files}个文件），等待商家确认报价。')
    elif try_charge_credit(request.user, order.total_amount)[0]:
        order.transition_status('paid', operator=request.user, remark='信用额度支付')
        try:
            from utils.plate_layout import auto_generate_plate_layout_for_order
            auto_generate_plate_layout_for_order(order)
            order.plate_status = 'auto_generated'
            order.save(update_fields=['plate_status'])
        except Exception:
            logger.exception('自动拼版失败 order=%s', order.sn)
        messages.success(request, f'订单 {order.sn} 提交成功（含{total_files}个文件），已使用信用额度支付。')
    else:
        order.transition_status('pending_payment', operator=request.user, remark='信用额度不足')
        messages.warning(request, f'订单 {order.sn} 提交成功（含{total_files}个文件），但信用额度不足，订单状态为待支付。')

    from utils.place_order_draft import clear_place_order_draft
    clear_place_order_draft(request.user)

    return redirect('my_orders')


# ==================== 个人中心相关模板视图 ====================

@login_required
@customer_required
def profile_view(request):
    """个人中心 - 资料修改"""
    from apps.accounts.forms import CustomerProfileForm
    profile_obj = request.user.get_effective_customer_profile()
    my_profile = request.user.customer_profile
    if request.method == 'POST':
        # 子账号只能修改自己的真实姓名
        if not my_profile.is_main_account:
            my_profile.real_name = request.POST.get('real_name', my_profile.real_name)
            my_profile.save(update_fields=['real_name'])
            messages.success(request, '个人信息已更新')
            return redirect('profile')
        form = CustomerProfileForm(request.POST, instance=profile_obj)
        if form.is_valid():
            form.save()
            messages.success(request, '个人信息已更新')
            return redirect('profile')
    else:
        form = CustomerProfileForm(instance=profile_obj)
    return render(request, 'customer/profile.html', {'form': form, 'profile': profile_obj, 'my_profile': my_profile})



# ==================== 客户子账号管理 ====================

def customer_main_required(view_func):
    """装饰器：仅客户主账号可操作"""
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated or request.user.user_type != 'customer':
            messages.error(request, '请先以终端用户身份登录')
            return redirect('login')
        profile = getattr(request.user, 'customer_profile', None)
        if not profile or not profile.is_main_account:
            messages.error(request, '仅主账号可操作')
            return redirect('customer_dashboard')
        return view_func(request, *args, **kwargs)
    return wrapper


@login_required
@customer_required
@customer_main_required
def subaccount_list(request):
    """客户子账号列表"""
    profile = request.user.customer_profile
    subaccounts = profile.sub_accounts.select_related('user').all()
    return render(request, 'customer/subaccount_list.html', {
        'subaccounts': subaccounts,
        'max_count': profile.max_sub_accounts,
        'current_count': subaccounts.count(),
    })


@login_required
@customer_required
@customer_main_required
def subaccount_add(request):
    """主账号添加子账号"""
    profile = request.user.customer_profile
    if not profile.merchant_id:
        messages.error(request, '账号尚未分配商家，无法创建子账号，请等待总平台分配。')
        return redirect('customer_subaccount_list')
    if profile.sub_accounts.count() >= profile.max_sub_accounts:
        messages.error(request, f'子账号数量已达上限 ({profile.max_sub_accounts})')
        return redirect('customer_subaccount_list')

    if request.method == 'POST':
        phone = request.POST.get('phone')
        username = request.POST.get('username')
        password = request.POST.get('password')
        real_name = request.POST.get('real_name', '')

        from apps.accounts.user_utils import phone_taken_for_type, suggest_username
        if phone_taken_for_type(phone, 'customer'):
            messages.error(request, '该手机号已注册终端客户账号')
        else:
            username = suggest_username(phone, 'customer', username or phone)
            user = User.objects.create_user(
                username=username, phone=phone, password=password,
                user_type='customer', is_approved=True
            )
            sub = CustomerProfile(
                user=user,
                merchant=profile.merchant,
                company_name=profile.company_name,
                province=profile.province,
                city=profile.city,
                real_name=real_name,
                invite_code=profile.invite_code,
                registration_status='approved',
                pricing_tier=profile.pricing_tier,
                custom_prices=profile.custom_prices,
                is_main_account=False,
                parent=profile,
            )
            sub.set_sub_permissions(request.POST.getlist('permissions'))
            sub.save()
            messages.success(request, '子账号创建成功')
            return redirect('customer_subaccount_list')

    return render(request, 'customer/subaccount_form.html', {
        'title': '新增子账号',
        'max_count': profile.max_sub_accounts,
        'current_count': profile.sub_accounts.count(),
        'permission_choices': CustomerProfile.SUB_PERMISSION_CHOICES,
        'checked_permissions': list(CustomerProfile.VALID_SUB_PERMISSIONS),
    })


@login_required
@customer_required
@customer_main_required
def subaccount_edit(request, user_id):
    """主账号编辑子账号"""
    profile = request.user.customer_profile
    sub_profile = get_object_or_404(
        CustomerProfile, user_id=user_id, parent=profile
    )
    if request.method == 'POST':
        sub_profile.user.is_active = request.POST.get('is_active') == 'on'
        sub_profile.user.save(update_fields=['is_active'])
        sub_profile.real_name = request.POST.get('real_name', sub_profile.real_name)
        sub_profile.set_sub_permissions(request.POST.getlist('permissions'))
        sub_profile.save(update_fields=['real_name', 'permissions'])
        messages.success(request, '子账号已更新')
        return redirect('customer_subaccount_list')
    checked = [
        code for code, enabled in (sub_profile.permissions or {}).items() if enabled
    ]
    return render(request, 'customer/subaccount_form.html', {
        'sub_profile': sub_profile,
        'title': '编辑子账号',
        'permission_choices': CustomerProfile.SUB_PERMISSION_CHOICES,
        'checked_permissions': checked,
    })

# ==================== 对账单管理 ====================

@login_required
@customer_required
def customer_statements(request):
    """客户：我的对账单列表"""
    profile = request.user.get_effective_customer_profile()
    status_filter = request.GET.get('status')
    statements = Statement.objects.filter(customer=request.user, merchant=profile.merchant)
    if status_filter:
        statements = statements.filter(status=status_filter)
    statements = statements.order_by('-created_at')
    return render(request, 'customer/statement_list.html', {
        'statements': statements,
        'status_choices': Statement.STATUS_CHOICES,
        'status_filter': status_filter,
    })


@login_required
@customer_required
def customer_statement_detail(request, statement_id):
    """客户：对账单详情"""
    profile = request.user.get_effective_customer_profile()
    statement = get_object_or_404(Statement, pk=statement_id, customer=request.user, merchant=profile.merchant)
    return render(request, 'customer/statement_detail.html', {
        'statement': statement,
        'orders': statement.orders.all().order_by('created_at'),
    })


@login_required
@customer_required
def customer_statement_confirm(request, statement_id):
    """客户：确认对账单"""
    profile = request.user.get_effective_customer_profile()
    statement = get_object_or_404(Statement, pk=statement_id, customer=request.user, merchant=profile.merchant)
    if statement.status != 'pending':
        messages.error(request, '该对账单当前状态不支持确认操作')
        return redirect('customer_statement_detail', statement_id=statement.id)
    if request.method == 'POST':
        statement.status = 'confirmed'
        statement.confirmed_at = timezone.now()
        statement.save()
        messages.success(request, f'对账单 {statement.sn} 已确认，请按账单金额安排付款')
    return redirect('customer_statement_detail', statement_id=statement.id)


@login_required
@customer_required
def customer_statement_mark_paid(request, statement_id):
    """客户：标记已付款（线下转账后通知商户）"""
    profile = request.user.get_effective_customer_profile()
    statement = get_object_or_404(Statement, pk=statement_id, customer=request.user, merchant=profile.merchant)
    if statement.status not in ('pending', 'confirmed'):
        messages.error(request, '该对账单当前状态不支持标记付款')
        return redirect('customer_statement_detail', statement_id=statement.id)
    if request.method == 'POST':
        statement.status = 'paid'
        statement.paid_at = timezone.now()
        statement.remark = request.POST.get('remark', statement.remark)
        statement.save()
        messages.success(request, f'已通知商户对账单 {statement.sn} 已付款，请等待商户确认')
    return redirect('customer_statement_detail', statement_id=statement.id)


@login_required
@customer_required
def customer_statement_export(request, statement_id):
    """客户：导出对账单Excel"""
    profile = request.user.get_effective_customer_profile()
    statement = get_object_or_404(Statement, pk=statement_id, customer=request.user, merchant=profile.merchant)
    # 复用商户端的Excel生成函数
    from apps.merchant_platform.views import _build_statement_excel
    output = _build_statement_excel(statement)
    response = HttpResponse(
        output.read(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    filename = f"对账单_{statement.sn}_{statement.customer.phone}.xlsx"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@login_required
@customer_required
def download_customer_preview(request, order_id, item_id):
    """客户安全查看/下载订单项预览图（兼容 OSS）"""
    from django.http import Http404
    from utils.order_preview import stream_customer_item_preview

    order = get_object_or_404(Order, id=order_id, customer=request.user)
    item = get_object_or_404(OrderItem, id=item_id, order=order)

    data, content_type = stream_customer_item_preview(item, dpi=150)
    if not data:
        raise Http404('预览图不存在')

    response = HttpResponse(data, content_type=content_type)
    response['Cache-Control'] = 'private, max-age=3600'
    return response


@login_required
@customer_required
def download_customer_file(request, order_id, item_id):
    """
    客户安全下载自己的订单文件
    """
    order = get_object_or_404(Order, id=order_id, customer=request.user)
    item = get_object_or_404(OrderItem, id=item_id, order=order)

    if not item.file:
        messages.error(request, '该订单没有上传文件')
        return redirect('order_detail', order_id=order.id)

    try:
        with item.file.open('rb') as f:
            response = HttpResponse(f.read(), content_type='application/octet-stream')
            from urllib.parse import quote
            filename = item.original_file_name or os.path.basename(item.file.name)
            response['Content-Disposition'] = f"attachment; filename*=UTF-8''{quote(filename)}"
            return response
    except Exception:
        messages.error(request, '文件不存在或已被删除')
        return redirect('order_detail', order_id=order.id)


@login_required
def complaint_create(request, order_id):
    """
    创建投诉
    所有已提交订单均可投诉
    """
    if request.user.user_type != 'customer':
        messages.error(request, '无权访问')
        return redirect('login')

    order = get_object_or_404(Order, id=order_id, customer=request.user, is_submitted=True)

    # 检查是否已投诉
    if order.complaints.exists():
        messages.info(request, '您已提交投诉，请查看投诉详情')
        return redirect('complaint_detail', complaint_id=order.complaints.first().id)

    if request.method == 'POST':
        description = request.POST.get('description', '').strip()

        if not description:
            messages.error(request, '请填写投诉描述')
            return render(request, 'customer/complaint_form.html', {'order': order})

        # 一次多选上传（最多3张，每张不超过10MB）
        images = list(request.FILES.getlist('images'))
        if len(images) > 3:
            messages.error(request, '最多只能上传3张图片')
            return render(request, 'customer/complaint_form.html', {'order': order})
        for i, img in enumerate(images, start=1):
            if img.size > 10 * 1024 * 1024:
                messages.error(request, f'第{i}张图片超过10MB限制')
                return render(request, 'customer/complaint_form.html', {'order': order})

        # 创建投诉（投诉类型由商户端后续处理时标记）
        complaint = OrderComplaint.objects.create(
            order=order,
            customer=request.user,
            complaint_type='other',
            description=description,
        )

        # 保存图片
        if len(images) >= 1:
            complaint.image1 = images[0]
        if len(images) >= 2:
            complaint.image2 = images[1]
        if len(images) >= 3:
            complaint.image3 = images[2]
        complaint.save()

        messages.success(request, '投诉已提交，商家会尽快处理')
        return redirect('complaint_detail', complaint_id=complaint.id)

    return render(request, 'customer/complaint_form.html', {'order': order})


@login_required
def complaint_detail(request, complaint_id):
    """
    查看投诉详情
    """
    if request.user.user_type != 'customer':
        messages.error(request, '无权访问')
        return redirect('login')

    complaint = get_object_or_404(
        OrderComplaint, id=complaint_id, customer=request.user
    )

    return render(request, 'customer/complaint_detail.html', {
        'complaint': complaint,
        'order': complaint.order,
    })



# ==================== 下单页 PDF 预览/效果 API ====================

@login_required
@customer_required
def api_pdf_red_boxes(request):
    """
    AJAX：获取PDF的红框识别结果（带预览图尺寸）
    用于下单页 Canvas 交互式红框展示
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': '请使用POST请求'})

    file_path = request.POST.get('file_path', '')
    if not file_path:
        return JsonResponse({'success': False, 'error': '缺少文件路径'})

    from utils.file_access import assert_customer_file_path
    ok, err = assert_customer_file_path(request.user, file_path)
    if not ok:
        return JsonResponse({'success': False, 'error': err})

    try:
        from utils.pdf_processor import _get_pdf_local_path, generate_pdf_preview
        from utils.pdf_red_box import smart_extract_boxes_for_order, MAX_RESULT_BOXES

        local_path = _get_pdf_local_path(file_path)
        if not local_path:
            return JsonResponse({'success': False, 'error': '文件读取失败'})

        # 生成预览图（用于 Canvas 背景，存用户目录避免 OSS 跨域）
        preview_path = f"order_files/{request.user.id}/previews/{uuid.uuid4().hex}.png"
        preview_url = None
        img_width, img_height = 0, 0
        try:
            from utils.customer_media_urls import customer_upload_asset_url
            preview_result = generate_pdf_preview(
                local_path, preview_path, dpi=72, black_only=True, return_size=True,
            )
            if preview_result:
                _, img_width, img_height = preview_result
                preview_url = customer_upload_asset_url(request, preview_path)
        except Exception:
            logger.exception('PDF红框预览图生成失败')

        # 获取预览图实际尺寸（generate 已返回则跳过）
        if preview_url and (img_width <= 0 or img_height <= 0):
            try:
                from PIL import Image
                if default_storage.exists(preview_path):
                    with default_storage.open(preview_path) as pf:
                        with Image.open(pf) as im:
                            img_width, img_height = im.size
            except Exception:
                logger.exception('读取预览图尺寸失败')

        # 页面尺寸（点坐标基准）
        doc = fitz.open(local_path)
        page = doc[0]
        page_pt_width = page.rect.width
        page_pt_height = page.rect.height
        doc.close()

        # 与上传流程一致：智能识别框 + 数量
        box_info = smart_extract_boxes_for_order(local_path)
        raw_boxes = (box_info or {}).get('boxes', [])

        # 计算点坐标 -> 预览图像素坐标的转换比例
        px_scale_x = img_width / page_pt_width if page_pt_width > 0 and img_width > 0 else 1
        px_scale_y = img_height / page_pt_height if page_pt_height > 0 and img_height > 0 else px_scale_x

        box_list = []
        for idx, r in enumerate(raw_boxes[:MAX_RESULT_BOXES]):
            length_mm = round(max(r['length_mm'], r['width_mm']), 2)
            width_mm = round(min(r['length_mm'], r['width_mm']), 2)
            box_list.append({
                'id': idx,
                # 返回基于预览图像素的坐标，前端 Canvas 可直接使用
                'x': round(r['x'] * px_scale_x, 2),
                'y': round(r['y'] * px_scale_y, 2),
                'width': round(r['width'] * px_scale_x, 2),
                'height': round(r['height'] * px_scale_y, 2),
                # 保留原始 PDF 点坐标，供后端生产流程使用
                'pt_x': r['x'],
                'pt_y': r['y'],
                'pt_width': r['width'],
                'pt_height': r['height'],
                'area': round(r.get('width', 0) * r.get('height', 0) * px_scale_x * px_scale_y, 2),
                'length_mm': length_mm,
                'width_mm': width_mm,
                'quantity': max(int(r.get('quantity') or 1), 1),
            })

        # 清理临时文件
        if local_path != os.path.join(settings.MEDIA_ROOT, file_path):
            try:
                os.unlink(local_path)
            except Exception:
                logger.warning('清理临时PDF文件失败', exc_info=True)

        return JsonResponse({
            'success': True,
            'file_path': file_path,
            'preview_url': preview_url,
            'image_width': img_width,
            'image_height': img_height,
            'boxes': box_list,
            'box_count': len(box_list),
        })
    except Exception:
        logger.exception('PDF红框识别处理失败')
        return JsonResponse({'success': False, 'error': '文件处理失败，请稍后重试或联系客服'})


@login_required
@customer_required
def api_preview_effect(request):
    """
    AJAX：根据产品类型生成版类效果图
    参数：file_path, product_name, effect_type(可选)
    effect_type 直接传入效果函数 key，如 'gold_flat', 'emboss_deboss' 等
    支持 PDF 文件和图片文件（PNG/JPG 等）
    【修复】针对 runserver + SQLite 测试环境优化：降低DPI、限制并发、快速返回
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': '请使用POST请求'})

    file_path = request.POST.get('file_path', '')
    product_name = request.POST.get('product_name', '')
    effect_type = request.POST.get('effect_type', '')
    emboss_direction = request.POST.get('emboss_direction', 'up')
    emboss_strength = float(request.POST.get('emboss_strength', '1.5'))
    is_image = request.POST.get('is_image', '0') == '1'

    if not file_path:
        return JsonResponse({'success': False, 'error': '缺少文件路径'})
    if not product_name:
        return JsonResponse({'success': False, 'error': '缺少产品类型'})

    from utils.file_access import assert_customer_file_path
    ok, err = assert_customer_file_path(request.user, file_path)
    if not ok:
        return JsonResponse({'success': False, 'error': err})

    try:
        from PIL import Image
        from utils.plate_preview_effects import apply_plate_effect, get_effect_name, get_effect_type

        # 解析 effect_type
        if effect_type:
            actual_effect_type = effect_type
        else:
            actual_effect_type = get_effect_type(product_name)

        output_filename = f"customer_previews/{uuid.uuid4().hex}.png"
        output_path = os.path.join(settings.MEDIA_ROOT, output_filename)
        os.makedirs(os.path.dirname(output_path), exist_ok=True)

        img = None
        temp_file_to_clean = None

        if is_image or file_path.lower().endswith(('.png', '.jpg', '.jpeg', '.bmp', '.gif', '.tiff')):
            from utils.pdf_processor import _get_pdf_local_path
            local_img_path = _get_pdf_local_path(file_path)
            if not local_img_path:
                return JsonResponse({'success': False, 'error': '图片文件不存在或无法读取'})
            img = Image.open(local_img_path).convert('RGB')
            if local_img_path != file_path and not local_img_path.startswith(str(settings.MEDIA_ROOT)):
                temp_file_to_clean = local_img_path
        else:
            import fitz
            from utils.pdf_processor import _get_pdf_local_path
            pdf_path = _get_pdf_local_path(file_path)
            if not pdf_path:
                return JsonResponse({'success': False, 'error': 'PDF文件不存在或无法读取'})

            doc = fitz.open(pdf_path)
            if len(doc) == 0:
                doc.close()
                return JsonResponse({'success': False, 'error': 'PDF为空'})

            from utils.plate_preview_effects import remove_red_boxes_from_pdf
            remove_red_boxes_from_pdf(doc)

            page = doc[0]
            zoom = 72 / 72
            mat = fitz.Matrix(zoom, zoom)
            pix = page.get_pixmap(matrix=mat)
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            doc.close()

            if pdf_path != file_path and not pdf_path.startswith(str(settings.MEDIA_ROOT)):
                temp_file_to_clean = pdf_path

        max_size = 1200
        if img.width > max_size or img.height > max_size:
            img.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)

        result = apply_plate_effect(img, actual_effect_type,
                                    emboss_direction=emboss_direction,
                                    emboss_strength=emboss_strength)

        result.save(output_path, "PNG")
        
        if temp_file_to_clean:
            try:
                os.unlink(temp_file_to_clean)
            except Exception:
                logger.warning('效果预览清理临时文件失败', exc_info=True)

        effect_name = get_effect_name(product_name, effect_type or None)

        effect_url = settings.MEDIA_URL + output_filename
        return JsonResponse({
            'success': True,
            'effect_url': effect_url,
            'effect_type': actual_effect_type,
            'effect_name': effect_name,
        })
    except Exception:
        logger.exception('版类效果预览处理失败')
        return JsonResponse({'success': False, 'error': '效果预览生成失败，请稍后重试'})


@login_required
@customer_required
def api_preview_3d(request):
    """
    AJAX：生成 Three.js 3D 预览所需的贴图
    参数：file_path, product_name, effect_type(可选), is_image(可选)
    返回：color_url, displacement_url, normal_url, width, height
    支持 PDF 文件和图片文件（PNG/JPG 等）
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': '请使用POST请求'})

    file_path = request.POST.get('file_path', '')
    product_name = request.POST.get('product_name', '')
    effect_type = request.POST.get('effect_type', '')
    emboss_direction = request.POST.get('emboss_direction', 'up')
    emboss_strength = float(request.POST.get('emboss_strength', '1.5'))
    is_image = request.POST.get('is_image', '0') == '1'

    if not file_path:
        return JsonResponse({'success': False, 'error': '缺少文件路径'})
    if not product_name:
        return JsonResponse({'success': False, 'error': '缺少产品类型'})

    from utils.file_access import assert_customer_file_path
    ok, err = assert_customer_file_path(request.user, file_path)
    if not ok:
        return JsonResponse({'success': False, 'error': err})

    try:
        from utils.plate_preview_effects import generate_3d_preview_maps

        maps = generate_3d_preview_maps(
            file_path,
            'customer_previews',
            product_name,
            effect_type or None,
            dpi=72,
            emboss_direction=emboss_direction,
            emboss_strength=emboss_strength,
            is_image=is_image
        )

        if not maps:
            return JsonResponse({'success': False, 'error': '3D贴图生成失败'})

        return JsonResponse({
            'success': True,
            'color_url': maps['color_url'],
            'displacement_url': maps['displacement_url'],
            'normal_url': maps['normal_url'],
            'width': maps['width'],
            'height': maps['height'],
        })
    except Exception:
        logger.exception('3D预览贴图生成失败')
        return JsonResponse({'success': False, 'error': '3D预览生成失败，请稍后重试'})



@login_required
@customer_required
def api_delivery_fee_estimate(request):
    """
    AJAX接口：根据地址ID计算预估运费
    参数：address_id, item_count(可选，默认1)
    返回：factory, rate_name, delivery_fee, note
    """
    if request.method != 'POST':
        return JsonResponse({'error': '仅支持POST请求'}, status=405)

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        data = request.POST

    address_id = data.get('address_id')
    spec_groups = data.get('spec_groups') or []
    try:
        item_count = int(data.get('item_count', 1))
    except (TypeError, ValueError):
        item_count = 1
    item_count = max(1, min(item_count, 999))

    if not address_id:
        return JsonResponse({'error': '请选择收货地址'}, status=400)

    try:
        address = Address.objects.get(pk=address_id, user=request.user)
    except Address.DoesNotExist:
        return JsonResponse({'error': '地址不存在'}, status=404)

    order_items = spec_groups if spec_groups else ([{}] * item_count)
    resolved_province = resolve_address_province(address)
    result = estimate_order_delivery_fee(
        order_items=order_items,
        customer_province=address.province,
        customer_city=address.city or '',
        address=address,
    )

    extra_kg = max(0, int(result['chargeable_weight_kg']) - 1)
    weight_note = f"预估实重约{result['weight_kg']}kg，计费{int(result['chargeable_weight_kg'])}kg"
    if extra_kg > 0:
        weight_note += f"（首重¥{result['first_kg']}+续重{extra_kg}kg×¥{result['extra_kg']}/kg）"
    else:
        weight_note += f"（首重¥{result['first_kg']}）"

    return JsonResponse({
        'success': True,
        'factory': result['factory_name'],
        'factory_code': result['factory'],
        'rate_name': result['rate_name'],
        'rate_code': result['rate_code'],
        'delivery_fee': float(result['estimated_fee']),
        'delivery_fee_str': f"¥{result['estimated_fee']}",
        'note': result['note'],
        'weight_estimate': result['weight_kg'],
        'chargeable_weight_kg': result['chargeable_weight_kg'],
        'weight_note': weight_note,
        '首重费用': float(result['first_kg_fee']),
        '续重费用': float(result['extra_kg_fee']),
        'customer_province': address.province,
        'customer_city': address.city or '',
        'customer_district': address.district or '',
        'resolved_province': resolved_province,
        'api_version': PLACE_ORDER_UI_VERSION,
    })


@login_required
@customer_required
def api_tracking_query(request, order_id):
    """
    AJAX接口：查询订单物流轨迹
    支持GET（带缓存）和POST（强制刷新）
    """
    order = get_object_or_404(
        Order.objects.select_related('delivery_address'),
        pk=order_id, customer=request.user, is_submitted=True,
    )
    
    if not order.tracking_number:
        return JsonResponse({
            'success': False,
            'message': '该订单暂无物流单号',
            'data': None
        })
    
    from utils.kuaidi100 import query_order_tracking, format_tracking_data
    
    try:
        result = query_order_tracking(order, force_refresh=(request.method == 'POST'))
        if result['success']:
            tracking_data = format_tracking_data(result['data'])
            # 更新缓存
            order.update_tracking_cache(tracking_data)
            return JsonResponse({
                'success': True,
                'message': '查询成功',
                'data': {
                    'company': tracking_data['company'],
                    'tracking_number': tracking_data['tracking_number'],
                    'state': tracking_data['state'],
                    'state_label': tracking_data['state_label'],
                    'is_signed': tracking_data['is_signed'],
                    'tracks': tracking_data['tracks'],
                }
            })
        else:
            return JsonResponse({
                'success': False,
                'message': result.get('message', '查询失败'),
                'data': None
            })
    except Exception as e:
        logger.exception("物流查询失败 order=%s", order_id)
        return JsonResponse({
            'success': False,
            'message': f'查询异常: {str(e)}',
            'data': None
        })


@login_required
@customer_required
def scan_fill_address(request, order_id):
    """客户扫码填地址页面"""
    order = get_object_or_404(Order, pk=order_id, customer=request.user, is_submitted=True)
    if not order.is_private_address:
        messages.info(request, '该订单不是隐私地址发货，无需扫码填写')
        return redirect('order_detail', order_id=order_id)
    return render(request, 'customer/scan_fill_address.html', {'order': order})


@login_required
@customer_required
@require_POST
def confirm_address_filled(request, order_id):
    """客户确认已填写地址"""
    order = get_object_or_404(Order, pk=order_id, customer=request.user, is_submitted=True)
    if order.is_private_address and order.address_fill_status == 'pending':
        order.address_fill_status = 'filled'
        order.save(update_fields=['address_fill_status'])
        messages.success(request, '已确认填写地址，感谢您的配合！')
    return redirect('order_detail', order_id=order_id)
