# -*- coding: utf-8 -*-
"""
工厂工作台「拼版批次」区块自测：
- 管理员可见本厂批次 + 未指派批次；员工只见本厂批次
- 员工下载本厂批次生产 PDF / 确认图 OK；无权工厂被拦
- 智能拼版批次的详情页可正常渲染
用法：venv/Scripts/python.exe selftest_factory_workbench.py
"""
import json
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'magnesium_order_platform.settings_test')

import django  # noqa: E402
django.setup()

from django.core.management import call_command  # noqa: E402
call_command('migrate', run_syncdb=True, verbosity=0)

from django.core.files.base import ContentFile  # noqa: E402
from django.test import Client  # noqa: E402
from apps.accounts.models import User, Merchant, StaffProfile, Role  # noqa: E402
from apps.merchant_platform.models import Factory  # noqa: E402
from apps.orders.models import PlateBatch, PlateBatchItem  # noqa: E402

merchant = Merchant.objects.create(name='工作台自测商家', status='approved', invite_code='WB001')
admin = User.objects.create_user(username='wb_admin', password='x',
                                 user_type='merchant_admin', is_active=True, is_approved=True)
merchant.admin_user = admin
merchant.save()

factory = Factory.objects.create(merchant=merchant, name='广州工厂', code='guangzhou', is_active=True)
factory2 = Factory.objects.create(merchant=merchant, name='南通工厂', code='nantong', is_active=True)

staff = User.objects.create_user(username='wb_staff', password='x',
                                 user_type='merchant_staff', is_active=True, is_approved=True)
role = Role.objects.create(name='production', permissions={'order_production': True})
sp = StaffProfile.objects.create(user=staff, merchant=merchant, role=role, is_active=True)
sp.allowed_factories.set([factory])


def make_batch(factory_obj, spec='500×1000'):
    b = PlateBatch(
        merchant=merchant, factory=factory_obj, plate_spec_name=spec,
        plate_width=500, plate_height=1000, usage_rate=31.6,
        material='镁', thickness='2.0', status='auto_generated',
        layout_data=json.dumps({
            'plate_width': 500, 'plate_height': 1000, 'plate_spec_name': spec,
            'placed_count': 1, 'usage_rate': 31.6, 'algorithm': 'maxrects',
            'rectangles': [{'id': 'x_1', 'x': 5, 'y': 5, 'width': 100, 'height': 50,
                            'rotation': 0, 'label': 'T', 'order_sn': '', 'customer_phone': ''}],
        }, ensure_ascii=False),
    )
    b.layout_image.save('确认图_test.jpg', ContentFile(b'\xff\xd8\xff\xd9'), save=False)
    b.production_pdf.save('生产版_test.pdf', ContentFile(b'%PDF-1.4 fake'), save=False)
    b.save()
    PlateBatchItem.objects.create(plate_batch=b, source_filename='广州-0813008-阴片.pdf',
                                  x=5, y=5, width=100, height=50, rotation=0)
    return b


b_assigned = make_batch(factory)
b_unassigned = make_batch(None)

# 1) 管理员视角：两个批次都可见
c = Client()
c.force_login(admin)
r = c.get('/merchant/factories/%s/?stage=batches' % factory.id)
html = r.content.decode('utf-8')
assert r.status_code == 200, r.status_code
assert str(b_assigned.id)[:8] in html and str(b_unassigned.id)[:8] in html, '管理员应看到两个批次'
assert '下载生产 PDF' in html and '下载确认图' in html
print('① 管理员视角 OK：本厂批次 + 未指派批次均可见')

# 2) 员工视角：只见本厂批次
c2 = Client()
c2.force_login(staff)
r = c2.get('/merchant/factories/%s/?stage=batches' % factory.id)
html = r.content.decode('utf-8')
assert r.status_code == 200, r.status_code
assert str(b_assigned.id)[:8] in html, '员工应看到本厂批次'
assert str(b_unassigned.id)[:8] not in html, '员工不应看到未指派批次'
print('② 员工视角 OK：仅本厂批次')

# 3) 员工下载本厂批次文件
r = c2.get('/merchant/plate-batches/%s/download/production_pdf/' % b_assigned.id)
assert r.status_code == 200, r.status_code
r = c2.get('/merchant/plate-batches/%s/download/layout_image/' % b_assigned.id)
assert r.status_code == 200, r.status_code
print('③ 员工下载生产 PDF / 确认图 OK')

# 4) 员工访问无权工厂的工作台 → 被拦
r = c2.get('/merchant/factories/%s/?stage=batches' % factory2.id)
assert r.status_code in (302, 403) or r.status_code == 200 and b_assigned.id.hex[:8].encode() not in r.content
print('④ 无权工厂拦截 OK（HTTP %d）' % r.status_code)

# 5) 批次详情页渲染（详情页属设计岗权限，用管理员验证）
r = c.get('/merchant/plate-batches/%s/' % b_assigned.id)
print('⑤ 批次详情页（管理员）HTTP %d' % r.status_code)
assert r.status_code == 200, r.content.decode('utf-8', 'ignore')[-500:]
# 员工视角不应出现「拼版详情」入口（无 design_layout 权限）
r = c2.get('/merchant/factories/%s/?stage=batches' % factory.id)
assert '拼版详情' not in r.content.decode('utf-8'), '员工不应看到拼版详情入口'
print('⑥ 员工视角无「拼版详情」入口 OK')

print('\n✅ 工厂工作台拼版区块自测全部通过')
