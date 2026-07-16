#!/bin/bash
# Debug real customer addresses vs factory routing on production DB.
# Usage: cd /home/magnesium/magnesium_order_platform && bash deploy/debug_address_fee.sh [phone_or_username]
set -e
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
cd "$PROJECT_DIR"
USER_FILTER="${1:-}"

sudo -u magnesium bash -lc "cd '$PROJECT_DIR' && set -a && source .env && set +a && venv/bin/python -c \"
import os, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'magnesium_order_platform.settings')
django.setup()
from apps.accounts.models import Address, User
from utils.delivery_fee import resolve_address_province, estimate_order_delivery_fee

qs = Address.objects.select_related('user').order_by('-is_default', '-id')
if '${USER_FILTER}':
    qs = qs.filter(user__phone__icontains='${USER_FILTER}') | qs.filter(user__username__icontains='${USER_FILTER}')
for addr in qs[:5]:
    resolved = resolve_address_province(addr)
    fee = estimate_order_delivery_fee(
        [{'product_name': 'etching_concave', 'category_key': '\u8150\u8680\u7248', 'thickness': '2.0', 'files': []}],
        addr.province, addr.city or '', address=addr,
    )
    print('---')
    print('user=', addr.user.phone or addr.user.username)
    print('province=', repr(addr.province), 'city=', repr(addr.city), 'district=', repr(addr.district))
    print('resolved=', repr(resolved))
    print('factory=', fee['factory'], fee['factory_name'], 'fee=', fee['estimated_fee'])
\""
