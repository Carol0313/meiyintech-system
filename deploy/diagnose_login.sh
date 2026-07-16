#!/bin/bash
# Diagnose customer login issue by phone.
# Usage: sudo bash deploy/diagnose_login.sh 13812345678
# With password test: sudo bash deploy/diagnose_login.sh 13812345678 mypassword

set -e
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
LOGIN_ID="$1"
PASSWORD="$2"

if [ -z "$LOGIN_ID" ]; then
    echo "Usage: sudo bash deploy/diagnose_login.sh <phone_or_username> [password]"
    exit 1
fi

cd "$PROJECT_DIR"

if [ -n "$PASSWORD" ]; then
    sudo -u magnesium bash -lc "
        cd '$PROJECT_DIR'
        source venv/bin/activate
        set -a && source .env && set +a
        python manage.py diagnose_user '$LOGIN_ID' --password '$PASSWORD'
    "
else
    sudo -u magnesium bash -lc "
        cd '$PROJECT_DIR'
        source venv/bin/activate
        set -a && source .env && set +a
        python manage.py diagnose_user '$LOGIN_ID'
    "
fi
