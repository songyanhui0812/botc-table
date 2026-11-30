# 血染钟楼 · 说书人魔典

在线说书人面板 + 玩家端，跑在浏览器里，手机可用。

- 说书人：`/host` —— 发牌、行动顺序、标记、话术板、对局记录、大厅管理
- 玩家：`/` —— 扫码落座、抽身份牌、查看角色与夜晚顺序、死亡/死亡票状态

数据（角色、夜晚顺序、相克规则）来自姊妹仓库 [botc-crawler](https://github.com/songyanhui0812/botc-crawler)，以 JSON 快照形式放在 `data/`，构建时内嵌进单文件面板。

## 目录

| 路径 | 作用 |
| --- | --- |
| `panel/` | 说书人面板模板与构建脚本（生成单文件 HTML） |
| `player/` | 玩家端 + 大厅服务器（纯标准库 HTTP，二维码用 vendor/segno） |
| `engine/` | 规则计算：配比、夜晚顺序、相克、标记文本 |
| `scriptjson/` | 社区剧本 JSON 解析 |
| `data/` | 构建用的数据快照（`index.json` / `night_order.json` / `jinx.json`） |
| `examples/night_panel.html` | 构建产出的单文件面板（服务器直接返回它） |

## 本地运行

```bash
# 1. 生成面板（数据变了之后重跑）
python -m panel build --script 暗流涌动 --players 9 --seed 3 --out examples/night_panel.html

# 2. 起服务器（默认 8777）
python -m player.server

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

## 数据更新

抓虫在另一个仓库：

```bash
git clone https://github.com/songyanhui0812/botc-crawler
python -m crawler --out data --images
cp data/index.json data/night_order.json data/jinx.json ../botc-table/data/
```

然后重新 `python -m panel build ...`。
