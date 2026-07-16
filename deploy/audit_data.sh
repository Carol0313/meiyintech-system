#!/bin/bash
# Full data audit on server
set -euo pipefail
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
VENV_PY="$PROJECT_DIR/venv/bin/python"
cd "$PROJECT_DIR"
sudo -u magnesium env DJANGO_DEBUG=False bash -lc "
    cd '$PROJECT_DIR'
    set -a && source .env && set +a
    '$VENV_PY' manage.py audit_production_data
"
