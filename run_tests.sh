#!/usr/bin/env bash
# ??? CI ?????????? PostgreSQL / Redis / OSS?
set -euo pipefail
cd "$(dirname "$0")"

export DJANGO_SETTINGS_MODULE=magnesium_order_platform.settings_test
export DJANGO_SECRET_KEY="${DJANGO_SECRET_KEY:-test-secret-key-for-unit-tests-only-32chars!!}"

echo "========================================"
echo "  ???????? - ?????"
echo "========================================"

python manage.py test \
  apps.common.tests_legal_pages \
  apps.accounts.tests \
  apps.merchant_platform.tests_permissions \
  apps.orders.tests_delivery_fee \
  apps.orders.tests_models \
  apps.orders.tests_kuaidi100 \
  utils.tests_customer_defaults \
  utils.tests_order_edit_policy \
  utils.tests_factory_access \
  utils.tests_credit \
  utils.tests_scale_ratio \
  --verbosity=2

echo ""
echo "[??] ??????"
