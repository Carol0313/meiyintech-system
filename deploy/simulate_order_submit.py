# -*- coding: utf-8 -*-
"""Simulate customer order submit for 500 diagnosis."""
import json
import os
import sys
import traceback
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
os.chdir(PROJECT)

env_path = PROJECT / '.env'
if env_path.exists():
    with open(env_path, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                key, value = line.split('=', 1)
                os.environ[key.strip()] = value.strip().strip('"').strip("'")

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'magnesium_order_platform.settings')

import django

django.setup()

from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.sessions.backends.db import SessionStore
from django.test import Client, RequestFactory

from apps.accounts.models import Address
from apps.customer_platform.views import _handle_quick_order_post

User = get_user_model()
u = User.objects.filter(user_type='customer', is_active=True).first()
if not u:
    print('SKIP: no active customer user')
    sys.exit(0)

addr = Address.objects.filter(user=u).first()
spec_groups = [{
    'product_name': 'etching_convex',
    'material': 'magnesium',
    'thickness': '2.0',
    'unit_price': 0.5,
    'files': [{
        'file_path': 'order_files/test/fake.pdf',
        'file_name': 't.pdf',
        'length_mm': 50,
        'width_mm': 50,
        'quantity': 1,
        'boxes': [],
    }],
}]

payload = {
    'spec_groups_data': json.dumps(spec_groups),
    'delivery_type': 'express',
    'address_id': str(addr.id) if addr else '',
    'special_requests': 'diagnose submit test',
}


def _attach_session_messages(request):
    session = SessionStore()
    session.create()
    request.session = session
    request._messages = FallbackStorage(request)


def _is_order_list_redirect(location):
    loc = location or ''
    return '/customer/orders' in loc or 'my_orders' in loc


print('--- [4a] Direct handler call (no middleware) ---')
try:
    factory = RequestFactory()
    request = factory.post('/customer/place-order/', payload)
    request.user = u
    _attach_session_messages(request)
    profile = u.get_effective_customer_profile()
    response = _handle_quick_order_post(request, profile, profile.pricing_tier)
    print('Handler status:', response.status_code)
    loc = response.get('Location', '')
    print('Location:', loc)
    if _is_order_list_redirect(loc):
        print('OK: handler redirect to order list (submit succeeded)')
    else:
        print('NOTE: handler redirect elsewhere, not HTTP 500')
except Exception:
    print('HANDLER FAILED:')
    print(traceback.format_exc())
    sys.exit(1)

print('')
print('--- [4b] Full HTTP Client (HTTPS) ---')
try:
    c = Client(
        HTTP_HOST='www.zhibanhome.com',
        secure=True,
        HTTP_X_FORWARDED_PROTO='https',
    )
    c.force_login(u)
    r = c.post('/customer/place-order/', payload, follow=False)
    print('POST status:', r.status_code)
    loc = r.get('Location', '')
    print('Location:', loc)
    if r.status_code >= 500:
        print(r.content[:2000].decode('utf-8', errors='replace'))
        sys.exit(1)
    if r.status_code in (301, 302, 303) and _is_order_list_redirect(loc):
        print('OK: HTTP redirect to order list (submit succeeded)')
    elif r.status_code == 301:
        print('NOTE: 301 redirect only, see [4a] for submit logic')
    elif r.status_code in (302, 303):
        print('NOTE: redirect elsewhere, not HTTP 500')
except Exception:
    print('HTTP POST FAILED:')
    print(traceback.format_exc())
    sys.exit(1)
