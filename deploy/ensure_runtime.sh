#!/bin/bash
# ?? Gunicorn ?????????? systemd ??????? 502?
# ??: sudo bash deploy/ensure_runtime.sh

set -e

PROJECT_DIR="/home/magnesium/magnesium_order_platform"
RUN_USER="magnesium"
DEPLOY_USER="deploy"
SERVICE_NAME="magnesium"

echo "=== ??????????? ==="

if ! id "$RUN_USER" &>/dev/null; then
    echo "?????? $RUN_USER ..."
    useradd -m -d /home/magnesium -s /bin/bash "$RUN_USER"
fi

mkdir -p "$PROJECT_DIR/logs/gunicorn" "$PROJECT_DIR/media" "$PROJECT_DIR/staticfiles"

if id "$DEPLOY_USER" &>/dev/null; then
    echo "???????? $DEPLOY_USER:$RUN_USER ..."
    chown -R "$DEPLOY_USER:$RUN_USER" "$PROJECT_DIR"
    chmod -R u+rwX,g+rX,o+rX "$PROJECT_DIR"
else
    echo "?????? $DEPLOY_USER ??"
fi

chown -R "$RUN_USER:$RUN_USER" "$PROJECT_DIR/logs" "$PROJECT_DIR/media"
chmod -R u+rwX "$PROJECT_DIR/logs" 2>/dev/null || true

if [ -f "$PROJECT_DIR/.env" ]; then
    chown "$RUN_USER:$RUN_USER" "$PROJECT_DIR/.env"
    chmod 640 "$PROJECT_DIR/.env"
    if id "$DEPLOY_USER" &>/dev/null; then
        usermod -aG "$RUN_USER" "$DEPLOY_USER" 2>/dev/null || true
    fi
fi

cp "$PROJECT_DIR/deploy/magnesium.service" "/etc/systemd/system/${SERVICE_NAME}.service"
systemctl daemon-reload
systemctl enable "$SERVICE_NAME"

echo "=== ?? ==="
