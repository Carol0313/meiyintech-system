"""
公共页面视图
包含：用户协议、隐私政策、免责声明等静态页面
"""

from django.http import JsonResponse
from django.shortcuts import render
from django.views.csrf import csrf_failure as django_csrf_failure


def terms_of_service(request):
    """用户协议页面"""
    return render(request, 'common/terms_of_service.html')


def privacy_policy(request):
    """隐私政策页面"""
    return render(request, 'common/privacy_policy.html')


def disclaimer(request):
    """免责声明页面"""
    return render(request, 'common/disclaimer.html')


def csrf_failure(request, reason=''):
    """AJAX 请求返回 JSON，避免前端把 HTML 403 当成 JSON 解析报错。"""
    is_ajax = (
        request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        or 'application/json' in (request.headers.get('Accept') or '')
    )
    if is_ajax or request.path.startswith('/merchant/batch-upload-plate-files'):
        return JsonResponse(
            {'success': False, 'error': '安全校验失败，请刷新页面后重试'},
            status=403,
        )
    return django_csrf_failure(request, reason=reason)