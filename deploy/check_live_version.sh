#!/bin/bash
# Quick check: server template version + JS init markers (no auth needed for template on disk).
# Usage: cd /home/magnesium/magnesium_order_platform && bash deploy/check_live_version.sh
set -e
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
cd "$PROJECT_DIR"

echo "=== git ==="
git log -1 --oneline

TPL="templates/customer/place_order.html"
echo ""
echo "=== UI version in template ==="
grep -o 'PLACE_ORDER_UI_VERSION: [^ ]*' "$TPL" | head -1 || echo "MISSING version comment"

echo ""
echo "=== v9 markers ==="
for m in "20260703-v11" "initPlaceOrderPage" "normalizePreviewUrl" "api/build-info"; do
  if grep -q "$m" "$TPL"; then echo "  YES  $m"; else echo "  NO   $m"; fi
done

echo ""
echo "=== delivery_fee.py province resolver ==="
grep -q 'resolve_address_province' utils/delivery_fee.py && echo "  YES  resolve_address_province" || echo "  NO   resolve_address_province"

echo ""
echo "=== magnesium service ==="
systemctl is-active magnesium 2>/dev/null || echo "inactive"

echo ""
echo "If browser still shows v8 or Guangzhou/22: hard refresh (Ctrl+Shift+R) or clear cache."
