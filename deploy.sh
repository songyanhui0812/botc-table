#!/usr/bin/env bash
# 腾讯云 / Ubuntu 一键部署：解压本项目后执行
#   HOST_KEY='你的口令' bash deploy.sh
set -e

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
PORT="${PORT:-8777}"
HOST_KEY="${HOST_KEY:-}"

if [ -z "$HOST_KEY" ]; then
  echo "用法：HOST_KEY='你的说书人口令' bash deploy.sh"
  exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "缺少 python3，先执行：apt update && apt install -y python3 unzip"
  exit 1
fi

cat > /etc/systemd/system/botc.service <<EOF
[Unit]
Description=BOTC table server
After=network.target

[Service]
WorkingDirectory=${APP_DIR}
Environment=HOST_KEY=${HOST_KEY}
Environment=PORT=${PORT}
ExecStart=/usr/bin/python3 -m player.server --port ${PORT} --panel examples/night_panel.html
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable botc >/dev/null 2>&1 || true
systemctl restart botc

sleep 1
if systemctl is-active --quiet botc; then
  IP="$(hostname -I | awk '{print $1}')"
  echo "部署完成："
  echo "  说书人： http://${IP}:${PORT}/host"
  echo "  玩家：   http://${IP}:${PORT}/"
  echo "  口令：   ${HOST_KEY}"
  echo "（记得在腾讯云控制台「防火墙」放行 TCP ${PORT}）"
else
  echo "启动失败，查看日志：journalctl -u botc -n 50 --no-pager"
  exit 1
fi
