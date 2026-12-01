#!/usr/bin/env bash
# 宿主机 systemd timer 每 2 秒调用一次；只有面板写了 trigger 才真正更新。
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$APP_DIR"
[ -f update-trigger/update ] || exit 0
rm -f update-trigger/update

# 先让容器里的 HTTP 响应发出去，再重建容器
sleep 3

echo "[botc-update] fetching origin/main"
git fetch origin main --prune
git reset --hard origin/main

echo "[botc-update] rebuilding and restarting container"
docker compose up -d --build
echo "[botc-update] done"
