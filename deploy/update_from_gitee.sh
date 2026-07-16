#!/bin/bash
# ============================================================
# 镁印制版下单系统 - 服务器更新脚本（从 Gitee 拉取）
# 用法：
#   1. SSH登录服务器
#   2. cd /home/magnesium/magnesium_order_platform
#   3. chmod +x deploy/update_from_gitee.sh
#   4. sudo bash deploy/update_from_gitee.sh
# ============================================================

set -e

PROJECT_DIR="/home/magnesium/magnesium_order_platform"
VENV_DIR="$PROJECT_DIR/venv"

echo "=========================================="
echo "  镁印制版系统 - 服务器更新 (Gitee)"
echo "=========================================="
echo ""

cd "$PROJECT_DIR"

# 确保 magnesium 用户对代码目录可写（避免 deploy/root 拉代码时 static/ 权限拒绝）
if [ "$(id -u)" -eq 0 ]; then
    chown -R magnesium:magnesium "$PROJECT_DIR"
fi

# -------------------- 步骤1：拉取最新代码 --------------------
echo "[1/5] 拉取最新代码（Gitee）..."
if git remote | grep -qx gitee; then
    GIT_REMOTE="gitee"
else
    GIT_REMOTE="origin"
fi
sudo -u magnesium git -C "$PROJECT_DIR" pull "$GIT_REMOTE" master
echo "       代码更新完成"
echo ""

# -------------------- 步骤2：激活虚拟环境并安装依赖 --------------------
echo "[2/5] 安装/更新依赖..."
source "$VENV_DIR/bin/activate"
pip install -r requirements.txt
echo "       依赖更新完成"
echo ""

# -------------------- 步骤3：数据库迁移 --------------------
echo "[3/5] 执行数据库迁移..."
sudo -u magnesium env DJANGO_DEBUG=False bash -lc "
  cd '$PROJECT_DIR'
  set -a && source .env && set +a
  '$VENV_DIR/bin/python' manage.py migrate --noinput
"
echo "       数据库迁移完成"
echo ""

# -------------------- 步骤4：收集静态文件 --------------------
echo "[4/5] 收集静态文件..."
sudo chown -R magnesium:magnesium static staticfiles 2>/dev/null || true
sudo -u magnesium env DJANGO_DEBUG=False bash -lc "
  cd '$PROJECT_DIR'
  set -a && source .env && set +a
  '$VENV_DIR/bin/python' manage.py collectstatic --noinput
"
echo "       静态文件收集完成"
echo ""

# -------------------- 步骤4.5：备案模板与图标检查 --------------------
echo "[4.5/5] 检查备案模板与公安图标..."
for tpl in templates/partials/beian_links.html templates/base.html templates/registration/login.html; do
  if [ -f "$tpl" ]; then
    echo "       OK: $tpl"
  else
    echo "       WARN: missing $tpl"
  fi
done
if [ -f static/images/beian/mps-icon.png ]; then
  echo "       OK: static/images/beian/mps-icon.png"
else
  echo "       WARN: static/images/beian/mps-icon.png missing"
fi
echo ""

# -------------------- 步骤5：重启服务 --------------------
echo "[5/5] 重启服务..."
systemctl restart magnesium
systemctl reload nginx
echo "       服务重启完成"
echo ""

echo "=========================================="
echo "  更新完成！"
echo "=========================================="
echo ""
echo "  访问地址：https://www.zhibanhome.com"
echo ""
echo "  全量重部署（7月2日功能）：sudo bash deploy/redeploy_july2.sh"
echo "  备案验证：sudo bash deploy/fix_login_static.sh"
echo "  登录页应显示：沪ICP备2023003293号-3 | 沪公网安备31011202022766号"
echo ""
echo "  常用命令："
echo "    查看状态：sudo systemctl status magnesium"
echo "    查看日志：sudo tail -f /var/log/gunicorn/magnesium_error.log"
echo ""
