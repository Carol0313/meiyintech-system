#!/bin/bash
# Assess whether SQLite db.sqlite3 can restore historical data to PostgreSQL.
# Read-only: does NOT modify PostgreSQL.
# Usage: cd /home/magnesium/magnesium_order_platform && bash deploy/assess_sqlite_recovery.sh

set -e
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
SQLITE_FILE="$PROJECT_DIR/db.sqlite3"

cd "$PROJECT_DIR"

echo "========== SQLite Recovery Assessment =========="
echo ""

# --- 1. File existence ---
echo "[1] SQLite file"
if [ ! -f "$SQLITE_FILE" ]; then
    echo "  MISSING: $SQLITE_FILE not found"
    echo "  Verdict: CANNOT recover from SQLite on this server."
    echo "  Check: backups/ folder or local dev machine for db.sqlite3"
    exit 1
fi

SIZE=$(stat -c%s "$SQLITE_FILE" 2>/dev/null || stat -f%z "$SQLITE_FILE" 2>/dev/null)
SIZE_MB=$(echo "scale=2; $SIZE / 1048576" | bc 2>/dev/null || echo "?")
echo "  Path: $SQLITE_FILE"
echo "  Size: ${SIZE} bytes (~${SIZE_MB} MB)"

if [ "$SIZE" -lt 102400 ]; then
    echo "  WARN: file < 100KB, likely empty or test-only"
elif [ "$SIZE" -lt 1048576 ]; then
    echo "  OK: small but may have some data"
else
    echo "  OK: size suggests substantial data"
fi

# --- 2. SQLite table counts (direct SQL) ---
echo ""
echo "[2] SQLite table row counts (top tables)"
if command -v sqlite3 >/dev/null 2>&1; then
    sqlite3 "$SQLITE_FILE" <<'SQL'
.headers off
.mode line
SELECT 'accounts_user' AS tbl, COUNT(*) AS cnt FROM accounts_user;
SELECT 'accounts_customerprofile' AS tbl, COUNT(*) AS cnt FROM accounts_customerprofile;
SELECT 'accounts_merchant' AS tbl, COUNT(*) AS cnt FROM accounts_merchant;
SELECT 'orders_order' AS tbl, COUNT(*) AS cnt FROM orders_order;
SELECT 'orders_orderitem' AS tbl, COUNT(*) AS cnt FROM orders_orderitem;
SELECT 'products_productspec' AS tbl, COUNT(*) AS cnt FROM products_productspec;
SQL
else
    echo "  sqlite3 CLI not installed, skip direct counts"
fi

# --- 3. Django dumpdata dry-run size ---
echo ""
echo "[3] Django export test (SQLite mode, read-only)"
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source venv/bin/activate
    export DB_ENGINE=sqlite3
    unset DB_NAME DB_USER DB_PASSWORD DB_HOST DB_PORT
    python manage.py dumpdata \
        --exclude contenttypes \
        --exclude auth.permission \
        --exclude admin.logentry \
        --natural-primary --natural-foreign 2>/dev/null | wc -c
" | while read -r bytes; do
    echo "  Export size: ${bytes} bytes JSON"
    if [ "$bytes" -gt 50000 ] 2>/dev/null; then
        echo "  OK: export looks substantial"
    elif [ "$bytes" -gt 5000 ] 2>/dev/null; then
        echo "  WARN: export small, limited data"
    else
        echo "  WARN: export very small"
    fi
done

# --- 4. Current PostgreSQL counts ---
echo ""
echo "[4] Current PostgreSQL counts"
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source venv/bin/activate
    set -a && source .env && set +a
    python manage.py shell -c \"
from django.contrib.auth import get_user_model
from apps.orders.models import Order
from apps.products.models import ProductSpec
from apps.accounts.models import CustomerProfile, Merchant
U = get_user_model()
print('  PG users:', U.objects.count())
print('  PG customers:', CustomerProfile.objects.count())
print('  PG merchants:', Merchant.objects.count())
print('  PG orders:', Order.objects.count())
print('  PG specs:', ProductSpec.objects.count())
\"
"

# --- 5. Backup folder ---
echo ""
echo "[5] Existing backups"
if [ -d "$PROJECT_DIR/backups" ]; then
    ls -lh "$PROJECT_DIR/backups" 2>/dev/null | tail -5 || echo "  (empty)"
    find "$PROJECT_DIR/backups" -name '*.sqlite3*' -o -name 'full_backup.json' 2>/dev/null | head -5
else
    echo "  No backups/ directory"
fi

# --- 6. Verdict ---
echo ""
echo "========== Verdict =========="
echo "Recoverable IF:"
echo "  - db.sqlite3 size > 1MB AND accounts_user count >> current PG users"
echo "  - OR backups/full_backup.json exists and is large"
echo ""
echo "Next step if recoverable:"
echo "  1. Backup current PostgreSQL: pg_dump ..."
echo "  2. Run: bash deploy/scripts/02_migrate_sqlite_to_postgres.sh"
echo "     (update DB_NAME=magnesium_order_db in script first)"
echo "  3. Restart: sudo systemctl restart magnesium"
echo ""
echo "NOTE: Migration REPLACES PG business data with SQLite data."
echo "      New registrations after PG switch may be lost unless merged manually."
