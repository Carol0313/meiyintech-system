#!/bin/bash
# Initialize PostgreSQL schema + test accounts (fixes "accounts_user does not exist").
# Usage: cd /home/magnesium/magnesium_order_platform && sudo bash deploy/init_database.sh

set -e
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
ENV_FILE="$PROJECT_DIR/.env"

cd "$PROJECT_DIR"

echo "=== migrate ==="
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source venv/bin/activate
    set -a && source '$ENV_FILE' && set +a
    python manage.py migrate --noinput
    python manage.py check --database default
"

echo "=== test accounts + invite code MA1B2C3 ==="
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source venv/bin/activate
    set -a && source '$ENV_FILE' && set +a
    python manage.py reset_test_accounts
"

echo "=== restart gunicorn ==="
systemctl restart magnesium
sleep 2
systemctl is-active magnesium

echo ""
echo "SUCCESS"
echo "Login:  https://www.zhibanhome.com/login/  (13800138000 / admin123)"
echo "Register: https://www.zhibanhome.com/register/customer/  (invite: MA1B2C3)"
