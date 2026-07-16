#!/usr/bin/env bash
# Raise Nginx client_max_body_size for large PDF uploads (default 200M).
# Usage: cd /home/magnesium/magnesium_order_platform && sudo bash deploy/fix_nginx_upload_limit.sh
set -euo pipefail

LIMIT="${UPLOAD_MAX_FILE_MB:-200}M"
PROJECT_DIR="${MAGNESIUM_PROJECT_DIR:-/home/magnesium/magnesium_order_platform}"

echo "=== Set client_max_body_size to ${LIMIT} ==="

patch_file() {
  local f="$1"
  [ -f "$f" ] || return 0
  if grep -q 'client_max_body_size' "$f"; then
    sed -i -E "s/client_max_body_size[[:space:]]+[0-9]+[mMkK]?;/client_max_body_size ${LIMIT};/g" "$f"
    echo "  patched: $f"
  else
    # insert after first server { line
    sed -i "0,/server[[:space:]]*{/s//server {\n    client_max_body_size ${LIMIT};/" "$f"
    echo "  inserted: $f"
  fi
}

# Baota / common vhost paths
for f in \
  /www/server/panel/vhost/nginx/zhibanhome.com.conf \
  /www/server/panel/vhost/nginx/www.zhibanhome.com.conf \
  /www/server/panel/vhost/nginx/*.zhibanhome*.conf \
  /etc/nginx/conf.d/magnesium.conf \
  /etc/nginx/sites-enabled/magnesium \
  "$PROJECT_DIR/deploy/nginx_ssl.conf" \
  "$PROJECT_DIR/deploy/nginx.conf"
do
  patch_file "$f" 2>/dev/null || true
done

echo "=== Test and reload nginx ==="
if command -v nginx >/dev/null 2>&1; then
  nginx -t
  if [ -x /www/server/nginx/sbin/nginx ]; then
    /www/server/nginx/sbin/nginx -s reload
  else
    systemctl reload nginx || service nginx reload
  fi
  echo "OK: nginx reloaded"
else
  echo "WARN: nginx not in PATH — reload manually in Baota panel"
fi

echo "=== Restart Gunicorn (pick up Django upload limits) ==="
systemctl restart magnesium || true
echo "Done. Upload limit: ${LIMIT}"
