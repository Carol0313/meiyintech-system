#!/bin/bash
# ???? .env ?? PostgreSQL ?????? PostgreSQL ????
# ??: cd /home/magnesium/magnesium_order_platform && sudo bash deploy/fix_env_db.sh

set -e

PROJECT_DIR="/home/magnesium/magnesium_order_platform"
ENV_FILE="$PROJECT_DIR/.env"
DB_PASS='CHANGE_ME_DB_PASSWORD'

cd "$PROJECT_DIR"

if [ ! -f "$ENV_FILE" ]; then
    echo "??: ??? $ENV_FILE"
    exit 1
fi

cp "$ENV_FILE" "${ENV_FILE}.bak.$(date +%Y%m%d%H%M%S)"

set_kv() {
    local key="$1"
    local val="$2"
    if grep -q "^${key}=" "$ENV_FILE"; then
        sed -i "s|^${key}=.*|${key}=${val}|" "$ENV_FILE"
    else
        echo "${key}=${val}" >> "$ENV_FILE"
    fi
}

echo "=== ?? .env ?????????????? systemd ???==="
set_kv DB_ENGINE postgresql
set_kv DB_NAME magnesium_order_db
set_kv DB_USER magnesium_user
set_kv DB_PASSWORD "\"${DB_PASS}\""
set_kv DB_HOST localhost
set_kv DB_PORT 5432

chown magnesium:magnesium "$ENV_FILE"
chmod 640 "$ENV_FILE"

echo "=== ?? PostgreSQL ???? ==="
sudo -u postgres psql -c "ALTER USER magnesium_user WITH PASSWORD '${DB_PASS}';" 2>/dev/null || \
sudo -u postgres psql -c "CREATE USER magnesium_user WITH PASSWORD '${DB_PASS}';" 2>/dev/null || true

echo "=== ??????? ==="
DB_NAME=magnesium_order_db
if ! PGPASSWORD="$DB_PASS" psql -h localhost -U magnesium_user -d "$DB_NAME" -c "SELECT 1;" >/dev/null 2>&1; then
    if PGPASSWORD="$DB_PASS" psql -h localhost -U magnesium_user -d magnesium_db -c "SELECT 1;" >/dev/null 2>&1; then
        DB_NAME=magnesium_db
        set_kv DB_NAME magnesium_db
        echo "?????: magnesium_db"
    else
        echo "?????????????:"
        PGPASSWORD="$DB_PASS" psql -h localhost -U magnesium_user -d magnesium_order_db -c "SELECT 1;" || true
        exit 1
    fi
else
    echo "??? magnesium_order_db: OK"
fi

echo "=== Django ????? ==="
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    source venv/bin/activate
    set -a && source '$ENV_FILE' && set +a
    python manage.py check --database default
"

echo "=== ?? Gunicorn ==="
systemctl restart magnesium
sleep 2

if systemctl is-active magnesium >/dev/null; then
    echo ""
    echo "=== ?????? https://www.zhibanhome.com ==="
else
    journalctl -u magnesium -n 20 --no-pager
    exit 1
fi

grep -E '^DB_' "$ENV_FILE"
