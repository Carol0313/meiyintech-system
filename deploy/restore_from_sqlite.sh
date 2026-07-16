#!/bin/bash
# Restore PostgreSQL business data from db.sqlite3 (production-safe).
# Usage: cd /home/magnesium/magnesium_order_platform && sudo bash deploy/restore_from_sqlite.sh
#
# What it does:
#   1. pg_dump current PostgreSQL (safety net)
#   2. Export db.sqlite3 -> JSON
#   3. flush PostgreSQL tables
#   4. loaddata into PostgreSQL
#   5. verify counts + restart gunicorn
#
# WARNING: Overwrites PG business data. New registrations after PG switch will be lost.

set -e

PROJECT_DIR="/home/magnesium/magnesium_order_platform"
ENV_FILE="$PROJECT_DIR/.env"
SQLITE_FILE="$PROJECT_DIR/db.sqlite3"
STAMP=$(date +%Y%m%d_%H%M%S)
BACKUP_DIR="$PROJECT_DIR/backups/restore_${STAMP}"

if [ ! -f "$SQLITE_FILE" ]; then
    echo "FAIL: $SQLITE_FILE not found"
    exit 1
fi

if [ ! -f "$ENV_FILE" ]; then
    echo "FAIL: $ENV_FILE not found"
    exit 1
fi

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

DB_NAME="${DB_NAME:-magnesium_order_db}"
DB_USER="${DB_USER:-magnesium_user}"
DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-5432}"

mkdir -p "$PROJECT_DIR/backups"
mkdir -p "$BACKUP_DIR"
chown -R magnesium:magnesium "$PROJECT_DIR/backups"
cd "$PROJECT_DIR"

echo "========== SQLite -> PostgreSQL Restore =========="
echo "SQLite: $SQLITE_FILE"
echo "PostgreSQL: $DB_NAME @ $DB_HOST"
echo "Backup dir: $BACKUP_DIR"
echo ""
echo "SQLite snapshot:"
sqlite3 "$SQLITE_FILE" "SELECT 'users', COUNT(*) FROM accounts_user UNION ALL SELECT 'orders', COUNT(*) FROM orders_order UNION ALL SELECT 'specs', COUNT(*) FROM products_productspec;" 2>/dev/null || true
echo ""
echo "Current PostgreSQL snapshot:"
PGPASSWORD="$DB_PASSWORD" psql -h "$DB_HOST" -U "$DB_USER" -d "$DB_NAME" -tAc \
    "SELECT 'orders=' || COUNT(*) FROM orders_order;" 2>/dev/null || true
echo ""
read -r -p "This will REPLACE PostgreSQL data with SQLite. Continue? [y/N] " CONFIRM
if [ "$CONFIRM" != "y" ] && [ "$CONFIRM" != "Y" ]; then
    echo "Aborted."
    exit 0
fi

echo ""
echo "[1/7] pg_dump current PostgreSQL..."
PGPASSWORD="$DB_PASSWORD" pg_dump -h "$DB_HOST" -U "$DB_USER" -d "$DB_NAME" \
    > "$BACKUP_DIR/postgresql_before_restore.sql"
echo "  saved: $BACKUP_DIR/postgresql_before_restore.sql"

echo "[2/7] upgrade SQLite schema + export JSON..."
cp "$SQLITE_FILE" "$BACKUP_DIR/db.sqlite3.backup"
WORK_SQLITE="$BACKUP_DIR/working.sqlite3"
cp "$SQLITE_FILE" "$WORK_SQLITE"
chown magnesium:magnesium "$BACKUP_DIR/db.sqlite3.backup" "$WORK_SQLITE"
chmod 664 "$WORK_SQLITE"
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source venv/bin/activate
    export DB_ENGINE=sqlite3
    export SQLITE_PATH='$WORK_SQLITE'
    unset DB_NAME DB_USER DB_PASSWORD DB_HOST DB_PORT
    echo '  running migrate on SQLite copy (add missing columns)...'
    python manage.py migrate --noinput
    python manage.py dumpdata \
        --exclude contenttypes \
        --exclude auth.permission \
        --exclude admin.logentry \
        --natural-primary --natural-foreign \
        --indent 2 > '$BACKUP_DIR/from_sqlite.json'
"
chown magnesium:magnesium "$BACKUP_DIR/from_sqlite.json" 2>/dev/null || true
JSON_SIZE=$(wc -c < "$BACKUP_DIR/from_sqlite.json")
echo "  JSON size: ${JSON_SIZE} bytes"
python3 -c "import json; json.load(open('$BACKUP_DIR/from_sqlite.json')); print('  JSON valid')"

echo "[3/7] flush PostgreSQL (clear all rows)..."
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source venv/bin/activate
    set -a && source '$ENV_FILE' && set +a
    python manage.py flush --no-input
"

echo "[4/7] ensure schema..."
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source venv/bin/activate
    set -a && source '$ENV_FILE' && set +a
    python manage.py migrate --noinput
"

echo "[5/7] loaddata from SQLite export..."
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source venv/bin/activate
    set -a && source '$ENV_FILE' && set +a
    python manage.py loaddata '$BACKUP_DIR/from_sqlite.json'
"

echo "[6/7] verify..."
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source venv/bin/activate
    set -a && source '$ENV_FILE' && set +a
    python manage.py shell -c \"
from django.contrib.auth import get_user_model
from apps.orders.models import Order
from apps.products.models import ProductSpec
from apps.accounts.models import CustomerProfile
U = get_user_model()
print('users:', U.objects.count())
print('customers:', CustomerProfile.objects.count())
print('orders:', Order.objects.count())
print('specs:', ProductSpec.objects.count())
\"
"

echo "[7/7] restart gunicorn..."
systemctl restart magnesium
sleep 2
systemctl is-active magnesium && echo "gunicorn: OK"

echo ""
echo "========== RESTORE COMPLETE =========="
echo "Backup: $BACKUP_DIR"
echo "If wrong, rollback with:"
echo "  PGPASSWORD=... psql -h $DB_HOST -U $DB_USER -d $DB_NAME < $BACKUP_DIR/postgresql_before_restore.sql"
echo ""
echo "Test: https://www.zhibanhome.com/login/"
