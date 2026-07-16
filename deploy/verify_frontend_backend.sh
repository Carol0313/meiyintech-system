#!/bin/bash
# Prove browser-facing nginx hits the same Django app as on-disk code.
# Usage: cd /home/magnesium/magnesium_order_platform && bash deploy/verify_frontend_backend.sh
set -e
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
cd "$PROJECT_DIR"

GIT_HEAD=$(git rev-parse --short HEAD 2>/dev/null || echo unknown)
UI=$(grep -o 'PLACE_ORDER_UI_VERSION: [^ ]*' templates/customer/place_order.html | head -1 | awk '{print $2}' || echo unknown)

echo "=== On disk ==="
echo "  git HEAD: $GIT_HEAD"
echo "  template: $UI"
echo ""

for HOST in zhibanhome.com www.zhibanhome.com; do
  echo "=== HTTPS $HOST /customer/place-order/api/build-info/ ==="
  BODY=$(curl -sk "https://${HOST}/customer/place-order/api/build-info/" || true)
  echo "$BODY" | python3 -m json.tool 2>/dev/null || echo "$BODY"
  API_GIT=$(echo "$BODY" | python3 -c "import sys,json; print(json.load(sys.stdin).get('git_head',''))" 2>/dev/null || echo "")
  if [ -n "$API_GIT" ] && [ "$API_GIT" = "$GIT_HEAD" ]; then
    echo "  OK: API git_head matches disk"
  elif [ -n "$API_GIT" ]; then
    echo "  MISMATCH: API git_head=$API_GIT disk=$GIT_HEAD (restart magnesium? wrong deploy path?)"
  fi
  echo ""
done

echo "=== Login page (no auth) ==="
for HOST in zhibanhome.com www.zhibanhome.com; do
  CODE=$(curl -sk -o /dev/null -w '%{http_code}' "https://${HOST}/accounts/login/")
  echo "  $HOST login HTTP $CODE"
done

echo ""
echo "If API git_head mismatches or build-info 404/502: wrong nginx root or stale gunicorn."
echo "If API matches but browser shows old JS: hard refresh Ctrl+Shift+R."
