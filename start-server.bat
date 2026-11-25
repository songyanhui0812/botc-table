@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动血染钟楼玩家端...
echo.
echo 说书人入口： http://127.0.0.1:8777/host
echo 口令会打印在下面的窗口里（第一次随机生成后保存在 .host_key，之后不变）。
echo.
python -m player.server --port 8777 --panel examples\night_panel.html
pause
