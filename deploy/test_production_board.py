#!/usr/bin/env python3
"""Diagnose production board 500. Run: python deploy/test_production_board.py"""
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

from django.test import Client, RequestFactory
from django.contrib.auth import get_user_model
from apps.accounts.models import Merchant
from apps.merchant_platform.views import factory_production_board

User = get_user_model()

print('=== Template check ===')
try:
    from django.template.loader import get_template
    get_template('merchant/factory_production_board.html')
    get_template('merchant/partials/board_order_card_header.html')
    get_template('merchant/partials/board_order_product.html')
    print('templates: OK')
except Exception as e:
    print('templates FAIL:', e)
    traceback.print_exc()

print('\n=== View render test ===')
merchant = Merchant.objects.filter(status='approved').first()
user = User.objects.filter(user_type='merchant_admin').first()
if not user:
    user = User.objects.filter(user_type__in=('merchant_admin', 'merchant_staff')).first()
if not user:
    print('No merchant user found')
    sys.exit(1)

factory = RequestFactory()
request = factory.get('/merchant/production-board/', HTTP_HOST='www.zhibanhome.com')
request.user = user

try:
    response = factory_production_board(request)
    print(f'view status: {response.status_code}')
except Exception:
    print('view FAILED:')
    traceback.print_exc()

print('\n=== Client GET ===')
c = Client(HTTP_HOST='www.zhibanhome.com')
c.force_login(user)
try:
    r = c.get('/merchant/production-board/')
    print(f'GET status: {r.status_code}')
    if r.status_code >= 500:
        print(r.content[:2000].decode('utf-8', errors='replace'))
except Exception:
    traceback.print_exc()
