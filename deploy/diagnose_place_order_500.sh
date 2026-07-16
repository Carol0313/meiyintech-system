#!/bin/bash
# Diagnose place-order 500 errors on server.
# Usage: cd /home/magnesium/magnesium_order_platform && bash deploy/diagnose_place_order_500.sh
set -e
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
cd "$PROJECT_DIR"

echo "=== [1] Python syntax ==="
venv/bin/python -m py_compile \
  utils/delivery_fee.py \
  utils/order_factory.py \
  utils/order_spec_catalog.py \
  utils/depth_standards.py \
  apps/customer_platform/views.py \
  apps/orders/models.py && echo OK

echo ""
echo "=== [1b] Import order_spec_catalog ==="
sudo -u magnesium bash -lc "cd '$PROJECT_DIR' && set -a && source .env && set +a && venv/bin/python -c \"
from utils.order_spec_catalog import build_order_spec_data
print('import OK')
\""

echo ""
echo "=== [2] Import delivery_fee ==="
sudo -u magnesium bash -lc "cd '$PROJECT_DIR' && set -a && source .env && set +a && venv/bin/python -c \"
from utils.delivery_fee import estimate_order_delivery_fee
r = estimate_order_delivery_fee(
    [{'product_name': 'carving_flat_gold', 'files': [{'boxes': [{'length_mm': 50, 'width_mm': 50, 'quantity': 2}]}]}],
    '\u4e0a\u6d77', '\u95f5\u884c\u533a')
print('factory=', r['factory'], 'fee=', r['estimated_fee'])
\""

echo ""
echo "=== [3] Django Client place-order (302/403 expected without login) ==="
sudo -u magnesium bash -lc "cd '$PROJECT_DIR' && set -a && source .env && set +a && venv/bin/python -c \"
import os, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'magnesium_order_platform.settings')
django.setup()
from django.test import Client
c = Client(HTTP_HOST='www.zhibanhome.com', secure=True)
r = c.get('/customer/place-order/')
print('GET /customer/place-order/ ->', r.status_code)
if r.status_code >= 500:
    print(r.content[:1200].decode('utf-8', errors='replace'))
\""

echo ""
echo "=== [5] Order submit hardening markers ==="
grep -q '_safe_order_quantity' apps/customer_platform/views.py && echo "  YES  _safe_order_quantity" || echo "  NO   _safe_order_quantity"
grep -q '_parse_thickness_decimal' apps/orders/models.py && echo "  YES  _parse_thickness_decimal" || echo "  NO   _parse_thickness_decimal"

echo ""
echo "=== [6] Recent gunicorn errors ==="
tail -30 logs/gunicorn/magnesium_error.log 2>/dev/null || tail -30 /var/log/gunicorn/magnesium_error.log 2>/dev/null || echo "(no log)"
