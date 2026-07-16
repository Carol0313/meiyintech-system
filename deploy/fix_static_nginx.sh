#!/bin/bash
# Diagnose and fix login-bg.png 404 (file exists but Nginx not serving /static/)
set -euo pipefail
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
STATIC_ROOT="$PROJECT_DIR/staticfiles"
FILE="$STATIC_ROOT/images/login-bg.png"

echo "========== 1/4 File on disk =========="
ls -lh "$FILE" || { echo "Run: git pull && collectstatic"; exit 1; }

echo ""
echo "========== 2/4 Nginx static config =========="
grep -rn "location /static\|staticfiles" \
  /www/server/panel/vhost/nginx/ /etc/nginx/conf.d/ /www/server/nginx/conf/vhost/ 2>/dev/null \
  | head -30 || echo "NO static location found � this is the problem"

echo ""
echo "========== 3/4 Local HTTP test =========="
curl -sI -H "Host: www.zhibanhome.com" "http://127.0.0.1/static/images/login-bg.png" | head -5
curl -skI -H "Host: www.zhibanhome.com" "https://127.0.0.1/static/images/login-bg.png" | head -5

echo ""
echo "========== 4/4 Fix (??) =========="
echo "If HTTP code above is 404, add this in ?? -> ?? -> www.zhibanhome.com -> ??"
echo "Insert BEFORE  location / {  :"
echo ""
cat <<'SNIP'
    location /static/ {
        alias /home/magnesium/magnesium_order_platform/staticfiles/;
        expires 30d;
    }
SNIP
echo ""
echo "Then: ?? Nginx -> ????"
echo "Browser: https://www.zhibanhome.com/static/images/login-bg.png"
