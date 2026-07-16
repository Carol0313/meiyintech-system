#!/bin/bash
# One-shot production restore: pull code, verify DB, restart services, run smoke tests.
# Usage: cd /home/magnesium/magnesium_order_platform && sudo bash deploy/restore_production_site.sh
set -u

PROJECT_DIR="/home/magnesium/magnesium_order_platform"
ENV_FILE="$PROJECT_DIR/.env"
NGINX_BIN="/www/server/nginx/sbin/nginx"
VENV="$PROJECT_DIR/venv"
FAIL=0
PASS=0

pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }

reload_nginx() {
    if [ -x "$NGINX_BIN" ]; then
        "$NGINX_BIN" -t && "$NGINX_BIN" -s reload && pass "Baota nginx reloaded" && return 0
    fi
    if systemctl is-active nginx >/dev/null 2>&1; then
        nginx -t && systemctl reload nginx && pass "systemd nginx reloaded" && return 0
    fi
    fail "nginx reload skipped (run Baota panel reload manually)"
    return 1
}

cd "$PROJECT_DIR" || { echo "FAIL: cannot cd $PROJECT_DIR"; exit 1; }

echo "=========================================="
echo "  restore_production_site.sh"
echo "  $(date -Iseconds 2>/dev/null || date)"
echo "=========================================="

echo ""
echo "=== [1/8] git pull (origin master) ==="
if git pull origin master; then
    pass "git pull"
    echo "  HEAD: $(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
else
    fail "git pull"
fi

echo ""
echo "=== [2/8] PostgreSQL active ==="
if [ -f "$ENV_FILE" ]; then
    set -a
    # shellcheck disable=SC1090
    source "$ENV_FILE"
    set +a
fi
if systemctl is-active postgresql >/dev/null 2>&1 || systemctl is-active postgresql-*.service >/dev/null 2>&1; then
    pass "postgresql service active"
else
    fail "postgresql service not active"
fi
if [ -n "${DB_PASSWORD:-}" ] && [ -n "${DB_NAME:-}" ] && [ -n "${DB_USER:-}" ]; then
    if PGPASSWORD="$DB_PASSWORD" psql -h "${DB_HOST:-127.0.0.1}" -U "$DB_USER" -d "$DB_NAME" -c "SELECT 1 AS ok;" >/dev/null 2>&1; then
        pass "database connection"
    else
        fail "database connection"
    fi
else
    fail "DB_* vars missing in .env"
fi

echo ""
echo "=== [3/8] Python syntax / imports ==="
if "$VENV/bin/python" -m py_compile \
    utils/delivery_fee.py \
    utils/order_spec_catalog.py \
    utils/customer_media_urls.py \
    apps/customer_platform/views.py \
    apps/orders/models.py; then
    pass "py_compile"
else
    fail "py_compile"
fi

echo ""
echo "=== [4/8] migrate (noinput) ==="
if sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    set -a && source '$ENV_FILE' && set +a
    '$VENV/bin/python' manage.py migrate --noinput
"; then
    pass "migrate"
else
    fail "migrate"
fi

echo ""
echo "=== [5/8] restart magnesium (Gunicorn) ==="
if systemctl restart magnesium; then
    sleep 3
    if systemctl is-active magnesium >/dev/null 2>&1; then
        pass "magnesium active"
    else
        fail "magnesium not active after restart"
        journalctl -u magnesium -n 20 --no-pager || true
    fi
else
    fail "systemctl restart magnesium"
fi

echo ""
echo "=== [6/8] reload nginx ==="
reload_nginx || true

echo ""
echo "=== [7/8] on-disk template version ==="
UI=$(grep -o 'PLACE_ORDER_UI_VERSION: [^ ]*' templates/customer/place_order.html 2>/dev/null | head -1 | awk '{print $2}' || echo unknown)
echo "  template UI: $UI"
if [ "$UI" = "20260703-v11" ]; then
    pass "place_order template v11 on disk"
else
    fail "expected 20260703-v11 on disk, got $UI"
fi

echo ""
echo "=== [8/8] smoke tests ==="

if [ -x "$PROJECT_DIR/deploy/verify_frontend_backend.sh" ]; then
    echo "--- verify_frontend_backend.sh ---"
    bash "$PROJECT_DIR/deploy/verify_frontend_backend.sh" || fail "verify_frontend_backend"
else
    fail "verify_frontend_backend.sh missing"
fi

if [ -f "$PROJECT_DIR/deploy/verify_factory_routing.sh" ]; then
    echo "--- verify_factory_routing.sh ---"
    bash "$PROJECT_DIR/deploy/verify_factory_routing.sh" || fail "verify_factory_routing"
fi

if [ -f "$PROJECT_DIR/deploy/diagnose_place_order_get.py" ]; then
    echo "--- diagnose_place_order_get.py ---"
    if sudo -u magnesium bash -lc "
        cd '$PROJECT_DIR'
        set -a && source '$ENV_FILE' && set +a
        '$VENV/bin/python' deploy/diagnose_place_order_get.py
    "; then
        pass "diagnose_place_order_get"
    else
        fail "diagnose_place_order_get"
    fi
fi

if [ -f "$PROJECT_DIR/deploy/simulate_order_submit.py" ]; then
    echo "--- simulate_order_submit.py ---"
    if sudo -u magnesium bash -lc "
        cd '$PROJECT_DIR'
        set -a && source '$ENV_FILE' && set +a
        '$VENV/bin/python' deploy/simulate_order_submit.py
    "; then
        pass "simulate_order_submit"
    else
        fail "simulate_order_submit"
    fi
fi

echo ""
echo "=== bare domain check (optional) ==="
for host in zhibanhome.com www.zhibanhome.com; do
    code=$(curl -sk -o /dev/null -w '%{http_code}' "https://${host}/customer/place-order/api/build-info/" || echo "000")
    echo "  https://${host}/build-info -> HTTP $code"
    if [ "$code" = "200" ]; then
        pass "build-info $host"
    else
        fail "build-info $host HTTP $code"
    fi
done

echo ""
echo "=========================================="
echo "  SUMMARY: PASS=$PASS FAIL=$FAIL"
if [ "$FAIL" -eq 0 ]; then
    echo "  RESULT: ALL CHECKS PASSED"
    echo ""
    echo "  Browser: https://zhibanhome.com/customer/place-order/"
    echo "  Expect badge: 20260703-v11 + build-info git HEAD"
    echo "  Hard refresh: Ctrl+Shift+R if old JS cached"
    exit 0
fi
echo "  RESULT: SOME CHECKS FAILED"
echo "  Send output + tail logs/error.log to developer"
exit 1
