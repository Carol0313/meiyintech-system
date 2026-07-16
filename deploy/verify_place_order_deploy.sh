#!/bin/bash
# Verify place-order page template is deployed (box pricing + depth UI).
# Usage: cd /home/magnesium/magnesium_order_platform && bash deploy/verify_place_order_deploy.sh
set -e
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
cd "$PROJECT_DIR"

echo "=== git HEAD ==="
git log -1 --oneline

echo ""
echo "=== template markers (must all be YES) ==="
TPL="templates/customer/place_order.html"
for marker in \
  "PLACE_ORDER_UI_VERSION: 20260703-v11" \
  "normalizePreviewUrl" \
  "initPlaceOrderPage" \
  "order-price-breakdown" \
  "order-price-group-subtotal" \
  "isEtchingCategoryKey" \
  "groupDepthSection" \
  "ETCHING_CATEGORY_KEYS"
do
  if grep -q "$marker" "$TPL"; then
    echo "  YES  $marker"
  else
    echo "  NO   $marker  <-- MISSING, run: git pull origin master"
  fi
done

echo ""
echo "=== depth_standards.py (no corruption) ==="
venv/bin/python -c "
from utils.depth_standards import DEPTH_BY_THICKNESS
assert '1.5' in DEPTH_BY_THICKNESS
v = DEPTH_BY_THICKNESS['1.5']
assert '0.6' in v and '0.8' in v, repr(v)
print('OK', v)
"

echo ""
echo "=== live HTML (login page skipped; place-order needs auth) ==="
CODE=$(curl -sk -o /tmp/po_check.html -w '%{http_code}' \
  -H 'Host: www.zhibanhome.com' -H 'X-Forwarded-Proto: https' \
  'http://127.0.0.1:8000/customer/place-order/' || true)
echo "HTTP $CODE (302 to login is OK)"
if [ -f /tmp/po_check.html ]; then
  if grep -q 'PLACE_ORDER_UI_VERSION' /tmp/po_check.html; then
    grep -o 'PLACE_ORDER_UI_VERSION:[^ ]*' /tmp/po_check.html | head -1
  else
    echo "WARN: version comment not in response (need logged-in session or check template on disk above)"
  fi
fi

echo ""
echo "=== gunicorn ==="
systemctl is-active magnesium 2>/dev/null || echo "magnesium service not active"
