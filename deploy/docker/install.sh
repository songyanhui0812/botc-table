#!/usr/bin/env bash
# 在服务器仓库根目录执行：
#   sudo bash deploy/docker/install.sh
# 或非交互：
#   sudo env HOST_KEY='你的说书人口令' bash deploy/docker/install.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$APP_DIR"

if ! command -v docker >/dev/null 2>&1; then
  echo "缺少 docker，先安装 Docker Engine"
  exit 1
fi
if ! docker compose version >/dev/null 2>&1; then
  echo "缺少 docker compose 插件（docker compose version 失败）"
  exit 1
fi

mkdir -p update-trigger
chmod +x deploy/docker/botc-update.sh

if [ ! -f .env ]; then
  key="${HOST_KEY:-}"
  if [ -z "$key" ]; then
    read -r -p "说书人口令 HOST_KEY: " key
  fi
  if [ -z "$key" ]; then
    echo "HOST_KEY 不能为空"
    exit 1
  fi
  printf 'HOST_KEY=%s\n' "$key" > .env
  chmod 600 .env
  echo "已写入 .env（HOST_KEY 已保存，注意不要提交）"
fi

sed "s|__APP_DIR__|${APP_DIR}|g" deploy/docker/botc-update.service > /etc/systemd/system/botc-update.service
chmod 0644 /etc/systemd/system/botc-update.service
install -m 0644 deploy/docker/botc-update.timer /etc/systemd/system/botc-update.timer
systemctl daemon-reload
systemctl enable --now botc-update.timer

docker compose up -d --build

echo
echo "部署完成："
echo "  容器：botc，宿主机监听 127.0.0.1:3008"
echo "  nginx upstream：http://127.0.0.1:3008"
echo "  更新：git push 后在主持人页面点「更新服务器」"
echo "  更新日志：journalctl -u botc-update.service -f"
echo "  容器日志：docker logs -f botc"
