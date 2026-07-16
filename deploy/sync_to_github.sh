#!/bin/bash
# Push latest code from Gitee to GitHub (run on a machine that can reach github.com)
#
# One-time setup on server:
#   git remote add github https://github.com/Carol0313/meiyintech-system.git
#   # or with token:
#   git remote add github https://<TOKEN>@github.com/Carol0313/meiyintech-system.git
#
# Usage:
#   cd /home/magnesium/magnesium_order_platform
#   sudo -u deploy bash deploy/sync_to_github.sh

set -euo pipefail

PROJECT_DIR="/home/magnesium/magnesium_order_platform"
GITHUB_REMOTE="${GITHUB_REMOTE:-github}"
GITHUB_BRANCH="${GITHUB_BRANCH:-master}"
GITEE_REMOTE="${GITEE_REMOTE:-gitee}"

cd "$PROJECT_DIR"

if ! git remote get-url "$GITHUB_REMOTE" >/dev/null 2>&1; then
    echo "FAIL: remote '$GITHUB_REMOTE' not found."
    echo "Add it: git remote add github https://github.com/Carol0313/meiyintech-system.git"
    exit 1
fi

echo "=== [1/3] Pull latest from Gitee ==="
git fetch "$GITEE_REMOTE" "$GITHUB_BRANCH"
git checkout "$GITHUB_BRANCH"
git pull "$GITEE_REMOTE" "$GITHUB_BRANCH"

echo "=== [2/3] Test GitHub connectivity ==="
if ! git ls-remote "$GITHUB_REMOTE" HEAD >/dev/null 2>&1; then
    echo "FAIL: cannot reach GitHub from this machine (network/firewall)."
    echo "Try: Gitee repo -> Settings -> Mirror sync to GitHub, or push from your local PC with VPN."
    exit 1
fi

echo "=== [3/3] Push to GitHub ==="
git push -u "$GITHUB_REMOTE" "${GITHUB_BRANCH}:${GITHUB_BRANCH}"

echo "SUCCESS: synced to GitHub ($(git rev-parse --short HEAD))"
