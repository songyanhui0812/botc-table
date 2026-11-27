#!/bin/bash
set -e
cat > /etc/systemd/system/botc-tunnel.service <<'EOF'
[Unit]
Description=BOTC Cloudflare quick tunnel
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=/usr/local/bin/cloudflared tunnel --url http://127.0.0.1:8777 --no-autoupdate
Restart=always
RestartSec=5
StandardOutput=append:/var/log/botc-tunnel.log
StandardError=append:/var/log/botc-tunnel.log

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now botc-tunnel.service
sleep 12
grep -o "https://[a-z0-9-]*\.trycloudflare\.com" /var/log/botc-tunnel.log | tail -1