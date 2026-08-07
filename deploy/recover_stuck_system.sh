#!/bin/bash
# 系统卡住 / 全站无响应 / 上传一直转圈 — 紧急恢复
# 用法: cd /home/magnesium/magnesium_order_platform && sudo bash deploy/recover_stuck_system.sh

set -euo pipefail

PROJECT_DIR="/home/magnesium/magnesium_order_platform"
ENV_FILE="$PROJECT_DIR/.env"
VENV_PY="$PROJECT_DIR/venv/bin/python"

cd "$PROJECT_DIR"

echo "========== [1/6] 检查 Gunicorn =========="
if systemctl is-active magnesium >/dev/null 2>&1; then
    echo "magnesium: running"
else
    echo "magnesium: NOT running — will restart"
fi

echo ""
echo "========== [2/6] 释放卡住的上传任务槽 / 重置超时任务 =========="
sudo -u magnesium bash -lc "
    cd '$PROJECT_DIR'
    set -a && source '$ENV_FILE' && set +a
    '$VENV_PY' manage.py shell -c \"
from django.core.cache import cache
from django.utils import timezone
from datetime import timedelta
from apps.orders.models import OrderUploadTask

# 清理 Redis 上传槽（worker 崩溃后可能泄漏）
for i in range(8):
    cache.delete(f'upload:slot:{i}')

cutoff = timezone.now() - timedelta(minutes=10)
stuck = OrderUploadTask.objects.filter(status='processing', updated_at__lt=cutoff)
n = stuck.update(status='pending')
print(f'Reset {n} stuck processing tasks to pending')

pending = OrderUploadTask.objects.filter(status='pending').count()
proc = OrderUploadTask.objects.filter(status='processing').count()
print(f'Upload tasks: pending={pending} processing={proc}')
\"
"

echo ""
echo "========== [3/6] 检查内存 / 磁盘 =========="
free -h | head -2 || true
df -h / /home 2>/dev/null | tail -2 || df -h | tail -3

echo ""
echo "========== [4/6] 重启 Gunicorn =========="
systemctl restart magnesium
sleep 3
systemctl is-active magnesium || {
    echo "FAIL: magnesium did not start"
    journalctl -u magnesium -n 40 --no-pager
    exit 1
}
echo "magnesium: restarted OK"

echo ""
echo "========== [5/6] 本机探测 =========="
CODE=$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: www.zhibanhome.com' --max-time 15 http://127.0.0.1:8000/login/ || echo "000")
echo "GET /login/ -> HTTP $CODE"
if [ "$CODE" != "200" ]; then
    echo "WARN: login page not 200"
    tail -30 logs/gunicorn/magnesium_error.log 2>/dev/null || true
fi

echo ""
echo "========== [6/6] 最近错误日志 =========="
tail -15 logs/gunicorn/magnesium_error.log 2>/dev/null || echo "(no gunicorn error log)"

echo ""
echo "DONE — 请浏览器强制刷新 (Ctrl+F5) 后重试"
echo "若仍卡住，把上面全部输出复制发给开发人员"
