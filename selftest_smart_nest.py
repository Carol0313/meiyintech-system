# -*- coding: utf-8 -*-
"""
智能拼版在线版 端到端自测（settings_test：SQLite 内存库 + 本地文件存储）
流程：建商家管理员 → 上传 006 → 轮询识别 → 拼版 → 导出 → 下载校验
用法：venv/Scripts/python.exe selftest_smart_nest.py
"""
import os
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'magnesium_order_platform.settings_test')

import django  # noqa: E402
django.setup()

from django.core.management import call_command  # noqa: E402
from django.test import Client  # noqa: E402

call_command('migrate', run_syncdb=True, verbosity=0)

from apps.accounts.models import User, Merchant  # noqa: E402

u = User.objects.create_user(
    username='sn_admin', password='testpass123',
    user_type='merchant_admin', is_active=True, is_approved=True,
)
Merchant.objects.create(name='自测商家', status='approved',
                        invite_code='TESTSN01', admin_user=u)

c = Client()
c.force_login(u)

API = '/merchant/tools/layout/api/'

# 1) 上传
src = os.path.join(BASE, '..', '测试文件', '测试文件006.pdf')
print('① 上传', src, '%.1f MB' % (os.path.getsize(src) / 1048576))
with open(src, 'rb') as f:
    r = c.post(API + 'upload/', {'file': f})
assert r.status_code == 200, r.status_code
up = r.json()
print('  →', up.get('job_id'), up.get('logs'))
job_id = up['job_id']

# 2) 轮询识别
for _ in range(240):
    time.sleep(0.5)
    j = c.get(API + 'job/%s/' % job_id).json()
    if j.get('done'):
        break
else:
    raise SystemExit('识别超时')
print('② 识别完成：')
for l in j['logs']:
    print('   ', l)
pieces = j['pieces']
assert pieces, '未识别到件'
print('   件数:', len(pieces), [p['piece_id'] for p in pieces])

# 3) 拼版
body = {
    'pieces': [
        {'piece_id': p['piece_id'],
         'w_mm': p.get('tw_mm') or p['w_mm'],
         'h_mm': p.get('th_mm') or p['h_mm'],
         'qty': p['qty'], 'thickness': p['thickness'], 'material': p['material'],
         'group': p['name']}
        for p in pieces
    ],
    'settings': {'edge_mm': 5.0, 'frame_margin_mm': 5.0, 'allow_rotate': True},
}
r = c.post(API + 'nest/', data=__import__('json').dumps(body),
           content_type='application/json')
assert r.status_code == 200, r.status_code
nest = r.json()
for b in nest['boards']:
    print('③ %s 板数 %d 未排 %d' % (b['spec'], b['used_bins'], len(b['unplaced'])))
print('   推荐:', nest['recommendation'])

# 4) 导出
spec = nest['recommendation']['spec']
board = next(b for b in nest['boards'] if b['spec'] == spec)
r = c.post(API + 'export/', data=__import__('json').dumps({
    'board': board,
    'options': {'label': True, 'tighten': True,
                'pieces': [{'piece_id': p['piece_id'], 'thickness': p['thickness'],
                            'note': p.get('note') or ''} for p in pieces]},
}), content_type='application/json')
assert r.status_code == 200, r.status_code
ex = r.json()
print('④ 导出：')
for l in ex['logs']:
    print('   ', l)

# 5) 下载校验
for rel in ex['files']:
    r = c.get(API + 'download/', {'f': rel})
    data = b''.join(r.streaming_content) if hasattr(r, 'streaming_content') else r.content
    print('⑤ 下载 %s → HTTP %d, %d bytes' % (rel, r.status_code, len(data)))
    assert r.status_code == 200 and len(data) > 1000

# 6) 路径穿越防护
r = c.get(API + 'download/', {'f': '../../manage.py'})
assert r.status_code == 404, r.status_code
print('⑥ 路径穿越拦截 OK')

# 7) 落库校验：006 文件名无订单号 → 批次生成、件不关联订单
from apps.orders.models import PlateBatch
batches = ex.get('batches') or []
assert batches, '导出未生成拼版批次'
b = PlateBatch.objects.get(id=batches[0]['id'])
import json as _json
ld = _json.loads(b.layout_data)
assert ld['plate_spec_name'] == '500×1000' and ld['placed_count'] == 4, ld['plate_spec_name']
assert b.production_pdf and b.layout_image, '批次缺生产 PDF 或确认图'
assert os.path.isfile(b.production_pdf.path) and os.path.isfile(b.layout_image.path)
assert b.items.count() == 4 and b.items.filter(order__isnull=True).count() == 4
assert b.items.first().source_filename == '测试文件006.pdf'
print('⑦ 落库 OK：批次 %s（%s），layout_data %d 矩形，确认图/生产PDF已入库'
      % (b.id.hex[:8], b.plate_spec_name, ld['placed_count']))

# 8) SN 自动关联：用「订单号_材质_厚度_阴阳_原名」文件名再传一次
cust = User.objects.create_user(username='sn_cust', password='x', user_type='customer',
                                is_active=True, is_approved=True)
from apps.orders.models import Order, OrderItem
order = Order(customer=cust, merchant=Merchant.objects.get(invite_code='TESTSN01'),
              status='paid')
order.sn = 'TEST-20260814-001'  # 跳过自动编号，直接指定
order.save()
OrderItem.objects.create(order=order, product_name='etching_convex', material='magnesium',
                         thickness='2.0', length_mm=100, width_mm=50, quantity=1,
                         original_file_name='测试006.ai')
sn_name = 'TEST-20260814-001_镁_2.0mm_阴片_测试006.ai.pdf'
from django.core.files.uploadedfile import SimpleUploadedFile
with open(src, 'rb') as f:
    upload_file = SimpleUploadedFile(sn_name, f.read(), content_type='application/pdf')
r = c.post(API + 'upload/', {'file': upload_file})
job2 = r.json()['job_id']
for _ in range(240):
    time.sleep(0.5)
    j = c.get(API + 'job/%s/' % job2).json()
    if j.get('done'):
        break
pieces2 = j['pieces']
assert pieces2, '第二次上传未识别到件'
body2 = {
    'pieces': [{'piece_id': p['piece_id'], 'w_mm': p.get('tw_mm') or p['w_mm'],
                'h_mm': p.get('th_mm') or p['h_mm'], 'qty': p['qty'],
                'thickness': p['thickness'], 'material': p['material'], 'group': p['name']}
               for p in pieces2],
    'settings': {'edge_mm': 5.0, 'frame_margin_mm': 5.0, 'allow_rotate': True},
}
nest2 = c.post(API + 'nest/', data=_json.dumps(body2), content_type='application/json').json()
spec2 = nest2['recommendation']['spec']
board2 = next(x for x in nest2['boards'] if x['spec'] == spec2)
ex2 = c.post(API + 'export/', data=_json.dumps({
    'board': board2,
    'options': {'label': False, 'tighten': True,
                'pieces': [{'piece_id': p['piece_id'], 'thickness': p['thickness'],
                            'material': p['material'], 'note': ''} for p in pieces2]},
}), content_type='application/json').json()
b2 = PlateBatch.objects.get(id=ex2['batches'][0]['id'])
linked = b2.items.filter(order=order).count()
assert linked == b2.items.count() == 4, 'SN 关联失败：%d/4' % linked
assert b2.items.filter(order_item__isnull=False).count() == 4, '订单明细关联失败'
assert _json.loads(b2.layout_data)['rectangles'][0]['order_sn'] == 'TEST-20260814-001'
# OrderItem.plate_batch 回写
oi = OrderItem.objects.get(order=order)
assert str(oi.plate_batch_id) == str(b2.id), 'OrderItem.plate_batch 未回写'
print('⑧ SN 自动关联 OK：4 件全部关联到订单 %s 并回写 OrderItem.plate_batch' % order.sn)

print('\n✅ 端到端自测全部通过')
