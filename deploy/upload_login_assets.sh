#!/bin/bash
# Upload login background + beian icon to staticfiles (run on server after WinSCP upload)
set -euo pipefail
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
VENV_PY="$PROJECT_DIR/venv/bin/python"
cd "$PROJECT_DIR"

echo "========== 1/4 Check source files =========="
missing=0
for f in static/images/login-bg.png static/images/login-bg.jpg static/images/beian/mps-icon.png; do
  if [ -f "$f" ]; then
    ls -lh "$f"
  else
    echo "MISSING: $f"
    missing=$((missing + 1))
  fi
done
if [ "$missing" -ge 2 ]; then
  echo ""
  echo "ERROR: login-bg.png not on server."
  echo "Upload via WinSCP to: $PROJECT_DIR/static/images/login-bg.png"
  echo "Optional: static/images/beian/mps-icon.png"
  exit 1
fi

echo ""
echo "========== 2/4 Fix permissions =========="
sudo chown -R magnesium:magnesium static staticfiles logs media 2>/dev/null || true
sudo chmod -R u+rwX static staticfiles 2>/dev/null || true
mkdir -p staticfiles/images/beian

echo ""
echo "========== 3/4 collectstatic + direct copy fallback =========="
sudo -u magnesium env DJANGO_DEBUG=False bash -lc "
  cd '$PROJECT_DIR'
  set -a && source .env && set +a
  '$VENV_PY' manage.py collectstatic --noinput
" || echo "WARN: collectstatic had errors, copying files directly..."

for name in login-bg.png login-bg.jpg; do
  if [ -f "static/images/$name" ]; then
    cp -f "static/images/$name" "staticfiles/images/$name"
    echo "Copied static/images/$name -> staticfiles/images/"
  fi
done
if [ -f static/images/beian/mps-icon.png ]; then
  cp -f static/images/beian/mps-icon.png staticfiles/images/beian/mps-icon.png
  echo "Copied mps-icon.png"
fi
sudo chown -R magnesium:magnesium staticfiles/images

echo ""
echo "========== 4/4 Verify HTTP =========="
for name in login-bg.png login-bg.jpg; do
  if [ -f "staticfiles/images/$name" ]; then
    code=$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: www.zhibanhome.com' \
      "http://127.0.0.1/static/images/$name" 2>/dev/null || echo "000")
    echo "/static/images/$name -> HTTP $code"
    break
  fi
done

sudo systemctl restart magnesium
echo ""
echo "DONE: open https://www.zhibanhome.com/login/ and Ctrl+Shift+R"
echo "Also run: git pull origin master  (for login footer + gradient fallback)"
