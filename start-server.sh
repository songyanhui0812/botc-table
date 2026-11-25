#!/data/data/com.termux/files/usr/bin/bash
# 安卓 Termux / Linux / macOS：启动玩家端，并打印带 key 的说书人入口
cd "$(dirname "$0")" || exit 1
python3 -m player.server --port "${PORT:-8777}" --panel examples/night_panel.html
