# 血染钟楼 · 说书人魔典

在线说书人面板 + 玩家端，跑在浏览器里，手机可用。

- 说书人：`/host` —— 发牌、行动顺序、标记、话术板、对局记录、大厅管理
- 玩家：`/` —— 扫码落座、抽身份牌、查看角色与夜晚顺序、死亡/死亡票状态

数据（角色、夜晚顺序、相克规则）来自姊妹仓库 [botc-crawler](https://github.com/songyanhui0812/botc-crawler)。

## 面板的两种形态

| | 单文件（发布产物） | 服务器版（默认） |
| --- | --- | --- |
| 命令 | `python -m panel build` | 服务器启动时自动构建 |
| 图标 | 内嵌 base64 data URI | `/icons/<角色>.png` 按需加载 |
| 用途 | 离线双击即开，发给没有服务器的人 | 线上 `/host`，体积小、图标走缓存 |
| 是否进 git | **否**（本地构建产物） | 构建输入（数据 + 缩略图）进 git |

服务器版面板**不再是一个 6MB 的单文件**：角色数据仍内联，但图标拆成
`data/web-icons/` 里的缩略图，由服务器按需返回并缓存；HTML 本身只有约 2MB 文本，
且响应会自动 gzip。

## 目录

| 路径 | 作用 |
| --- | --- |
| `panel/` | 说书人面板模板、夜晚顺序纯逻辑（`night_logic.js`）与构建脚本 |
| `player/` | 玩家端 + 大厅服务器（纯标准库 HTTP，二维码用 vendor/segno） |
| `deploy/` | 服务器面板「更新服务器」：systemd 拉取重启 / Docker 宿主机 timer 重建 |
| `engine/` | 规则计算：配比、夜晚顺序、相克、标记文本 |
| `scriptjson/` | 社区剧本 JSON 解析 |
| `data/` | 服务器构建面板所需的输入：`roles.jsonl`、`scripts/`、三个 JSON 快照、`web-icons/` 缩略图 |
| `night_panel.html` | `python -m panel build` 产出的单文件面板（发布产物，不进 git） |

## 本地运行

```bash
# 直接跑：服务器会用仓库里的 data/ 自己构建面板
python -m player.server

# 说书人：http://127.0.0.1:8777/host   口令见终端或 .host_key
# 玩家：  http://127.0.0.1:8777/
```

Windows 可直接双击 `start-server.bat`。

单文件发布版（离线双击可用）：

```bash
python -m panel build --script 暗流涌动 --players 9 --seed 3 --out night_panel.html
```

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
- 数据：角色数据与缩略图已提交进 git、随镜像自带；只有 `./data/scripts/uploads`（上传的剧本）挂载出来跨重建保留
- 更新触发器：`./update-trigger` 挂载到 `/trigger`
- 更新：`git push` 后在主持人页面点「更新服务器」；宿主机 `botc-update.timer` 会拉取 main、`docker compose up -d --build`
- 更新日志：`journalctl -u botc-update.service -f`
- 容器日志：`docker logs -f botc`

旧的 systemd 方式仍可用：`HOST_KEY='...' bash deploy.sh`（监听 8777）。

## 数据更新

抓虫在另一个仓库：

```bash
git clone https://github.com/songyanhui0812/botc-crawler
cd botc-crawler
python -m crawler --out data --images
```

把产物复制到本仓库 `data/`：

```bash
cp data/index.json data/night_order.json data/jinx.json data/roles.jsonl ../botc-table/data/
cp -r data/scripts ../botc-table/data/
```

然后重新生成缩略图并提交（服务器用它们提供图标）：

```bash
python -m panel build-server --roles data/roles.jsonl --icons-dir data/images
git add data/roles.jsonl data/scripts data/web-icons data/index.json data/night_order.json data/jinx.json
git commit -m "更新角色数据与图标缩略图"
```

> 只改面板 UI（`panel/template.html`）不需要碰数据；服务器会在启动时用现有 data 重新构建面板。
