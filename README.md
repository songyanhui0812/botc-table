# 血染钟楼 · 说书人魔典

在线说书人面板 + 玩家端，跑在浏览器里，手机可用。

- 说书人：`/host` —— 发牌、行动顺序、标记、话术板、对局记录、大厅管理
- 玩家：`/` —— 扫码落座、抽身份牌、查看角色与夜晚顺序、死亡/死亡票状态

数据（角色、夜晚顺序、相克规则）来自姊妹仓库 [botc-crawler](https://github.com/songyanhui0812/botc-crawler)。

本仓库只提交**构建产物** `examples/night_panel.html` 和三个小 JSON 快照；重建面板需要爬虫产出的 `data/roles.jsonl` 与 `data/scripts/`（见文末「数据更新」）。只跑服务器不需要这些。

## 目录

| 路径 | 作用 |
| --- | --- |
| `panel/` | 说书人面板模板、夜晚顺序纯逻辑（`night_logic.js`）与构建脚本（生成单文件 HTML） |
| `player/` | 玩家端 + 大厅服务器（纯标准库 HTTP，二维码用 vendor/segno） |
| `deploy/` | 服务器面板「更新服务器」：systemd 拉取重启 / Docker 宿主机 timer 重建 |
| `engine/` | 规则计算：配比、夜晚顺序、相克、标记文本 |
| `scriptjson/` | 社区剧本 JSON 解析 |
| `data/` | 三个小快照（`index.json` / `night_order.json` / `jinx.json`）；完整数据由 crawler 仓库产出 |
| `examples/night_panel.html` | 构建产出的单文件面板（服务器直接返回它） |

## 本地运行

```bash
# 直接跑（面板已构建好，开箱即用）
python -m player.server

# 或者先重建面板（需要 crawler 数据，见文末）
python -m panel build --script 暗流涌动 --players 9 --seed 3 --out examples/night_panel.html

# 说书人：http://127.0.0.1:8777/host   口令见终端或 .host_key
# 玩家：  http://127.0.0.1:8777/
```

Windows 可直接双击 `start-server.bat`。

## 测试

```bash
python -m unittest discover -s tests
```

## 部署（Docker）

服务器需要 Docker Engine + Compose 插件，宿主机 nginx 反代到 `127.0.0.1:3008`。

```bash
# 目录不存在时先 clone
git clone https://github.com/songyanhui0812/botc-table.git /root/botc-table

cd /root/botc-table
git pull --ff-only
sudo bash deploy/docker/install.sh
# 按提示输入说书人口令；也可以 sudo env HOST_KEY='...' bash deploy/docker/install.sh
```

仓库可以放在任意目录，`install.sh` 会按实际路径生成 systemd 服务，不依赖 `/opt/botc`。

- 容器：`botc`，监听容器内 `3008`，映射到宿主机 `127.0.0.1:3008`
- 数据：`./data` 挂载到 `/app/data`，上传的剧本会保留
- 更新触发器：`./update-trigger` 挂载到 `/trigger`
- 更新：`git push` 后在主持人页面点「更新服务器」；宿主机 `botc-update.timer` 会拉取 main、`docker compose up -d --build`
- 更新日志：`journalctl -u botc-update.service -f`
- 容器日志：`docker logs -f botc`

旧的 systemd 方式仍可用：`HOST_KEY='...' bash deploy.sh`（监听 8777）。

## 数据更新（重建面板时才需要）

抓虫在另一个仓库：

```bash
git clone https://github.com/songyanhui0812/botc-crawler
cd botc-crawler
python -m crawler --out data --images
```

把以下内容复制到本仓库 `data/`：

```bash
cp data/index.json data/night_order.json data/jinx.json data/roles.jsonl ../botc-table/data/
cp -r data/scripts ../botc-table/data/
```

然后重新构建：

```bash
python -m panel build --script 暗流涌动 --players 9 --seed 3 --out examples/night_panel.html
```

> 如果只改面板 UI（`panel/template.html`），仍然需要这些数据才能重建；只跑服务器则直接返回仓库里已有的 `examples/night_panel.html`。
