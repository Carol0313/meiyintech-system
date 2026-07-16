"""
公共页面视图
包含：用户协议、隐私政策、免责声明等静态页面
"""

from django.shortcuts import render


def terms_of_service(request):
    """用户协议页面"""
    return render(request, 'common/terms_of_service.html')


def privacy_policy(request):
    """隐私政策页面"""
    return render(request, 'common/privacy_policy.html')


def disclaimer(request):
    """免责声明页面"""
    return render(request, 'common/disclaimer.html')
