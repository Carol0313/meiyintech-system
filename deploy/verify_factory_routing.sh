#!/bin/bash
# Verify factory routing + deployed git revision on production server.
# Usage: cd /home/magnesium/magnesium_order_platform && bash deploy/verify_factory_routing.sh
set -e
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
cd "$PROJECT_DIR"

echo "=== git HEAD (expect 704321c or newer) ==="
git log -1 --oneline

echo ""
echo "=== factory routing smoke test ==="
sudo -u magnesium bash -lc "cd '$PROJECT_DIR' && set -a && source .env && set +a && venv/bin/python -c \"
from utils.delivery_fee import select_factory, select_factory_for_order, calculate_delivery_fee

# Shanghai etching -> Nantong (NOT Guangzhou)
f = select_factory('\u4e0a\u6d77', '\u95f5\u884c\u533a')
assert f == 'nantong', f
fee = calculate_delivery_fee('\u4e0a\u6d77', '\u95f5\u884c\u533a', product_categories=['\u8150\u8680\u7248'])
assert fee['factory'] == 'nantong', fee['factory']
assert fee['estimated_fee'] <= 20, fee['estimated_fee']
print('Shanghai etching ->', fee['factory_name'], 'fee', fee['estimated_fee'])

# Shanghai carving -> Shanghai factory
f2 = select_factory_for_order('\u4e0a\u6d77', '\u95f5\u884c\u533a', ['\u96d5\u523b\u7248'], [{'product_name': 'carving_flat_convex'}])
assert f2 == 'shanghai', f2
fee2 = calculate_delivery_fee('\u4e0a\u6d77', '\u95f5\u884c\u533a', spec_groups=[{'product_name': 'carving_flat_convex'}])
assert fee2['factory'] == 'shanghai', fee2['factory']
print('Shanghai carving ->', fee2['factory_name'], 'fee', fee2['estimated_fee'])

# Empty province, city contains Shanghai
f3 = select_factory('', '\u4e0a\u6d77\u5e02\u95f5\u884c\u533a')
assert f3 == 'nantong', f3
print('Empty province + Shanghai city -> nantong OK')
\""

echo ""
echo "=== gunicorn service ==="
systemctl is-active magnesium 2>/dev/null || echo "WARN: magnesium not active"

echo ""
echo "=== systemd WorkingDirectory ==="
systemctl show magnesium -p WorkingDirectory --value 2>/dev/null || true
