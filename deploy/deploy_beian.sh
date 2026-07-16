#!/bin/bash
# Deploy ICP/PSB filing footer (templates + icon + collectstatic + restart)
# Usage: cd /home/magnesium/magnesium_order_platform && sudo bash deploy/deploy_beian.sh
set -euo pipefail

PROJECT_DIR="/home/magnesium/magnesium_order_platform"
VENV_PY="$PROJECT_DIR/venv/bin/python"

cd "$PROJECT_DIR"

echo "=========================================="
echo "  Beian (ICP/PSB) deploy"
echo "=========================================="

echo ""
echo "[1/5] git pull..."
git pull origin master
echo "HEAD: $(git log -1 --oneline)"

echo ""
echo "[2/5] check templates and icon..."
for f in templates/partials/beian_links.html templates/base.html templates/registration/login.html; do
  [ -f "$f" ] || { echo "ERROR: missing $f"; exit 1; }
  echo "  OK: $f"
done
[ -f static/images/beian/mps-icon.png ] || { echo "ERROR: missing static/images/beian/mps-icon.png"; exit 1; }
echo "  OK: static/images/beian/mps-icon.png"

echo ""
echo "[3/5] collectstatic..."
chown magnesium:magnesium .env 2>/dev/null || true
chmod 600 .env 2>/dev/null || true
chown -R magnesium:magnesium static staticfiles 2>/dev/null || true
sudo -u magnesium env DJANGO_DEBUG=False bash -lc "
  cd '$PROJECT_DIR'
  set -a && source .env && set +a
  '$VENV_PY' manage.py collectstatic --noinput
"

echo ""
echo "[4/5] restart Gunicorn..."
systemctl restart magnesium
sleep 2
systemctl is-active magnesium

echo ""
echo "[5/5] verify..."
if [ -f deploy/fix_login_static.sh ]; then
  bash deploy/fix_login_static.sh || true
fi

echo ""
echo "=========================================="
echo "  DONE. Open in incognito:"
echo "  https://www.zhibanhome.com/login/"
echo "  Footer should show ICP + PSB filing links"
echo "=========================================="
