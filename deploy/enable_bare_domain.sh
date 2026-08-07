#!/bin/bash
# Allow zhibanhome.com without www redirect (Django + Nginx).
# Usage: cd /home/magnesium/magnesium_order_platform && sudo bash deploy/enable_bare_domain.sh
set -e
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
ENV_FILE="$PROJECT_DIR/.env"
CONF="/etc/nginx/conf.d/magnesium.conf"
NGINX_BIN="/www/server/nginx/sbin/nginx"

cd "$PROJECT_DIR"

reload_nginx() {
    if [ -x "$NGINX_BIN" ]; then
        "$NGINX_BIN" -t && "$NGINX_BIN" -s reload && echo "OK: Baota nginx reloaded" && return 0
    fi
    if systemctl is-active nginx >/dev/null 2>&1; then
        nginx -t && systemctl reload nginx && echo "OK: systemd nginx reloaded" && return 0
    fi
    if command -v nginx >/dev/null 2>&1; then
        nginx -t && nginx -s reload && echo "OK: nginx -s reload" && return 0
    fi
    echo "WARN: could not reload nginx automatically � use Baota panel: Software -> Nginx -> Reload"
    return 1
}

set_kv() {
    local key="$1" val="$2"
    if grep -q "^${key}=" "$ENV_FILE" 2>/dev/null; then
        sed -i "s|^${key}=.*|${key}=${val}|" "$ENV_FILE"
    else
        echo "${key}=${val}" >> "$ENV_FILE"
    fi
}

echo "=== [1] Django .env: disable forced www canonical redirect ==="
set_kv CANONICAL_HOST ''
set_kv DJANGO_ALLOWED_HOSTS 'www.zhibanhome.com,zhibanhome.com,47.100.212.79'
set_kv CSRF_TRUSTED_ORIGINS 'https://www.zhibanhome.com,https://zhibanhome.com,http://47.100.212.79'
set_kv DJANGO_COOKIE_DOMAIN '.zhibanhome.com'
grep -E '^(CANONICAL_HOST|DJANGO_ALLOWED|CSRF_TRUSTED|DJANGO_COOKIE)' "$ENV_FILE" || true

echo ""
echo "=== [2] Nginx ==="
if [ -f "$CONF" ]; then
    cp "$CONF" "${CONF}.bak.$(date +%Y%m%d%H%M%S)"
    SSL_CERT=$(grep -E '^\s*ssl_certificate\s+' "$CONF" | grep -v ssl_certificate_key | head -1 | awk '{print $2}' | tr -d ';')
    SSL_KEY=$(grep -E '^\s*ssl_certificate_key\s+' "$CONF" | head -1 | awk '{print $2}' | tr -d ';')
    if [ -n "$SSL_CERT" ] && [ -f "$SSL_CERT" ]; then
        cp "$PROJECT_DIR/deploy/nginx_ssl.conf" "$CONF"
        sed -i "s|/path/to/your_aliyun_cert.pem|$SSL_CERT|g" "$CONF"
        sed -i "s|/path/to/your_aliyun_cert.key|$SSL_KEY|g" "$CONF"
        reload_nginx || true
    else
        echo "WARN: SSL paths not found in $CONF"
    fi
else
    echo "INFO: $CONF not found (Baota-managed site is normal)"
fi

echo ""
echo "=== [2b] Baota vhost: check bare-domain 301 to www ==="
found=0
for dir in /www/server/panel/vhost/nginx /www/server/nginx/conf/vhost; do
    [ -d "$dir" ] || continue
    for f in "$dir"/*.conf; do
        [ -f "$f" ] || continue
        grep -q 'zhibanhome.com' "$f" || continue
        if grep -q 'return 301 https://www.zhibanhome.com' "$f"; then
            echo "  ACTION NEEDED: $f still has 'return 301 https://www.zhibanhome.com'"
            echo "    -> Baota: Site settings -> zhibanhome.com -> Config -> remove that return line"
            echo "    -> Ensure server_name includes both zhibanhome.com and www.zhibanhome.com"
            found=1
        fi
    done
done
[ "$found" -eq 0 ] && echo "  OK: no bare-domain 301 to www found in Baota vhosts"

echo ""
echo "=== [3] Restart Gunicorn ==="
systemctl restart magnesium
sleep 2
systemctl is-active magnesium

echo ""
echo "=== [4] Verify both hosts (Django) ==="
for host in zhibanhome.com www.zhibanhome.com; do
    code=$(curl -sk -o /dev/null -w '%{http_code}' -H "Host: $host" -H 'X-Forwarded-Proto: https' \
        'http://127.0.0.1:8000/login/' || echo "000")
    echo "  $host -> HTTP $code (via gunicorn)"
done

echo ""
echo "=== [5] Verify public HTTPS (optional) ==="
for host in zhibanhome.com www.zhibanhome.com; do
    loc=$(curl -skI "https://${host}/login/" 2>/dev/null | grep -i '^location:' | tr -d '\r' || true)
    code=$(curl -sk -o /dev/null -w '%{http_code}' "https://${host}/login/" 2>/dev/null || echo "000")
    echo "  https://${host}/login/ -> HTTP $code ${loc:+(redirect: $loc)}"
done

echo ""
echo "DONE. Use https://zhibanhome.com/customer/place-order/ (www also OK)"
