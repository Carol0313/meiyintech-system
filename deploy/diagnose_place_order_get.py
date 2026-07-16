# -*- coding: utf-8 -*-
"""Diagnose GET /customer/place-order/ for logged-in customers."""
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
from django.test import Client

User = get_user_model()
u = User.objects.filter(user_type='customer', is_active=True, is_approved=True).first()
if not u:
    print('SKIP: no approved customer')
    sys.exit(0)

print('Testing as user:', u.phone or u.username, 'id=', u.pk)
profile = u.get_effective_customer_profile()
print('profile:', profile, 'merchant_id:', getattr(profile, 'merchant_id', None))

for host in ('zhibanhome.com', 'www.zhibanhome.com'):
    c = Client(HTTP_HOST=host, secure=True, HTTP_X_FORWARDED_PROTO='https')
    c.force_login(u)
    try:
        r = c.get('/customer/place-order/')
        print('GET host=%s -> status=%s' % (host, r.status_code))
        if r.status_code >= 500:
            print(r.content[:3000].decode('utf-8', errors='replace'))
            sys.exit(1)
        if r.status_code == 301:
            print('  FAIL: still redirecting - run: sudo bash deploy/enable_bare_domain.sh')
            sys.exit(1)
        if b'20260703-v11' in r.content or b'PLACE_ORDER_UI_VERSION' in r.content:
            print('  OK: place-order HTML served')
        else:
            print('  WARN: no version marker Location:', r.get('Location', ''))
    except Exception:
        print('GET host=%s FAILED:' % host)
        print(traceback.format_exc())
        sys.exit(1)

print('All OK')
