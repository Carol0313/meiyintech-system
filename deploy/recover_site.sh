#!/bin/bash
# Recover site from 500 after deploy. Prints exact error.
# Usage: cd /home/magnesium/magnesium_order_platform && sudo bash deploy/recover_site.sh

set -e
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
ENV_FILE="$PROJECT_DIR/.env"

cd "$PROJECT_DIR"

echo "========== [1/8] Pull latest code =========="
git pull origin master || true

echo "========== [2/8] Fix permissions =========="
chown -R magnesium:magnesium logs/ media/ .env 2>/dev/null || true
chmod -R u+rwX logs/ 2>/dev/null || true
mkdir -p logs/gunicorn

echo "========== [3/8] Test PostgreSQL =========="
set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a
PGPASSWORD="$DB_PASSWORD" psql -h "${DB_HOST:-127.0.0.1}" -U "$DB_USER" -d "$DB_NAME" -c "SELECT 1 AS ok;" || {
    echo "FAIL: database connection failed"
    exit 1
}
echo "database: OK"

echo "========== [4/8] Django migrate (create tables) =========="
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source venv/bin/activate
    set -a && source '$ENV_FILE' && set +a
    python manage.py migrate --noinput
    python manage.py check --database default
"
TABLE_EXISTS=$(PGPASSWORD="$DB_PASSWORD" psql -h "${DB_HOST:-127.0.0.1}" -U "$DB_USER" -d "$DB_NAME" -tAc \
    "SELECT to_regclass('public.accounts_user') IS NOT NULL;" 2>/dev/null || echo "f")
if [ "$TABLE_EXISTS" != "t" ]; then
    echo "FAIL: accounts_user table still missing after migrate"
    exit 1
fi
echo "accounts_user table: OK"

echo "========== [5/8] Bind production merchant admin (skip reset_test_accounts on prod) =========="
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source venv/bin/activate
    set -a && source '$ENV_FILE' && set +a
    python manage.py fix_production_merchant_admin
" || echo "WARN: fix_production_merchant_admin failed"

echo "========== [6/8] Restart Gunicorn =========="
systemctl restart magnesium
sleep 3
systemctl is-active magnesium || {
    journalctl -u magnesium -n 30 --no-pager
    exit 1
}
echo "gunicorn: OK"

echo "========== [7/8] Django self-test =========="
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source venv/bin/activate
    set -a && source '$ENV_FILE' && set +a
    python deploy/capture_500_traceback.py
" | tee /tmp/recover_site.txt

echo ""
echo "========== [8/8] Recent error logs =========="
echo "--- logs/error.log ---"
tail -20 logs/error.log 2>/dev/null || echo "(empty)"
echo "--- logs/gunicorn/magnesium_error.log ---"
tail -20 logs/gunicorn/magnesium_error.log 2>/dev/null || echo "(empty)"

if grep -qE 'GET /login/ -> 500|FATAL:|accounts_user.*does not exist|ProgrammingError' /tmp/recover_site.txt; then
    echo ""
    echo "FAIL: still broken - copy ALL output above and send to developer"
    exit 1
fi

echo ""
echo "SUCCESS: site should be OK now"
echo "Test: https://www.zhibanhome.com/login/"
echo "Register: https://www.zhibanhome.com/register/customer/ (invite: MA1B2C3)"
