#!/bin/bash
# Quick read-only data check via PostgreSQL (no Python encoding issues)
set -euo pipefail
PROJECT_DIR="/home/magnesium/magnesium_order_platform"
cd "$PROJECT_DIR"
set -a && source .env && set +a

echo "========== PostgreSQL data check (read-only, nothing deleted) =========="
PGPASSWORD="$DB_PASSWORD" psql -h "${DB_HOST:-127.0.0.1}" -U "$DB_USER" -d "$DB_NAME" <<'SQL'
SELECT 'submitted_orders' AS metric, COUNT(*)::text AS value
FROM orders_order WHERE is_submitted = true
UNION ALL
SELECT 'all_orders', COUNT(*)::text FROM orders_order
UNION ALL
SELECT 'users', COUNT(*)::text FROM accounts_user
UNION ALL
SELECT 'merchants', COUNT(*)::text FROM accounts_merchant;

SELECT name, invite_code, status,
       (SELECT COUNT(*) FROM orders_order o WHERE o.merchant_id = m.id AND o.is_submitted) AS orders,
       (SELECT COUNT(*) FROM accounts_customerprofile c WHERE c.merchant_id = m.id) AS customers
FROM accounts_merchant m
ORDER BY orders DESC;

SELECT 'product_specs_total' AS metric, COUNT(*)::text AS value FROM products_productspec
UNION ALL
SELECT 'product_specs_active', COUNT(*)::text FROM products_productspec WHERE is_active = true
UNION ALL
SELECT 'product_specs_platform_preset', COUNT(*)::text FROM products_productspec WHERE is_platform_preset = true
UNION ALL
SELECT 'product_specs_merchant_custom', COUNT(*)::text FROM products_productspec WHERE is_platform_preset = false AND merchant_id IS NOT NULL
UNION ALL
SELECT 'order_items', COUNT(*)::text FROM orders_orderitem;

SELECT product_name, material, thickness, unit_price, is_active, is_platform_preset
FROM products_productspec
ORDER BY product_name, material, thickness
LIMIT 15;
SQL

echo ""
echo "If submitted_orders is ~60 and product_specs_total is ~55, your data is SAFE."
echo "Products: merchant backend -> ???? (uses platform presets + merchant overrides)."
