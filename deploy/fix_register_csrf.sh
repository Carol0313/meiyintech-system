#!/bin/bash
# Fix registration CSRF 403: env + code + nginx www redirect
# Usage: cd /home/magnesium/magnesium_order_platform && sudo bash deploy/fix_register_csrf.sh

set -e
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
ENV_FILE="$PROJECT_DIR/.env"

cd "$PROJECT_DIR"

set_kv() {
    local key="$1"
    local value="$2"
    if grep -q "^${key}=" "$ENV_FILE" 2>/dev/null; then
        sed -i "s|^${key}=.*|${key}=${value}|" "$ENV_FILE"
    else
        echo "${key}=${value}" >> "$ENV_FILE"
    fi
}

echo "=== [1/4] Update .env CSRF / canonical host ==="
touch "$ENV_FILE"
set_kv CSRF_TRUSTED_ORIGINS 'https://www.zhibanhome.com,https://zhibanhome.com,http://47.100.212.79'
set_kv DJANGO_USE_HTTPS 'true'
set_kv DJANGO_COOKIE_DOMAIN '.zhibanhome.com'
set_kv CANONICAL_HOST ''
set_kv DJANGO_ALLOWED_HOSTS 'www.zhibanhome.com,zhibanhome.com,47.100.212.79'

chown magnesium:magnesium "$ENV_FILE"
chmod 640 "$ENV_FILE"

echo "=== [2/4] Pull latest code ==="
sudo -u deploy git -C "$PROJECT_DIR" pull origin master 2>/dev/null || git pull origin master

echo "=== [3/4] Nginx: zhibanhome.com -> www ==="
bash "$PROJECT_DIR/deploy/fix_nginx_www_redirect.sh"

echo "=== [4/4] Restart Gunicorn ==="
systemctl restart magnesium
sleep 2

if ! systemctl is-active magnesium >/dev/null; then
    echo "FAIL: gunicorn not running"
    journalctl -u magnesium -n 20 --no-pager
    exit 1
fi

echo "=== Health check ==="
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source venv/bin/activate
    python deploy/capture_500_traceback.py
" | tee /tmp/register_health.txt

if grep -E 'GET /login/ -> 500|GET /register/customer/ -> 500|FATAL:' /tmp/register_health.txt; then
    echo ""
    echo "FAIL: pages still return 500. See logs/500_debug.txt and logs/gunicorn/magnesium_error.log"
    tail -30 "$PROJECT_DIR/logs/gunicorn/magnesium_error.log" 2>/dev/null || true
    exit 1
fi

echo ""
echo "SUCCESS. Please test in a NEW incognito window (clear cache if you used zhibanhome.com before):"
echo "  https://zhibanhome.com/register/customer/   (should auto jump to www)"
echo "  https://www.zhibanhome.com/register/customer/"
echo ""
echo "Invite code for test registration: MA1B2C3"
grep -E '^(CSRF_TRUSTED|DJANGO_USE_HTTPS|DJANGO_COOKIE|CANONICAL_HOST|DJANGO_ALLOWED)' "$ENV_FILE" || true
