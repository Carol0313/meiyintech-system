#!/bin/bash
# ============================================================
# 2026-07-02 ?????????? + ?? + ?? + ?? + Nginx?
# ???Xshell SSH ????????
#   cd /home/magnesium/magnesium_order_platform
#   sudo bash deploy/redeploy_july2.sh
# ============================================================
set -euo pipefail

PROJECT_DIR="/home/magnesium/magnesium_order_platform"
VENV_PY="$PROJECT_DIR/venv/bin/python"
NGINX_CONF="/www/server/panel/vhost/nginx/python_magnesium.conf"
STATIC_ROOT="$PROJECT_DIR/staticfiles"

cd "$PROJECT_DIR"

run_django() {
  sudo -u magnesium env DJANGO_DEBUG=False bash -lc "
    cd '$PROJECT_DIR'
    set -a && source .env && set +a
    '$VENV_PY' \"\$@\"
  " bash "$@"
}

echo "=========================================="
echo "  ???? - 7?2????????"
echo "  $(date '+%Y-%m-%d %H:%M:%S')"
echo "=========================================="

echo ""
echo "[1/10] ?? Gitee ????..."
git fetch origin master
git pull origin master
echo "????: $(git log -1 --oneline)"

echo ""
echo "[2/10] ??????..."
chown -R magnesium:magnesium static staticfiles media logs 2>/dev/null || true
chmod -R u+rwX static staticfiles 2>/dev/null || true

echo ""
echo "[3/10] ?? Python ??..."
sudo -u magnesium bash -lc "
  cd '$PROJECT_DIR'
  source venv/bin/activate
  pip install -r requirements.txt -q
"

echo ""
echo "[4/10] ??????? 7?2? 0008/0004/0036?..."
run_django manage.py migrate --noinput

echo ""
echo "[5/10] ?????????????????..."
run_django manage.py collectstatic --noinput

echo ""
echo "[6/10] ?????? M9CCACD??????..."
run_django manage.py fix_production_merchant_admin

echo ""
echo "[7/10] Nginx ???? + ?? 8000..."
if [ -f "$NGINX_CONF" ]; then
  python3 <<'PY'
from pathlib import Path
p = Path("/www/server/panel/vhost/nginx/python_magnesium.conf")
text = p.read_text(encoding="utf-8", errors="replace")
changed = False
static_block = """
    location /static/ {
        alias /home/magnesium/magnesium_order_platform/staticfiles/;
        expires 7d;
    }
"""
if "location /static/" not in text:
    marker = "    location / {"
    if marker in text:
        text = text.replace(marker, static_block + marker, 1)
        changed = True
import re
new_text, n = re.subn(r"127\.0\.0\.1:800[0-9]+", "127.0.0.1:8000", text)
if n:
    text = new_text
    changed = True
if changed:
    p.write_text(text, encoding="utf-8")
    print("Patched:", p)
else:
    print("Nginx conf OK (static + port 8000)")
PY
  /www/server/nginx/sbin/nginx -t && /www/server/nginx/sbin/nginx -s reload
else
  echo "WARN: $NGINX_CONF not found � run deploy/fix_502_and_merchant.sh manually"
fi

echo ""
echo "[8/10] 502 ?? + ?? Redis/PostgreSQL/Gunicorn..."
if [ -f deploy/fix_502_and_merchant.sh ]; then
  bash deploy/fix_502_and_merchant.sh
else
  systemctl start redis 2>/dev/null || systemctl start redis-server 2>/dev/null || true
  systemctl start postgresql 2>/dev/null || true
  systemctl restart magnesium
  /www/server/nginx/sbin/nginx -s reload 2>/dev/null || systemctl reload nginx 2>/dev/null || true
fi

echo ""
echo "[9/10] ?????????..."
if [ -f deploy/fix_login_static.sh ]; then
  bash deploy/fix_login_static.sh || true
fi

echo ""
echo "[10/10] ??????????..."
if [ -f deploy/check_data_safe.sh ]; then
  bash deploy/check_data_safe.sh || true
fi

echo ""
echo "=========================================="
echo "  ?????"
echo "=========================================="
echo ""
echo "?????????"
echo "  ???: https://www.zhibanhome.com/login/"
echo "  ??:   ????? ?ICP?2023003293?-3 | ?????31011202022766?"
echo "  ??:   ?? 13800138000 ???? M9CCACD??????"
echo ""
echo "???????7?2???"
echo "  - ????? / ????"
echo "  - ???? / ????"
echo "  - ??100 ????"
echo "  - ???????????"
echo ""
