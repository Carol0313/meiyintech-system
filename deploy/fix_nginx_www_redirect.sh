#!/bin/bash
# Force zhibanhome.com -> www.zhibanhome.com at Nginx (fixes registration CSRF 403).
# Usage: cd /home/magnesium/magnesium_order_platform && sudo bash deploy/fix_nginx_www_redirect.sh

set -e

PROJECT_DIR="/home/magnesium/magnesium_order_platform"
CONF="/etc/nginx/conf.d/magnesium.conf"
DOMAIN="zhibanhome.com"
WWW="www.zhibanhome.com"

cd "$PROJECT_DIR"

patch_baota_vhosts() {
    local patched=0
    for dir in /www/server/panel/vhost/nginx /www/server/nginx/conf/vhost; do
        [ -d "$dir" ] || continue
        for f in "$dir"/*.conf; do
            [ -f "$f" ] || continue
            grep -q "$DOMAIN" "$f" || continue
            grep -q 'return 301 https://www.zhibanhome.com' "$f" && continue
            if grep -q "server_name.*$DOMAIN" "$f" && ! grep -q "server_name.*$WWW" "$f"; then
                echo "WARN: Baota vhost $f serves bare domain only — add 301 to www in panel or use deploy/nginx_ssl.conf"
            fi
            patched=1
        done
    done
    if [ "$patched" -eq 1 ]; then
        echo "TIP: If site is managed by 宝塔, ensure zhibanhome.com HTTPS has: return 301 https://www.zhibanhome.com\$request_uri;"
    fi
}

if [ ! -f "$CONF" ]; then
    echo "WARN: $CONF not found, checking Baota vhosts only"
    patch_baota_vhosts
    nginx -t
    systemctl reload nginx
    exit 0
fi

if grep -q 'return 301 https://www.zhibanhome.com' "$CONF"; then
    echo "OK: Nginx already redirects bare domain to www"
    patch_baota_vhosts
    nginx -t
    systemctl reload nginx
    echo "Verify: curl -sI https://zhibanhome.com/register/customer/ | grep -i location"
    exit 0
fi

cp "$CONF" "${CONF}.bak.$(date +%Y%m%d%H%M%S)"
echo "Backed up $CONF"

SSL_CERT=$(grep -E '^\s*ssl_certificate\s+' "$CONF" | grep -v ssl_certificate_key | head -1 | awk '{print $2}' | tr -d ';')
SSL_KEY=$(grep -E '^\s*ssl_certificate_key\s+' "$CONF" | head -1 | awk '{print $2}' | tr -d ';')

if [ -z "$SSL_CERT" ] || [ ! -f "$SSL_CERT" ]; then
    for try in "/etc/nginx/ssl/${DOMAIN}.pem" "/www/server/panel/vhost/cert/${DOMAIN}/fullchain.pem"; do
        if [ -f "$try" ]; then
            SSL_CERT="$try"
            break
        fi
    done
fi

if [ -z "$SSL_KEY" ] || [ ! -f "$SSL_KEY" ]; then
    for try in "/etc/nginx/ssl/${DOMAIN}.key" "/www/server/panel/vhost/cert/${DOMAIN}/privkey.pem"; do
        if [ -f "$try" ]; then
            SSL_KEY="$try"
            break
        fi
    done
fi

if [ -z "$SSL_CERT" ] || [ -z "$SSL_KEY" ]; then
    echo "FAIL: Could not locate SSL certificate files. Edit $CONF manually using deploy/nginx_ssl.conf"
    exit 1
fi

echo "Using SSL cert: $SSL_CERT"
cp "$PROJECT_DIR/deploy/nginx_ssl.conf" "$CONF"
sed -i "s|/path/to/your_aliyun_cert.pem|$SSL_CERT|g" "$CONF"
sed -i "s|/path/to/your_aliyun_cert.key|$SSL_KEY|g" "$CONF"

nginx -t
systemctl reload nginx
echo "SUCCESS: Nginx reloaded."
echo "Verify: curl -sI https://zhibanhome.com/register/customer/ | grep -i location"
