#!/bin/bash
# Fix beian not showing: simulate nginx headers + patch BT nginx proxy headers.
# Usage: cd /home/magnesium/magnesium_order_platform && sudo bash deploy/fix_beian_live.sh
set -euo pipefail

PROJECT_DIR="/home/magnesium/magnesium_order_platform"
NGINX_BIN="/www/server/nginx/sbin/nginx"
NGINX_CONF="/www/server/panel/vhost/nginx/python_magnesium.conf"

cd "$PROJECT_DIR"

echo "========== 1/5 Files on disk =========="
grep -n "2023003293\|beian_links" templates/partials/beian_links.html templates/registration/login.html | head -8
echo "HEAD: $(git log -1 --oneline)"

echo ""
echo "========== 2/5 Gunicorn (simulate nginx HTTPS proxy) =========="
code=$(curl -s -o /tmp/login_https.html -w '%{http_code}' \
  -H "Host: www.zhibanhome.com" \
  -H "X-Forwarded-Proto: https" \
  -H "X-Forwarded-For: 127.0.0.1" \
  "http://127.0.0.1:8000/login/" || echo "000")
icp=$(grep -c "2023003293" /tmp/login_https.html 2>/dev/null || echo "0")
footer=$(grep -c "login-footer" /tmp/login_https.html 2>/dev/null || echo "0")
echo "  HTTP $code  login-footer=$footer  ICP-id=$icp"
if [ "$icp" = "0" ]; then
  echo "  WARN: Django still not rendering beian � check templates above"
fi

echo ""
echo "========== 3/5 Django Client (HTTPS simulation) =========="
sudo -u magnesium env DJANGO_DEBUG=False bash -lc "
  cd '$PROJECT_DIR'
  set -a && source .env && set +a
  venv/bin/python manage.py shell -c \"
from django.test import Client
c = Client(HTTP_HOST='www.zhibanhome.com', HTTP_X_FORWARDED_PROTO='https')
r = c.get('/login/')
body = r.content.decode('utf-8', errors='replace')
print('status', r.status_code)
print('login-footer', 'login-footer' in body)
print('ICP-id', '2023003293' in body)
\"
"

echo ""
echo "========== 4/5 Patch nginx: port 8000 + proxy headers =========="
if [ -f "$NGINX_CONF" ]; then
  python3 <<'PY'
import re
from pathlib import Path
p = Path("/www/server/panel/vhost/nginx/python_magnesium.conf")
text = p.read_text(encoding="utf-8", errors="replace")
changed = False
text2, n = re.subn(r"127\.0\.0\.1:800[0-9]+", "127.0.0.1:8000", text)
if n:
    text = text2
    changed = True
    print(f"proxy_pass -> 8000 (x{n})")
headers = """
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
"""
if "X-Forwarded-Proto" not in text:
    # insert headers after first proxy_pass line inside location /
    m = re.search(r"(location\s+/\s*\{[^}]*?proxy_pass[^;]+;)", text, re.S)
    if m:
        block = m.group(1)
        if "X-Forwarded-Proto" not in block:
            new_block = block.rstrip() + headers + "\n    }"
            text = text.replace(block, new_block, 1)
            changed = True
            print("Added X-Forwarded-Proto proxy headers")
static = """
    location /static/ {
        alias /home/magnesium/magnesium_order_platform/staticfiles/;
        expires 7d;
    }
"""
if "location /static/" not in text:
    text = text.replace("    location / {", static + "\n    location / {", 1)
    changed = True
    print("Added location /static/")
if changed:
    p.write_text(text, encoding="utf-8")
else:
    print("nginx conf already OK")
PY
  "$NGINX_BIN" -t && "$NGINX_BIN" -s reload
else
  echo "WARN: $NGINX_CONF not found"
fi
systemctl restart magnesium
sleep 2

echo ""
echo "========== 5/5 Public HTTPS test =========="
pub=$(curl -skL --compressed "https://www.zhibanhome.com/login/" || true)
if echo "$pub" | grep -q "2023003293\|global-beian-bar"; then
  echo "SUCCESS: https://www.zhibanhome.com/login/ has beian"
else
  # also test via local nginx (gzip-safe)
  pub2=$(curl -skL --compressed -H "Host: www.zhibanhome.com" "https://127.0.0.1/login/" || true)
  if echo "$pub2" | grep -q "2023003293"; then
    echo "SUCCESS: nginx serves beian (public DNS curl may differ; check browser)"
  else
    echo "FAIL: public page still missing beian"
    echo "Debug: curl -skL --compressed https://www.zhibanhome.com/login/ | grep 2023003293"
  fi
fi
