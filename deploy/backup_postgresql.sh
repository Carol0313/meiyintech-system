#!/bin/bash
# PostgreSQL daily backup for magnesium_order_platform
#
# One-shot backup (run on server):
#   cd /home/magnesium/magnesium_order_platform && sudo bash deploy/backup_postgresql.sh
#
# Options:
#   --no-gzip          Save plain .sql (default: gzip)
#   --retain-days N    Delete backups older than N days (default: 30, or BACKUP_RETAIN_DAYS in .env)
#
# Cron example (daily 03:00):
#   0 3 * * * /bin/bash /home/magnesium/magnesium_order_platform/deploy/backup_postgresql.sh >> /home/magnesium/magnesium_order_platform/logs/backup.log 2>&1
#
# Or install cron automatically:
#   sudo bash deploy/setup_backup_cron.sh

set -euo pipefail

PROJECT_DIR="/home/magnesium/magnesium_order_platform"
ENV_FILE="$PROJECT_DIR/.env"
BACKUP_ROOT="$PROJECT_DIR/backups/pg"
LOG_DIR="$PROJECT_DIR/logs"

USE_GZIP=1
RETAIN_DAYS=""

while [ $# -gt 0 ]; do
    case "$1" in
        --no-gzip)
            USE_GZIP=0
            shift
            ;;
        --retain-days)
            RETAIN_DAYS="${2:?missing value for --retain-days}"
            shift 2
            ;;
        -h|--help)
            sed -n '2,16p' "$0"
            exit 0
            ;;
        *)
            echo "Unknown option: $1 (try --help)"
            exit 1
            ;;
    esac
done

if [ ! -f "$ENV_FILE" ]; then
    echo "FAIL: $ENV_FILE not found"
    exit 1
fi

if ! command -v pg_dump >/dev/null 2>&1; then
    echo "FAIL: pg_dump not found. Install PostgreSQL client tools."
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
DB_PASSWORD="${DB_PASSWORD:-}"
DB_PASSWORD="${DB_PASSWORD#\"}"
DB_PASSWORD="${DB_PASSWORD%\"}"
DB_PASSWORD="${DB_PASSWORD#\'}"
DB_PASSWORD="${DB_PASSWORD%\'}"

if [ -z "$DB_PASSWORD" ]; then
    echo "FAIL: DB_PASSWORD is empty in $ENV_FILE"
    exit 1
fi

if [ -z "$RETAIN_DAYS" ]; then
    RETAIN_DAYS="${BACKUP_RETAIN_DAYS:-30}"
fi

STAMP=$(date +%Y%m%d_%H%M%S)
mkdir -p "$BACKUP_ROOT" "$LOG_DIR"
chown -R magnesium:magnesium "$PROJECT_DIR/backups" "$LOG_DIR" 2>/dev/null || true

if [ "$USE_GZIP" -eq 1 ]; then
    OUT_FILE="$BACKUP_ROOT/pg_${STAMP}.sql.gz"
else
    OUT_FILE="$BACKUP_ROOT/pg_${STAMP}.sql"
fi

echo "=== PostgreSQL backup ==="
echo "Time:     $(date '+%Y-%m-%d %H:%M:%S')"
echo "Database: $DB_NAME @ $DB_HOST:$DB_PORT (user: $DB_USER)"
echo "Output:   $OUT_FILE"

export PGPASSWORD="$DB_PASSWORD"
if [ "$USE_GZIP" -eq 1 ]; then
    pg_dump -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" --no-owner --no-acl | gzip -9 > "$OUT_FILE"
else
    pg_dump -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" --no-owner --no-acl > "$OUT_FILE"
fi
unset PGPASSWORD

if [ ! -s "$OUT_FILE" ]; then
    echo "FAIL: backup file is empty"
    rm -f "$OUT_FILE"
    exit 1
fi

chown magnesium:magnesium "$OUT_FILE" 2>/dev/null || true
SIZE=$(du -h "$OUT_FILE" | cut -f1)

echo "SUCCESS: backup saved ($SIZE)"

if [ "$RETAIN_DAYS" -gt 0 ] 2>/dev/null; then
    DELETED=$(find "$BACKUP_ROOT" -type f \( -name 'pg_*.sql' -o -name 'pg_*.sql.gz' \) -mtime +"$RETAIN_DAYS" -print -delete | wc -l)
    echo "Retention: removed $DELETED file(s) older than ${RETAIN_DAYS} days"
fi

echo ""
echo "Recent backups:"
ls -lht "$BACKUP_ROOT"/pg_* 2>/dev/null | head -5 || true

echo ""
echo "Restore example:"
if [ "$USE_GZIP" -eq 1 ]; then
    echo "  cd $PROJECT_DIR && set -a && source .env && set +a"
    echo "  gunzip -c $OUT_FILE | PGPASSWORD=\"\$DB_PASSWORD\" psql -h $DB_HOST -U $DB_USER -d $DB_NAME"
else
    echo "  cd $PROJECT_DIR && set -a && source .env && set +a"
    echo "  PGPASSWORD=\"\$DB_PASSWORD\" psql -h $DB_HOST -U $DB_USER -d $DB_NAME < $OUT_FILE"
fi
