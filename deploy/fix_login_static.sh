#!/bin/bash
# Collect static files and verify login background + beian icon
set -euo pipefail
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
VENV_PY="$PROJECT_DIR/venv/bin/python"
cd "$PROJECT_DIR"

echo "========== collectstatic =========="
sudo -u magnesium env DJANGO_DEBUG=False bash -lc "
  cd '$PROJECT_DIR'
  set -a && source .env && set +a
  '$VENV_PY' manage.py collectstatic --noinput
"

BG_NAME=""
for name in login-bg.png login-bg.jpg; do
  if [ -f "$PROJECT_DIR/static/images/$name" ]; then
    echo "OK: static/images/$name exists"
    BG_NAME="$name"
    break
  fi
done
if [ -z "$BG_NAME" ]; then
  echo "WARN: login-bg.png / login-bg.jpg not found — login page uses gradient fallback"
  BG_NAME="login-bg.png"
fi

if [ -f "$PROJECT_DIR/static/images/beian/mps-icon.png" ]; then
  echo "OK: static/images/beian/mps-icon.png exists"
else
  echo "WARN: static/images/beian/mps-icon.png missing (upload or git pull)"
fi

for tpl in templates/registration/login.html; do
  if [ -f "$PROJECT_DIR/$tpl" ] && grep -q 'beian_links.html' "$PROJECT_DIR/$tpl"; then
    echo "OK: $tpl includes beian partial"
  else
    echo "WARN: $tpl missing beian include — run: git pull origin master"
  fi
done
if [ -f "$PROJECT_DIR/templates/partials/beian_links.html" ] && grep -q '沪ICP' "$PROJECT_DIR/templates/partials/beian_links.html"; then
  echo "OK: beian_links.html contains ICP text"
else
  echo "WARN: beian_links.html missing or empty"
fi

code=$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: www.zhibanhome.com' \
  "http://127.0.0.1/static/images/$BG_NAME" 2>/dev/null || echo "000")
echo "HTTP /static/images/$BG_NAME via nginx: $code"

mps_code=$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: www.zhibanhome.com' \
  "http://127.0.0.1/static/images/beian/mps-icon.png" 2>/dev/null || echo "000")
echo "HTTP /static/images/beian/mps-icon.png via nginx: $mps_code"

login_html=$(curl -skL -H 'Host: www.zhibanhome.com' "https://127.0.0.1/login/" 2>/dev/null || true)
if echo "$login_html" | grep -q '沪ICP'; then
  echo "OK: /login/ HTML contains ICP beian text"
else
  echo "WARN: /login/ HTML missing beian (try: sudo systemctl restart magnesium)"
  echo "      Debug: curl -skL -H 'Host: www.zhibanhome.com' https://127.0.0.1/login/ | grep ICP"
fi

echo "Done. Hard-refresh login page (Ctrl+Shift+R)."
