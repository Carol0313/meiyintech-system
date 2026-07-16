@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ========================================
echo   镁印制版下单系统 - 自动化测试
echo ========================================
echo.

set DJANGO_SETTINGS_MODULE=magnesium_order_platform.settings_test
set DJANGO_SECRET_KEY=test-secret-key-for-unit-tests-only-32chars!!

python manage.py test ^
  apps.common.tests_legal_pages ^
  apps.accounts.tests ^
  apps.merchant_platform.tests_permissions ^
  apps.orders.tests_delivery_fee ^
  apps.orders.tests_models ^
  apps.orders.tests_kuaidi100 ^
  utils.tests_customer_defaults ^
  utils.tests_order_edit_policy ^
  utils.tests_factory_access ^
  utils.tests_credit ^
  utils.tests_scale_ratio ^
  --verbosity=2

if %ERRORLEVEL% EQU 0 (
    echo.
    echo [通过] 全部测试通过
) else (
    echo.
    echo [失败] 存在未通过的测试，请查看上方输出
    exit /b 1
)
