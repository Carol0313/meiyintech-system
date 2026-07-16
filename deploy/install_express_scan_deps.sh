#!/bin/bash
# Install system deps for express label barcode scan (pyzbar).
# Usage: cd /home/magnesium/magnesium_order_platform && sudo bash deploy/install_express_scan_deps.sh

set -euo pipefail

PROJECT_DIR="/home/magnesium/magnesium_order_platform"
VENV_DIR="$PROJECT_DIR/venv"
PIP="$VENV_DIR/bin/pip"

echo "=== [1/3] System library (zbar) ==="
if command -v apt-get >/dev/null 2>&1; then
    apt-get update -qq
    apt-get install -y libzbar0
elif command -v yum >/dev/null 2>&1; then
    yum install -y zbar
else
    echo "WARN: install libzbar manually (apt: libzbar0 / yum: zbar)"
fi

echo "=== [2/3] Fix venv permissions + install pyzbar ==="
if [ ! -x "$PIP" ]; then
    echo "FAIL: $PIP not found"
    exit 1
fi

# venv may be owned by root after sudo pip; restore magnesium ownership
chown -R magnesium:magnesium "$VENV_DIR"
chmod -R u+rwX "$VENV_DIR"

sudo -u magnesium env PIP_NO_CACHE_DIR=1 "$PIP" install 'pyzbar>=0.1.9'

echo "=== [3/3] Verify ==="
sudo -u magnesium "$VENV_DIR/bin/python" -c "from pyzbar.pyzbar import decode; print('pyzbar OK')"

echo ""
echo "SUCCESS: express label scan ready."
echo "Optional OCR: apt install tesseract-ocr tesseract-ocr-chi-sim"
echo "              sudo -u magnesium $PIP install pytesseract"
echo "Then: sudo systemctl restart magnesium"
