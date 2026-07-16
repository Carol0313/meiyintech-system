#!/bin/bash
# Install daily PostgreSQL backup cron job (03:00 server time).
#
# Usage:
#   cd /home/magnesium/magnesium_order_platform && sudo bash deploy/setup_backup_cron.sh
#
# Remove cron job:
#   sudo bash deploy/setup_backup_cron.sh --remove

set -euo pipefail

PROJECT_DIR="/home/magnesium/magnesium_order_platform"
BACKUP_SCRIPT="$PROJECT_DIR/deploy/backup_postgresql.sh"
LOG_FILE="$PROJECT_DIR/logs/backup.log"
CRON_TAG="magnesium_order_platform_pg_backup"

# Daily at 03:00
CRON_SCHEDULE="0 3 * * *"
CRON_LINE="$CRON_SCHEDULE /bin/bash $BACKUP_SCRIPT >> $LOG_FILE 2>&1 # $CRON_TAG"

if [ ! -f "$BACKUP_SCRIPT" ]; then
    echo "FAIL: $BACKUP_SCRIPT not found"
    exit 1
fi

chmod +x "$BACKUP_SCRIPT"

if [ "${1:-}" = "--remove" ]; then
    tmp=$(mktemp)
    crontab -l 2>/dev/null | grep -v "$CRON_TAG" > "$tmp" || true
    crontab "$tmp"
    rm -f "$tmp"
    echo "Removed cron job tagged: $CRON_TAG"
    exit 0
fi

mkdir -p "$PROJECT_DIR/logs"
chown magnesium:magnesium "$PROJECT_DIR/logs" 2>/dev/null || true

tmp=$(mktemp)
crontab -l 2>/dev/null | grep -v "$CRON_TAG" > "$tmp" || true
echo "$CRON_LINE" >> "$tmp"
crontab "$tmp"
rm -f "$tmp"

echo "=== Cron installed ==="
echo "$CRON_LINE"
echo ""
echo "Current crontab:"
crontab -l | grep "$CRON_TAG" || true
echo ""
echo "Log file: $LOG_FILE"
echo "Test now:  sudo bash $BACKUP_SCRIPT"
echo "Remove:    sudo bash $0 --remove"
