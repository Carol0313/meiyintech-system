#!/bin/bash
# Verify production runs from /home/magnesium (not /www/wwwroot duplicate).
# Usage: bash deploy/verify_production_path.sh
set -e
echo "=== systemd WorkingDirectory ==="
systemctl show magnesium -p WorkingDirectory --value 2>/dev/null || echo "(magnesium service not found)"

echo ""
echo "=== gunicorn process cwd ==="
pgrep -af gunicorn | head -3 || echo "(no gunicorn)"

echo ""
echo "=== git HEAD (should match origin master) ==="
if [ -d /home/magnesium/magnesium_order_platform/.git ]; then
  cd /home/magnesium/magnesium_order_platform && git log -1 --oneline
else
  echo "MISSING /home/magnesium/magnesium_order_platform"
fi

echo ""
echo "=== /www/wwwroot/magnesium (BT panel path, may be stale copy) ==="
if [ -d /www/wwwroot/magnesium ]; then
  ls -la /www/wwwroot/magnesium | head -8
  if [ -d /www/wwwroot/magnesium/.git ]; then
    cd /www/wwwroot/magnesium && git log -1 --oneline 2>/dev/null || echo "(not a git repo root)"
  elif [ -d /www/wwwroot/magnesium/magnesium_order_platform/.git ]; then
    cd /www/wwwroot/magnesium/magnesium_order_platform && git log -1 --oneline
  else
    echo "No .git under /www/wwwroot/magnesium"
  fi
else
  echo "(directory does not exist)"
fi

echo ""
echo "NOTE: Production must use /home/magnesium/magnesium_order_platform (systemctl magnesium)."
