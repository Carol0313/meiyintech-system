#!/bin/bash
# ??????????? 500?accounts.0006 town/village ?? + staticfiles ???
# ??: cd /home/magnesium/magnesium_order_platform && sudo bash deploy/fix_address_save_500.sh

set -e
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
cd "$PROJECT_DIR"

echo "=== [0/5] Fix runtime dirs ownership ==="
mkdir -p logs/gunicorn staticfiles media
chown -R magnesium:magnesium logs/ staticfiles/ media/ .env 2>/dev/null || true
chmod -R u+rwX logs/ staticfiles/ 2>/dev/null || true

echo "=== [1/5] Pull latest code ==="
sudo -u deploy git pull origin master 2>/dev/null || git pull origin master

echo "=== [2/5] Migrate accounts (town/village) ==="
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source venv/bin/activate
    set -a
    source .env
    set +a
    python manage.py migrate accounts --noinput
    python manage.py showmigrations accounts | tail -6
"

echo "=== [3/5] Collect static (region JSON) ==="
chown -R magnesium:magnesium staticfiles/ 2>/dev/null || true
chmod -R u+rwX staticfiles/ 2>/dev/null || true
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source venv/bin/activate
    set -a
    source .env
    set +a
    python manage.py collectstatic --noinput
"

echo "=== [4/5] Restart Gunicorn ==="
systemctl restart magnesium
sleep 2
systemctl is-active magnesium

echo ""
echo "SUCCESS. Test: https://www.zhibanhome.com/addresses/add/"
