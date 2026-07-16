#!/bin/bash
# Full 500 diagnosis - prints exact Python traceback
# Usage: cd /home/magnesium/magnesium_order_platform && sudo bash deploy/debug_500_full.sh

set -e
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
cd "$PROJECT_DIR"

echo "========== 1. fix permissions =========="
chown -R magnesium:magnesium logs/ media/ .env 2>/dev/null || true
chmod -R u+rwX logs/ 2>/dev/null || true

echo "========== 2. services =========="
systemctl is-active postgresql || systemctl is-active postgres || echo "postgres: DOWN"
systemctl is-active redis || systemctl is-active redis-server || echo "redis: DOWN"
systemctl is-active magnesium || echo "magnesium: DOWN"

echo "========== 3. env password length (as magnesium reads it) =========="
sudo -u magnesium python3 deploy/capture_500_traceback.py 2>&1 | head -20

echo ""
echo "========== 4. full debug output =========="
sudo -u magnesium python3 deploy/capture_500_traceback.py 2>&1

echo ""
echo "========== 5. error.log tail =========="
tail -40 logs/error.log 2>/dev/null || echo "no error.log"

echo ""
echo "========== 6. gunicorn error tail =========="
tail -30 logs/gunicorn/magnesium_error.log 2>/dev/null || echo "no gunicorn log"
