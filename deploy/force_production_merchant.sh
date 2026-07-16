#!/bin/bash
# One-shot: pull code, fix DB merchant binding, restart Gunicorn.
# Run on server: sudo bash deploy/force_production_merchant.sh
set -euo pipefail

PROJECT_DIR="/home/magnesium/magnesium_order_platform"
VENV_PY="$PROJECT_DIR/venv/bin/python"

cd "$PROJECT_DIR"

echo "========== 1/4 Pull latest code =========="
sudo -u deploy git pull origin master || true
echo "Git: $(git log -1 --oneline 2>/dev/null || echo unknown)"

echo ""
echo "========== 2/4 Fix merchant binding in DB =========="
sudo -u magnesium env DJANGO_DEBUG=False bash -lc "
    cd '$PROJECT_DIR'
    set -a && source .env && set +a
    '$VENV_PY' manage.py fix_production_merchant_admin
"

echo ""
echo "========== 3/4 Restart Gunicorn =========="
systemctl restart magnesium
sleep 3
systemctl is-active magnesium || { journalctl -u magnesium -n 30 --no-pager; exit 1; }

echo ""
echo "========== 4/4 Verify =========="
sudo -u magnesium env DJANGO_DEBUG=False bash -lc "
    cd '$PROJECT_DIR'
    set -a && source .env && set +a
    '$VENV_PY' manage.py shell -c \"
from django.contrib.auth import get_user_model
from utils.merchant_context import resolve_merchant_for_user
User = get_user_model()
u = User.objects.filter(phone='13800138000').first()
if u:
    m = resolve_merchant_for_user(u)
    print('resolve ->', m.invite_code if m else None, m.name if m else '-', 'customers=', m.customers.count() if m else 0)
else:
    print('13800138000 not found')
\"
"

echo ""
echo "SUCCESS"
echo "Now: logout -> login 13800138000 -> open https://www.zhibanhome.com/merchant/members/"
echo "Must see invite M9CCACD and line: ?????13800138000 | ???..."
