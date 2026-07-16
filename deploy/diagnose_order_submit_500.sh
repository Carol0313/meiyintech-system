#!/bin/bash
# Diagnose client order submit 500 errors (POST /customer/place-order/).
# Usage: cd /home/magnesium/magnesium_order_platform && bash deploy/diagnose_order_submit_500.sh
set -e
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
cd "$PROJECT_DIR"

echo "=== [1] Pending migrations (orders app) ==="
sudo -u magnesium bash -lc "cd '$PROJECT_DIR' && set -a && source .env && set +a && \
  venv/bin/python manage.py showmigrations orders | tail -15"

echo ""
echo "=== [2] Apply migrations if any pending ==="
sudo -u magnesium bash -lc "cd '$PROJECT_DIR' && set -a && source .env && set +a && \
  venv/bin/python manage.py migrate --noinput orders"

echo ""
echo "=== [3] Syntax + imports ==="
venv/bin/python -m py_compile apps/customer_platform/views.py apps/orders/models.py && echo OK

echo ""
echo "=== [4] Simulate authenticated POST ==="
sudo -u magnesium bash -lc "cd '$PROJECT_DIR' && set -a && source .env && set +a && \
  venv/bin/python deploy/simulate_order_submit.py"

echo ""
echo "=== [5] DisallowedHost count in gunicorn log (127.0.0.1 without Host, harmless) ==="
grep -c "DisallowedHost.*127.0.0.1" logs/gunicorn/magnesium_error.log 2>/dev/null || echo "0"

echo ""
echo "=== [6] Recent error logs (look for Traceback, not DisallowedHost) ==="
tail -40 logs/error.log 2>/dev/null || echo "(no logs/error.log)"
tail -20 logs/gunicorn/magnesium_error.log 2>/dev/null || echo "(no gunicorn log)"
