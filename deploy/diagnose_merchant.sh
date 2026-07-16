#!/bin/bash
# Show which merchant the production site will use. Run on server as root/deploy.
set -euo pipefail

PROJECT_DIR="/home/magnesium/magnesium_order_platform"
VENV_PY="$PROJECT_DIR/venv/bin/python"

cd "$PROJECT_DIR"

echo "========== Git version =========="
git log -1 --oneline 2>/dev/null || echo "(no git)"

echo ""
echo "========== Merchant binding (DB) =========="
sudo -u magnesium env DJANGO_DEBUG=False bash -lc "
    cd '$PROJECT_DIR'
    set -a && source .env && set +a
    '$VENV_PY' manage.py shell -c \"
from apps.accounts.models import Merchant, StaffProfile
from django.contrib.auth import get_user_model
User = get_user_model()
for code in ('M9CCACD', 'MA1B2C3'):
    m = Merchant.objects.filter(invite_code=code).first()
    if not m:
        print(f'{code}: NOT FOUND')
        continue
    admin = m.admin_user.phone if m.admin_user else '-'
    print(f'{code} | {m.name} | admin={admin} | customers={m.customers.count()} | orders={m.orders.filter(is_submitted=True).count()}')
u = User.objects.filter(phone='13800138000').first()
if u:
    mm = getattr(u, 'managed_merchant', None)
    print(f'13800138000 managed_merchant: {mm.invite_code if mm else None} ({mm.name if mm else \"-\"})')
from utils.merchant_context import resolve_merchant_for_user
if u:
    r = resolve_merchant_for_user(u)
    print(f'resolve_merchant_for_user(13800138000): {r.invite_code if r else None} ({r.name if r else \"-\"})')
\"
"

echo ""
echo "========== Expected on member page =========="
echo "Invite code should be: M9CCACD (???? real merchant)"
echo "If you still see MA1B2C3: git pull && sudo bash deploy/fix_502_and_merchant.sh"
