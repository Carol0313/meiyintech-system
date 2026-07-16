#!/bin/bash
# ?? HTTP 500 ??
# ??: cd /home/magnesium/magnesium_order_platform && sudo bash deploy/diagnose_500.sh

PROJECT_DIR="/home/magnesium/magnesium_order_platform"
cd "$PROJECT_DIR"

echo "========== 1. ?????? =========="
ls -la logs/ logs/gunicorn/ 2>/dev/null || echo "logs ?????"
sudo chown -R magnesium:magnesium logs/ 2>/dev/null || true
sudo chmod -R u+rwX logs/ 2>/dev/null || true

echo ""
echo "========== 2. PostgreSQL =========="
systemctl is-active postgresql 2>/dev/null || systemctl is-active postgres 2>/dev/null || echo "postgresql ??????"

echo ""
echo "========== 3. Redis =========="
systemctl is-active redis 2>/dev/null || systemctl is-active redis-server 2>/dev/null || echo "redis ???"

echo ""
echo "========== 4. Django ????? =========="
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source venv/bin/activate
    set -a && source .env && set +a
    python -c \"
import django, os
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'magnesium_order_platform.settings')
django.setup()
from django.db import connection
connection.ensure_connection()
print('?????: OK')
\"
" 2>&1 || echo "?????: ??"

echo ""
echo "========== 5. ?????? =========="
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source venv/bin/activate
    set -a && source .env && set +a
    python -c \"
import django, os, traceback
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'magnesium_order_platform.settings')
django.setup()
from django.test import Client
c = Client(HTTP_HOST='www.zhibanhome.com')
try:
    r = c.get('/')
    print('HTTP ???:', r.status_code)
    if r.status_code >= 500:
        print('?????500?:', r.content[:500])
except Exception:
    traceback.print_exc()
\"
" 2>&1

echo ""
echo "========== 6. ?????? (error.log) =========="
tail -30 logs/error.log 2>/dev/null || echo "? error.log"

echo ""
echo "========== 7. Gunicorn ???? =========="
tail -20 logs/gunicorn/magnesium_error.log 2>/dev/null || echo "? gunicorn error log"

echo ""
echo "========== ?? =========="
