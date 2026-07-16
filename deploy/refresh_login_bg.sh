#!/bin/bash
# Replace login background + bust browser cache (Nginx static expires 30d).
# Usage on server:
#   cd /home/magnesium/magnesium_order_platform
#   sudo bash deploy/refresh_login_bg.sh
set -euo pipefail
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
NGINX_CONF="/www/server/panel/vhost/nginx/python_magnesium.conf"
SRC="$PROJECT_DIR/static/images/login-bg.png"
DST="$PROJECT_DIR/staticfiles/images/login-bg.png"

cd "$PROJECT_DIR"

echo "========== 1/5 Source file =========="
if [ ! -f "$SRC" ]; then
  echo "ERROR: $SRC not found."
  echo "Put new login-bg.png in static/images/ then: git pull origin master"
  exit 1
fi
ls -lh "$SRC"
md5sum "$SRC" || md5 -q "$SRC" 2>/dev/null || true

echo ""
echo "========== 2/5 collectstatic + copy =========="
sudo chown -R magnesium:magnesium static staticfiles 2>/dev/null || true
sudo -u magnesium env DJANGO_DEBUG=False bash -lc "
  cd '$PROJECT_DIR'
  set -a && source .env && set +a
  venv/bin/python manage.py collectstatic --noinput
" || true
mkdir -p "$(dirname "$DST")"
cp -f "$SRC" "$DST"
sudo chown magnesium:magnesium "$DST"
ls -lh "$DST"

echo ""
echo "========== 3/5 Nginx: no long cache for login-bg =========="
if [ -f "$NGINX_CONF" ] && ! grep -q 'location = /static/images/login-bg.png' "$NGINX_CONF"; then
  python3 <<'PY'
from pathlib import Path
p = Path("/www/server/panel/vhost/nginx/python_magnesium.conf")
text = p.read_text(encoding="utf-8", errors="replace")
block = """
    location = /static/images/login-bg.png {
        alias /home/magnesium/magnesium_order_platform/staticfiles/images/login-bg.png;
        add_header Cache-Control "no-cache, must-revalidate";
    }
"""
if "location = /static/images/login-bg.png" not in text:
    marker = "    location /static/ {"
    if marker in text:
        text = text.replace(marker, block + marker, 1)
        p.write_text(text, encoding="utf-8")
        print("Patched:", p)
    else:
        print("WARN: no location /static/ in", p, "- add login-bg block manually")
PY
  /www/server/nginx/sbin/nginx -t && /www/server/nginx/sbin/nginx -s reload
else
  echo "Skip nginx patch (already done or conf missing)"
fi

echo ""
echo "========== 4/5 Restart Gunicorn =========="
sudo systemctl restart magnesium 2>/dev/null || sudo systemctl restart gunicorn 2>/dev/null || true

echo ""
echo "========== 5/5 HTTP verify =========="
for host in www.zhibanhome.com zhibanhome.com; do
  echo "--- Host: $host ---"
  curl -skI -H "Host: $host" "https://127.0.0.1/static/images/login-bg.png" | head -6
done
echo ""
echo "Open in INCOGNITO: https://www.zhibanhome.com/login/"
echo "Direct image:     https://www.zhibanhome.com/static/images/login-bg.png?v=3"
