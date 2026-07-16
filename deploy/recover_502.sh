#!/bin/bash
# 502 ??????? .env????Django ????? Gunicorn
# ??: cd /home/magnesium/magnesium_order_platform && sudo bash deploy/recover_502.sh

set -e

PROJECT_DIR="/home/magnesium/magnesium_order_platform"
ENV_FILE="$PROJECT_DIR/.env"
VENV="$PROJECT_DIR/venv/bin/activate"

cd "$PROJECT_DIR"

echo "========== 1/5 ?? .env =========="
if [ ! -s "$ENV_FILE" ]; then
    echo "??: .env ??????????????? .env ? $ENV_FILE"
    exit 1
fi

MISSING=""
for key in DJANGO_SECRET_KEY DJANGO_ALLOWED_HOSTS DB_NAME DB_USER DB_PASSWORD; do
    if ! grep -q "^${key}=" "$ENV_FILE"; then
        MISSING="${MISSING} ${key}"
    fi
done
if [ -n "$MISSING" ]; then
    echo "??: .env ?????:${MISSING}"
    echo "?? Xftp ???? .env?? sudo vi .env ?????"
    exit 1
fi

# ?????? Redis
if ! grep -q '^REDIS_URL=' "$ENV_FILE"; then
    if systemctl is-active redis >/dev/null 2>&1 || systemctl is-active redis-server >/dev/null 2>&1; then
        echo "REDIS_URL=redis://127.0.0.1:6379/1" >> "$ENV_FILE"
        echo "????? REDIS_URL"
    else
        echo "??: ??? REDIS_URL ? Redis ???????? Redis..."
        systemctl start redis 2>/dev/null || systemctl start redis-server 2>/dev/null || true
        if systemctl is-active redis >/dev/null 2>&1 || systemctl is-active redis-server >/dev/null 2>&1; then
            echo "REDIS_URL=redis://127.0.0.1:6379/1" >> "$ENV_FILE"
        else
            echo "??: ?????? Redis????: yum install -y redis && systemctl enable --now redis"
            exit 1
        fi
    fi
fi

# CSRF / ????????
set_kv() {
    local key="$1" val="$2"
    if grep -q "^${key}=" "$ENV_FILE"; then
        sed -i "s|^${key}=.*|${key}=${val}|" "$ENV_FILE"
    else
        echo "${key}=${val}" >> "$ENV_FILE"
    fi
}
set_kv CSRF_TRUSTED_ORIGINS 'https://www.zhibanhome.com,https://zhibanhome.com,http://47.100.212.79'
set_kv DJANGO_USE_HTTPS 'true'
set_kv DJANGO_COOKIE_DOMAIN '.zhibanhome.com'
set_kv CANONICAL_HOST ''

echo "========== 2/5 ?????? =========="
bash "$PROJECT_DIR/deploy/ensure_runtime.sh"

echo "========== 3/5 Django ???? =========="
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source '$VENV'
    set -a && source '$ENV_FILE' && set +a
    export DJANGO_DEBUG=False
    python manage.py check
"

echo "========== 4/5 ?? Gunicorn =========="
systemctl restart magnesium
sleep 2

echo "========== 5/5 ?? =========="
systemctl is-active magnesium && echo "magnesium ??: ???" || {
    echo "magnesium ???????????:"
    journalctl -u magnesium -n 30 --no-pager
    exit 1
}

HTTP_CODE=$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: www.zhibanhome.com' http://127.0.0.1:8000/ || echo "000")
echo "?? 8000 ?? HTTP ??: $HTTP_CODE"

echo ""
echo "========== ???? =========="
echo "????????: https://www.zhibanhome.com/register/customer/"
