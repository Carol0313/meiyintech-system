"""
快递100推送回调处理视图
文档：https://api.kuaidi100.com/document/5f0ff4a29777d50d94e1026a.html
"""
import json
import logging

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.orders.models import Order
from utils.kuaidi100 import verify_callback_sign, format_tracking_data

logger = logging.getLogger(__name__)


def _reject(message, code='500'):
    return JsonResponse({'result': 'false', 'returnCode': code, 'message': message})


@csrf_exempt
@require_POST
def kuaidi100_callback(request):
    """
    快递100物流推送回调接口。
    必须使用 form 字段 param + sign，并验证签名后才会更新订单。
    """
    try:
        param = request.POST.get('param', '')
        sign = request.POST.get('sign', '')

        if not param or not sign:
            logger.warning('快递100回调缺少 param 或 sign')
            return _reject('缺少 param 或 sign')

        if not verify_callback_sign(param, sign):
            logger.warning('快递100回调签名无效')
            return _reject('签名无效', '401')

        try:
            data = json.loads(param)
        except json.JSONDecodeError:
            logger.warning('快递100回调 param 不是合法 JSON')
            return _reject('param 格式错误')

        tracking_number = data.get('nu', '')
        if not tracking_number:
            logger.warning('快递100回调缺少单号')
            return _reject('缺少单号')

        orders = Order.objects.filter(tracking_number=tracking_number)
        if not orders.exists():
            logger.warning('快递100回调未找到订单: %s', tracking_number)
            return _reject('未找到订单')

        tracking_data = format_tracking_data(data)

        for order in orders:
            order.update_tracking_cache(tracking_data)
            logger.info(
                '更新订单物流缓存: order=%s state=%s',
                order.id,
                tracking_data.get('state') if tracking_data else None,
            )
            if tracking_data and tracking_data.get('is_signed') and order.status == 'shipped':
                logger.info('订单已签收: order=%s', order.id)

        return JsonResponse({'result': 'true', 'returnCode': '200', 'message': '成功'})

    except Exception as exc:
        logger.exception('快递100回调处理异常')
        return _reject(f'处理异常: {exc}')
