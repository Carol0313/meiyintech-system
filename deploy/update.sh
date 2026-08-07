#!/usr/bin/env bash
# ============================================================
# 镁印制版下单系统 · 一键部署脚本
# 用法（Xshell，deploy 账号）：
#     cd /www/wwwroot/zhibanhome && bash deploy/update.sh
#
# 注意：
#   - 必须直接用 deploy 账号运行本脚本，【不要】用 sudo 运行整个脚本
#     （sudo 跑 git 会把 .git 属主污染成 root，之后 pull 全部失败）；
#   - 脚本内部只在 chown 时使用 sudo，git/python 全部以 deploy 身份执行；
#   - 脚本结束后，请自行去宝塔面板重启 Python 项目 zhibanhome。
# ============================================================
set -e

PROJECT_DIR="/www/wwwroot/zhibanhome"
cd "$PROJECT_DIR"

if [ "$(id -un)" = "root" ]; then
    echo "❌ 请不要用 root 或 sudo 运行本脚本，请切换 deploy 账号后直接执行：bash deploy/update.sh"
    exit 1
fi

echo "==> ① 修复 .git 属主（如提示输入密码，请输入 deploy 的 sudo 密码）"
sudo chown -R deploy:deploy .git

echo "==> ② 拉取最新代码（裸跑 git，不加 sudo）"
if ! git pull origin master; then
    echo "    pull 失败，整树修复属主后重试一次…"
    sudo chown -R deploy:deploy "$PROJECT_DIR"
    # gunicorn 工作进程需要写上传文件和日志，这两个目录必须归还 www
    sudo chown -R www:www "$PROJECT_DIR/media" "$PROJECT_DIR/logs" 2>/dev/null || true
    git pull origin master
fi

echo "==> ③ 当前版本（请核对是否与预期提交一致）"
git log --oneline -1

echo "==> ④ 应用数据库迁移"
source venv/bin/activate
python manage.py migrate

echo ""
echo "✅ 部署完成！最后一步：请去宝塔面板重启 Python 项目 zhibanhome。"
