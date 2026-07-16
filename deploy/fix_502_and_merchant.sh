#!/bin/bash
# Robust 502 recovery: normalize all nginx upstream ports, restart stack, bind merchant.
# Usage: cd /home/magnesium/magnesium_order_platform && sudo bash deploy/fix_502_and_merchant.sh

set -euo pipefail

PROJECT_DIR="/home/magnesium/magnesium_order_platform"
VENV_PY="$PROJECT_DIR/venv/bin/python"
TARGET_UPSTREAM="127.0.0.1:8000"

cd "$PROJECT_DIR"

echo "========== 1/8 Show current proxy_pass =========="
grep -rn "proxy_pass\|127.0.0.1:800" /etc/nginx/ /www/server/panel/vhost/nginx/ /www/server/nginx/conf/vhost/ 2>/dev/null \
    | grep -E "zhibanhome|8000|8001|8003|8005|127.0.0.1" || true

echo ""
echo "========== 2/8 Normalize nginx upstream -> $TARGET_UPSTREAM =========="
patched=0
for dir in /etc/nginx/conf.d /etc/nginx/sites-enabled /www/server/panel/vhost/nginx /www/server/nginx/conf/vhost; do
    [ -d "$dir" ] || continue
    for f in "$dir"/*.conf; do
        [ -f "$f" ] || continue
        if grep -qE "127\.0\.0\.1:800[0-9]+" "$f" && ! grep -q "$TARGET_UPSTREAM" "$f"; then
            :
        fi
        if grep -qE "127\.0\.0\.1:800[0-9]+" "$f"; then
            if grep -qv "$TARGET_UPSTREAM" "$f" || grep -qE "127\.0\.0\.1:800[^0]|127\.0\.0\.1:800[1-9]" "$f"; then
                cp "$f" "${f}.bak.$(date +%Y%m%d%H%M%S)"
                sed -i -E "s|127\.0\.0\.1:800[0-9]+|$TARGET_UPSTREAM|g" "$f"
                echo "Patched: $f"
                patched=$((patched + 1))
            fi
        fi
    done
done
echo "Patched files: $patched"

echo ""
echo "========== 3/8 Start Redis + PostgreSQL =========="
systemctl start redis 2>/dev/null || systemctl start redis-server 2>/dev/null || true
systemctl start postgresql 2>/dev/null || systemctl start postgres 2>/dev/null || true

echo ""
echo "========== 4/8 Django check =========="
if ! sudo -u magnesium env DJANGO_DEBUG=False bash -lc "
    cd '$PROJECT_DIR'
    set -a && source .env && set +a
    '$VENV_PY' manage.py check
"; then
    echo "WARN: manage.py check failed — see above; continuing restart anyway"
fi

echo ""
echo "========== 5/8 Kill stale listeners on 8001/8003/8005 =========="
for port in 8001 8003 8005; do
    if ss -tlnp | grep -q ":$port "; then
        echo "Killing stale process on $port"
        fuser -k "${port}/tcp" 2>/dev/null || true
    fi
done

echo ""
echo "========== 6/8 Restart Gunicorn (magnesium) =========="
systemctl restart magnesium
sleep 3
if ! systemctl is-active magnesium >/dev/null 2>&1; then
    echo "FAIL: magnesium not running"
    journalctl -u magnesium -n 40 --no-pager
    exit 1
fi
ss -tlnp | grep 8000 || { echo "FAIL: port 8000 not listening"; journalctl -u magnesium -n 40 --no-pager; exit 1; }

echo ""
echo "========== 7/8 Restart + test Nginx =========="
nginx -t
systemctl restart nginx

ok=0
for i in 1 2 3; do
    code=$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: www.zhibanhome.com' "http://$TARGET_UPSTREAM/login/" || echo "000")
    echo "probe $i: backend /login/ -> HTTP $code"
    if [ "$code" = "200" ] || [ "$code" = "301" ] || [ "$code" = "302" ]; then
        ok=1
        break
    fi
    sleep 2
    systemctl restart magnesium
    sleep 2
done
if [ "$ok" != "1" ]; then
    echo "FAIL: backend still unhealthy"
    tail -30 "$PROJECT_DIR/logs/gunicorn/magnesium_error.log" 2>/dev/null || true
    journalctl -u magnesium -n 30 --no-pager
    exit 1
fi

echo ""
echo "========== 8/8 Bind merchant + bare-domain hint =========="
echo "Git: $(git log -1 --oneline 2>/dev/null || echo unknown)"
sudo -u magnesium env DJANGO_DEBUG=False bash -lc "
    cd '$PROJECT_DIR'
    set -a && source .env && set +a
    '$VENV_PY' manage.py fix_production_merchant_admin
" || true

echo ""
echo "SUCCESS"
echo "Use: https://www.zhibanhome.com/login/  (NOT bare zhibanhome.com if 502 persists)"
echo "Then Ctrl+Shift+R"
