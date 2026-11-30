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
| `deploy/` | 面板「更新服务器」：提交推送、GitHub Release、增量 scp + systemd 重启 |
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

## 部署

- 服务器：Ubuntu + systemd，`HOST_KEY='...' bash deploy.sh`
- 默认端口 8777；线上用 nginx 反代到 80（域名 `clocktower.rabbula.com`）
- 更新：`.\publish.ps1 -Message "改了啥"`（打包 → scp → 解压 → 重启）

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
