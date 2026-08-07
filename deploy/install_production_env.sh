#!/bin/bash
# Write complete production .env and restart stack
# Usage: cd /home/magnesium/magnesium_order_platform && sudo bash deploy/install_production_env.sh

set -e

PROJECT_DIR="/home/magnesium/magnesium_order_platform"
ENV_FILE="$PROJECT_DIR/.env"
DB_PASS='CHANGE_ME_DB_PASSWORD'

cd "$PROJECT_DIR"

if [ -f "$ENV_FILE" ]; then
    cp "$ENV_FILE" "${ENV_FILE}.bak.$(date +%Y%m%d%H%M%S)"
    echo "[1] backed up old .env"
fi

cat > "$ENV_FILE" << 'ENVEOF'
DJANGO_DEBUG=False
DJANGO_ALLOWED_HOSTS=www.zhibanhome.com,zhibanhome.com,47.100.212.79
DJANGO_SECRET_KEY=CHANGE_ME_GENERATE_NEW_SECRET_KEY
CSRF_TRUSTED_ORIGINS=https://www.zhibanhome.com,https://zhibanhome.com,http://47.100.212.79
DJANGO_USE_HTTPS=true
DJANGO_COOKIE_DOMAIN=.zhibanhome.com
CANONICAL_HOST=
REDIS_URL=redis://127.0.0.1:6379/1

DB_ENGINE=postgresql
DB_NAME=magnesium_order_db
DB_USER=magnesium_user
DB_PASSWORD="CHANGE_ME_DB_PASSWORD"
DB_HOST=127.0.0.1
DB_PORT=5432

OSS_ACCESS_KEY_ID=YOUR_OSS_ACCESS_KEY_ID
OSS_ACCESS_KEY_SECRET=YOUR_OSS_ACCESS_KEY_SECRET
OSS_INTERNAL=true

KUAIDI100_KEY=YOUR_KUAIDI100_KEY
KUAIDI100_CUSTOMER=YOUR_KUAIDI100_CUSTOMER
KUAIDI100_CALLBACK_URL=https://www.zhibanhome.com/webhook/kuaidi100/

SMS_ACCESS_KEY_ID=
SMS_ACCESS_KEY_SECRET=
SMS_SIGN_NAME=
SMS_TEMPLATE_CODE=
ENVEOF

chown magnesium:magnesium "$ENV_FILE"
chmod 640 "$ENV_FILE"
echo "[2] wrote .env"

echo "[3] sync PostgreSQL password"
sudo -u postgres psql -c "ALTER USER magnesium_user WITH PASSWORD '${DB_PASS}';" 2>/dev/null || true

echo "[4] test database"
PGPASSWORD="$DB_PASS" psql -h 127.0.0.1 -U magnesium_user -d magnesium_order_db -c "SELECT 1;" || exit 1

echo "[5] django migrate"
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source venv/bin/activate
    set -a && source '$ENV_FILE' && set +a
    python manage.py migrate --noinput
    python manage.py check --database default
"

echo "[6] update systemd + restart"
chown -R magnesium:magnesium logs/ media/ 2>/dev/null || true
chmod -R u+rwX logs/ 2>/dev/null || true
cp "$PROJECT_DIR/deploy/magnesium.service" "/etc/systemd/system/magnesium.service"
systemctl daemon-reload
systemctl restart magnesium
sleep 3

if ! systemctl is-active magnesium >/dev/null; then
    echo "FAIL: gunicorn not running"
    journalctl -u magnesium -n 30 --no-pager
    exit 1
fi

echo "[7] simulate HTTP (must not be 500)"
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source venv/bin/activate
    python deploy/capture_500_traceback.py
" | tee /tmp/500_check.txt

if grep -q 'GET / -> 500' /tmp/500_check.txt; then
    echo ""
    echo "FAIL: homepage still returns 500. See logs/500_debug.txt"
    cat logs/500_debug.txt 2>/dev/null || true
    exit 1
fi

echo ""
echo "SUCCESS: https://www.zhibanhome.com"
echo "Register: https://www.zhibanhome.com/register/customer/"

echo "[8] nginx www redirect (fix register CSRF)"
if [ -f "$PROJECT_DIR/deploy/fix_nginx_www_redirect.sh" ]; then
    bash "$PROJECT_DIR/deploy/fix_nginx_www_redirect.sh" || echo "WARN: nginx redirect skipped � run deploy/fix_nginx_www_redirect.sh manually"
fi
