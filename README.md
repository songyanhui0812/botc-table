# 血染钟楼 AI 工具链：爬虫 + RAG + 规则引擎 + 夜晚面板

面向「做一个血染钟楼 AI」的四个模块，默认只用 Python 标准库（3.9+）：

| 模块 | 作用 |
|---|---|
| `crawler/` | 爬官方中文百科，产出结构化数据集 |
| `rag/` | 切块 + BM25 + 向量检索（可切后端），支持元数据过滤，自带效果评估 |
| `engine/` | 规则引擎：合法角色池、相克检测、夜晚顺序、提示标记、对局状态机 |
| `panel/` | 用夜晚顺序 + 提示标记驱动的单文件网页（说书人流程台） |

数据源是**集石运营的官方中文百科** [钟楼百科](https://clocktower-wiki.gstonegames.com)（MediaWiki 1.37）。

```
botc-wiki-crawler/
├── crawler/          # API 客户端 / wikitext 解析 / 编排 / CLI
├── rag/              # chunker / bm25 / embed / store / eval / CLI
├── engine/           # setup / jinx / night / tokens / game / CLI
├── panel/            # 数据装配 + 单文件 HTML 模板 + CLI
├── tests/            # 109 个测试，全部离线
├── examples/         # 示例面板 + 截图
└── data/             # 抓取产物 + RAG 索引
```

## 一键跑通

```bash
python -m crawler --out data --markdown   # 抓数据（约 15 次请求）
python -m rag build                       # 切块 + BM25 + 向量（3769 块，约 30s）
python -m rag eval                        # 对比三种检索模式
python -m rag search "间谍的相克规则" --top-k 3
python -m engine setup --script 暗流涌动 --players 8 --seed 3
python -m engine demo
python -m panel build --script 暗流涌动 --players 8 --seed 3 --open
python -m unittest discover -s tests -v   # 109 个测试
```

---

## ① 爬虫

```bash
python -m crawler [--images] [--markdown] [--only 小恶魔,占卜师] [--refresh]
```

- 走 `api.php` 而不是 HTML：全站 433 页按 50 个一批，9 次请求拿完 wikitext
- 站点会 403 掉爬虫 UA，必须用浏览器 UA + `maxlag=5` + 0.5s 间隔
- 缓存（`.cache/`）按参数哈希，中断重跑不重复打服务器

产物：`roles.jsonl`（233 角色）、`pages.jsonl`（198 知识页）、`jinx.json`（131 条）、
`night_order.json`（213 条）、`raw/`（全站 wikitext 备份）、`crawl_report.json`（缺字段清单）。

角色记录字段见 `data/roles/小恶魔.json`：`ability`（纯文本）、`ability_raw`、`overview`、
`examples`、`how_to_run`、`tips{general,good,evil}`、`counters`（对抗/伪装）、`jinx`、
`sections`（原文顺序）、`links`（站内出链）、`image`、`url`、`revision_id`。

---

## ② RAG 索引：按角色切块 + 元数据过滤 + 三种检索

```bash
python -m rag build [--embedder hash|api|st|none] [--dim 512] [--max-chars 700]
python -m rag search "占卜师的干扰项" --top-k 3 --mode hybrid \
    [--role-type 恶魔] [--ability-type 获取信息] [--script 暗流涌动] \
    [--kind tips_evil] [--name 间谍] [--roles-only] [--json]
python -m rag eval [--k 3] [--json]
```

```python
from rag import RagStore

store = RagStore.load("data/rag")                 # 默认 hybrid（有向量时）
hits = store.search("伪装成占卜师安全吗", role_type="爪牙", kind="tips_evil", top_k=3)
```

### 切块

一个角色 = 1 张 **card 块** + 若干 **小节块**（每块正文都带《角色名》前缀，点名查询才命得中）：

`card` / `ability` / `overview` / `examples` / `how_to_run` / `tokens` / `rules_detail` /
`tips` / `tips_good` / `tips_evil` / `counters` / `jinx`，规则页按小节切成 `rule` / `rule_lead`。

### 向量层（⑤）

| 后端 | 说明 |
|---|---|
| `hash`（默认） | 字符 1~3 gram 特征哈希到 512 维、次线性 TF、L2 归一化，确定性、离线、零成本 |
| `api` | OpenAI 兼容 `/v1/embeddings`，读 `EMBEDDING_BASE_URL` / `EMBEDDING_API_KEY` / `EMBEDDING_MODEL` |
| `st` | 本地 sentence-transformers（可选依赖） |
| `none` | 纯 BM25 |

向量按 int8 量化存 `vectors.bin`（3769×512 只要 1.8 MB），配 `vectors.meta.json`；
`hybrid` 用 RRF 融合 BM25 与向量两路召回。**哈希向量本质是稀疏向量的随机投影**，
它提供的是「可替换的向量层 + 余弦检索」，不是语义理解——要真语义召回，换 `api` / `st` 即可，
`chunks.jsonl` 和检索管线都不用动。

### 效果（`python -m rag eval`，20 条人工查询，k=3）

| 模式 | recall@3 | hit@1 | MRR |
|---|---|---|---|
| bm25 | 0.725 | 0.550 | 0.642 |
| vector | 0.775 | **0.700** | **0.742** |
| hybrid | **0.800** | 0.600 | 0.692 |

样本只有 20 条（单条差 0.05），别把 0.05 的差距当结论；能确认的是「向量 + 融合比纯 BM25 稳」。
未命中的条目里有一部分是**合理替代答案**（问「保护一名玩家」返回同样能保人的《打更人》），
`--json` 会列出每条未命中，方便人工复核而不是盲信指标。

---

## ③ 规则引擎

```bash
python -m engine setup --script 暗流涌动 --players 8 [--include 男爵] [--seed 3] [--assign]
python -m engine night  --role 占卜师 --role 小恶魔 --phase 首个夜晚
python -m engine jinx   公主 哈迪寂亚
python -m engine demo   --seed 7
```

- **合法角色池**：5~15 人配比表；只在指定剧本内抽且不重复；设置调整照搬百科 `设置调整` 页
  （男爵 +2 外来者、教父 ±1、方古/亡骨魔/召唤师/赶尸人/穷奇/饕餮/气球驾驶员/隐士/哨兵），
  先加总、再按剧本可用外来者**钳制**、缺口由镇民吸收；酒鬼/提线木偶/军团这类只给 `warnings` / `special`
- **相克检测**：131 条里双方在场的检出并回传官方原文（只报不结算）
- **夜晚顺序**：213 条按在场角色过滤，保留黄昏/爪牙信息/恶魔信息/黎明等固定步骤
- **提示标记**（`engine/tokens.py`）：把「名称 + 放置时机/放置条件/移除时机」解析成结构，
  157 个角色共 210 个标记；「无」和散文段落会被过滤掉
- **对局状态机**：处决门槛 `ceil(存活/2)`、旅行者不计胜负、恶魔全灭→善良胜、存活 ≤2→邪恶胜

**刻意不做能力自动结算**——能力依赖说书人裁量与桌上对话，硬编码只会错得自信。
它的定位是 AI 的「合法动作校验器」。

---

## ④ 夜晚流程台（⑥）

```bash
python -m panel build --script 暗流涌动 --players 8 --seed 3 --open
    # 玩家默认按座位号显示（1号位…8号位）；想换成名字再加：
    #   --names "小明,小红,小刚,小美"
    # 图标相关：--icons-dir data/images  --icon-size 64  --no-icons
```

生成一个 **单文件 HTML**，整本角色目录（233 官方 + 3158 原创角色 + 头像）、**981 份社区剧本**、
配比表、完整夜晚顺序表全部内嵌：双击就能开，不联网、不起服务（约 4.5 MB）。
示例：[examples/night_panel.html](examples/night_panel.html)。

![夜晚流程台](examples/panel-preview.png)

- **板子面板（左栏顶部）**：`搜索框 + 剧本下拉`随时换板（官方 12 个 + 社区 981 个，分组显示；过滤时会保留「当前」项，避免下拉显示和实际板子不一致）、`− / ＋` 增减人数（5–15）、
  `重发牌`、`＋旅行者`；换板或改人数会**重新发牌**并清空标记（提示语会说明），发牌逻辑照搬
  `engine/setup.py` 的配比与设置调整（男爵 +2 外来者等，含钳制）
- **增删座位**：每张玩家卡右下角有 `✕`（悬停显示），移除后座位号自动重排；加人请用 `＋旅行者`，
  旅行者不计入胜负人数，卡片类型标「旅行者」
- 左栏：按 `night_order.json` 过滤后的行动顺序，**纯展示**（左侧显示该角色的座位号，固定步骤用 `·`，角色步骤带 22px 图标），点行不会有任何反应
- **角色图标**：玩家卡 40px、步骤栏 22px、详情页 56px，构建时按 `--icon-size` 缩好内嵌；缺图用首字兜底
- 中间：已移除「当前步骤」详情卡，主栏只剩话术板 + 玩家与标记；标记改为玩家卡上的 `✚` 弹层（按在场角色列出提示标记，点一下放置/收回）
- **社区剧本**：直接用导入 JSON 里的固定角色表发牌；自制角色头像按「被引用次数」补了 **220 张**（48px 内嵌，其余首字兜底）
- **B 站期号**：剧名归一化后对齐了 **774 个剧本**，板子面板显示「第 N 期 · 剧本社区原文」，底栏记录里也带链接
- **恶魔伪装**：侧栏「恶魔伪装」三张角色卡（对应标准流程里给恶魔的三个不在场角色）。点卡片打开角色选择器——默认只列当前板子的角色，按镇民/外来者/爪牙/恶魔/传奇分组，**场上已有的角色加黑框并标「场上」，仍可选中**；可勾「包含全部角色」或搜索；**本组已选的角色在选项里打金色 ✓**，所以三张皮不会重复选。改动写进对局记录与导出长图（`恶魔伪装：共情者、茶艺师、调查员`）\n- **巡山人 → 落难少女（单向联动）**：发牌时抽到巡山人，就自动把另一个外来者换成落难少女（保持配比不变）；手动把座位改成巡山人时同样会补上落难少女。反过来只有落难少女在场**不会**强加巡山人，左栏显示「巡山人在场 → 落难少女必须一起上场（单向联动）」\n- **设置调整自动算配比**：男爵 +2 外来者、方古 +1、亡骨魔 -1、教父/哨兵 ±1 等都会在发牌时先把配比改好再抽牌（例如 12 人方古 = 6/3/2/1，12 人亡骨魔 = 8/1/2/1）；改配比的角色不会被迭代换掉，顶栏和左栏显示的是**实际配比**并注明「设置调整：方古（外来者 +1）」\n- **自制角色配比**：社区剧本把配比写在能力末尾括号里（`[+1外来者]`、`[-1爪牙，+1外来者]`）时，构建面板会自动解析成设置调整；不写括号、只在描述里提到外来者的不会被误判\n- **±1 手动选择**：教父/哨兵/气球驾驶员/隐士在场时，左栏出现「外来者 ±1」按钮，点一下直接把一个镇民/外来者换成另一张牌（不重发牌），候选不足时按钮禁用\n- **诺达鲺自动中毒**：场上有「诺-达鲺 / 诺·达鲺」时，自动找出**它两侧最近的镇民**（跳过爪牙、外来者、旅行者、传奇），给他们挂绿色「中毒」标签（带诺达鲺图标）；长图与文本记录写「诺达鲺毒：3号位、7号位」\n- **涡流自动提示**：场上有「涡流」时，所有**获取信息的镇民**（能力里带「得知/知道/看到/询问/线索/建议」等）在玩家卡上自动出现一个带涡流图标的红色「错误」标签（悬停看完整说明）；长图与文本记录里也会写「涡流在场：所有获取信息的镇民得到的是错误信息」\n- **疯子伪装**：场上有「疯子」时，恶魔伪装下面再出现一组三张「疯子伪装」卡；给疯子选皮时，**恶魔已用的三张皮在选项里标红**（仍可选）。没疯子时这组自动隐藏，长图也只写恶魔伪装\n- **自制夜晚顺序**：用剧本 JSON 的 `firstNight/otherNight` 补步骤，编号加 10000 偏移、排在「黎明」之前，列表里标「自 / 自制」
- **改座位角色用同一套卡片选择器**：点玩家卡角色名 → 角色卡片网格（当前板子，按类型分组），**场上已有的角色黑框 + 「场上」**，当前角色打金色 ✓；还有「自定义角色名」入口\n- **一览可选中**：点任意角色（含旅行者/传奇/奇遇）会持久高亮并在下方显示图标、类型与能力，再点一次取消；点条目右侧 ✎ 才进入编辑\n- **角色可编辑**：点玩家卡的角色名 → 从当前板子选角色或手输新名（只改这一座，不重发牌）；点「板子一览」里的角色 → 改阵营类型与能力文本，或从板子移除；「＋ 角色」可往当前板子加人。改动存 localStorage，换板子/改人数会重置板子级增删
- **板子一览**：按 `善良阵营·镇民 / 善良阵营·外来者 / 邪恶阵营·爪牙 / 邪恶阵营·恶魔` 四列列出当前板子的完整角色表（带图标与数量），旅行者/传奇/奇遇单独一行；本局在场的角色标「在场」，悬停看能力\n- 玩家区：**两种布局一键切换**——「圆形」按圈摆放（1 号位在正上方、顺时针），「网格」一行四个往下排（窄屏自动 2/1 列）；布局随其他状态存 localStorage\n- 圆形模式：圆桌中心显示人数/剧本/存活/类型分布；
  10 人以上自动收窄卡片并改椭圆，窄屏退回网格
- 底栏：相克提示、可复制/打印的文字记录；状态存 localStorage，刷新不丢（一直保留当前板子）；每一步不再有「做完了」勾选，点过哪些步骤不作状态


---

## ⑤ B 站「剧本社区」：民间自创板子

```bash
python -m bili_museum list       # 拉投稿目录（约 60 次请求）
python -m bili_museum catalog    # 只产清单：期号 / 剧名 / 链接
python -m bili_museum fetch      # 抓正文（可 --limit，断点续爬）
python -m bili_museum build      # 由 raw 重新解析
```

数据源是 B 站 **「钟楼剧本博物馆」（uid 44902471）** 的【染钟楼】剧本社区专栏：
1184 篇投稿，可见 1168 篇，期号 1–1173（有 16 篇已被删/不可见）。

产物：

| 文件 | 内容 |
|---|---|
| `data/bili/articles.json` | 投稿目录（cv / 标题 / 发布时间） |
| `data/bili/catalog.jsonl` | 1168 行：期号、剧名、标题、链接 |
| `data/bili/scripts.jsonl` | 已抓到正文的解析结果：作者、作者的话、自制角色、封面、原文 |
| `data/bili/raw/<cv>.json` | 原文缓存，断点续爬靠它 |

工程要点（这个站不好爬）：

- 空间投稿列表接口要 **wbi 签名**（`img_key+sub_key` 混入后 md5），否则 -352
- 连续请求会 **-509**（频率），需要 2s 以上间隔 + 指数退避
- 专栏 `article/view` 被风控时，改抓 **网页 HTML 里的 `__INITIAL_STATE__.detail.modules`**（另一个限流桶），
  风控页只有 3KB 左右，按体积判断并重试
- 所有响应按 cv 落盘，中断重跑即续传

**数据现实（重要）**：每篇专栏正文 = 片头语 + 作者的话 + 一张封面图。
**角色表不在站内**——作者把剧本 JSON 放在「BWG 剧本导航」的网盘链接里。
因此本模块能稳定交付的是「剧本目录 + 作者 + 设计思路 + 封面 + 原文链接」；
要角色清单，得走 JSON 授权或官方剧本工具导出，不能靠爬页面。

---

## ⑥ 剧本 JSON 导入（真正的「民间自创板子」角色表）

```bash
python -m scriptjson import --dir "E:\BaiduNetdiskDownload\剧本JSON（SE整理版）"
python -m scriptjson stats
```

网盘那批 JSON 是官方剧本工具 / 在线魔典的导出格式（`_meta` + 角色数组），
带**中文能力原文、阵营、夜晚顺序号、提示标记名**——正好补上 B 站专栏缺的角色表。

导入分两遍：先扫全目录建 `id -> 角色定义` 字典，再回填只写 `{"id": "washerwoman"}`
的文件（573 个角色条目靠这一步补齐）。`A&B` 这类相克卡单独抽出，不算角色。

产物：

| 文件 | 内容 |
|---|---|
| `data/scripts/scripts.jsonl` | **1045 个剧本/角色集**：作者、阵营配比、角色表、相克、原始路径 |
| `data/scripts/extra_roles.jsonl` | **3958 个百科里没有的原创角色**（含能力原文、出现过的剧本） |
| `data/scripts/index.json` | 统计、失败清单、去重清单 |

规模与质量：

- 2009 个可解析 JSON → **1045 个不同剧本**（958 个重复被去重，6 个损坏）
- 1037 个可开局剧本 + 8 个角色合集（>40 角色）
- 27947 条角色条目，**76.8% 能在百科 233 个角色里匹配上**，其余 3958 个是原创角色
- 校验：暗流涌动 13 镇民/4 外来者/4 爪牙/1 恶魔 + 5 旅行者；黯月初升、梦殒春宵各 4 恶魔 ✓
---

'### 对局记录与长图

- 每个座位可加**自定义标签**（说书人备注，如「已用能力」「被下毒」「欠一票」）：玩家卡下方 `＋` 添加，点标签改/删；不参与结算，但会写进对局记录与导出长图，换板/重发牌/移除座位时自动清掉\n- 顶栏「对局记录」打开整页时间线：发牌 / 换板 / 加旅行者 / 移除座位 / 改座位角色 / 增删改角色 / 放收标记 / 标记死亡 / 切换夜晚 / 重置，全都带时间戳
- 「导出长图」用 canvas 直接画一张 PNG（标题 + 剧本/人数/座位表 + 时间线 + 页脚），不依赖截图插件；超长时自动降采样避免撞 canvas 高度上限
- 「复制文本」给不方便看图的场合；记录存 localStorage（上限 600 条），「清空记录」只清日志不动对局

### 改完东西要重启吗？

| 改了什么 | 要不要重启服务器 |
| --- | --- |
| `panel` 源码 / 重新 `python -m panel build` 生成 `examples/night_panel.html` | **不用**，服务器按文件修改时间自动重读，刷新浏览器即可 |
| 数据文件（角色、剧本、相克…）后重新 build 面板 | **不用**，同上 |
| `player/server.py`（含玩家页模板、接口逻辑） | **要**，Python 进程需要重启；重启会清空当前大厅（座位/玩家），要重新「创建玩家大厅」 |

### 玩家端（落座 + 抽身份）

说书人在面板里配好座位（可以点卡片右上角的 🔓 **锁定**几个位置，重发牌时这些位置的角色保持不变，其余随机）。

> 为什么不像小程序那样打开就能玩？因为小程序/网站背后有一台**公网服务器**在存状态；这个项目是单机 HTML，想让多台手机共享「谁坐了哪、谁抽了什么」，就得有一个公共进程。三种跑法：
>
> | 场景 | 做法 |
> | --- | --- |
> | 现场，有电脑/同一 WiFi | `python -m player.server`，大家连同一网络 |
> | 现场，只有安卓手机 | Termux 里跑 `./start-server.sh`，手机开热点 |
> | 想随时随地点开就玩 | 用仓库里的 `Dockerfile` 部署到 Render / Fly / 自己的小服务器，之后所有人扫同一个永久网址 |



```
python -m player.server            # 默认 8777 端口
```

- 说书人打开 `http://<本机IP>:8777/host`：第一次会要求输入**口令**，输对后种 cookie 进入面板；别人打开只会看到这个要口令的页面
- 口令优先级：`--host-key` > 环境变量 `HOST_KEY` > 本地文件 `.host_key`（第一次自动生成并保存，**之后重启不变**）。公网部署请在环境变量里设 `HOST_KEY`，否则每次重建都会换
- 带 key 的链接 `http://<IP>:8777/host?key=...` 也仍然可用（会直接种 cookie 跳转），面板里的「复制我的说书人链接」就是它
- 面板左栏「玩家端」→ **创建玩家大厅**，会显示**加入二维码 + 地址**（二维码用 vendored 的纯 Python `segno` 在 `/api/qr` 现算，玩家直接扫码）
- 玩家手机打开地址 → 填名字 → 点空座位坐下 → 等待
- 座位会一直绑定到玩家身上：新一局点 **「下一局」** 即可（保留所有座位和玩家 token，玩家不用重新选座）；只有第一次或换人时才需要「重置座位」/「创建大厅」
- 说书人点 **开始游戏**，玩家页面先出现**与人数相等的背面黑牌**（金色问号），玩家点一张后，牌会旋转放大、最后**全屏展示**身份，点「确认，开始游戏」才进入正式身份页（角色卡 + 板子一览）（`（N）号` + `你的身份是 图标 + 角色名` + 能力原文），下面接着是**整张板子的角色一览**：首夜 / 其他夜晚两列顺序 + 善良镇民 / 外来者 / 爪牙 / 恶魔 四大类，每个角色带图标、能力、首夜/夜晚标记，自己的角色用金框高亮。数据和面板当前剧本一致（社区剧本也来自 B 站剧本博物馆）
- 「重置座位」清空玩家重新坐，「关闭大厅」停止本局大厅

座位角色就是说书人面板上当前每个座位的角色（锁定与否只影响后续重发牌）。服务器只有标准库依赖，一次只维护一局。

### 部署到公网（一次配置，之后像网站一样用）

仓库自带 `Dockerfile`、`.dockerignore`、`render.yaml`：

```bash
# 任意装了 Docker 的机器
docker build -t botc-table .
docker run -p 8777:8777 botc-table
```

- **Render**：新建 Web Service → 选 Docker → 指向本仓库，`render.yaml` 已给了健康检查；在 Environment 里加 `HOST_KEY=<一串只有你知道的字符>`，部署后用 `https://xxx.onrender.com/host?key=<那串字符>` 作为说书人入口，玩家扫面板上的二维码。
- **Fly.io**：`fly launch`（会识别 Dockerfile）→ `fly deploy`。
- **自己的 VPS**：`docker run -d --restart=always -p 80:8777 botc-table`，前面套个 Caddy/Nginx 就有 https。

#### 私有仓库 + Render（推荐：代码不公开）

1. GitHub 新建仓库，选 **Private**
2. 本地初始化并推送：
   ```bash
   cd botc-wiki-crawler
   git init
   git add .
   git commit -m "botc table"
   git branch -M main
   git remote add origin https://github.com/你的账号/仓库.git
   git push -u origin main
   ```
   `.host_key`、`__pycache__`、`.venv` 都已在 `.gitignore` 里，不会被推上去
3. Render 控制台 → **New +** → **Web Service** → **Connect GitHub**：
   - 第一次会让你安装 Render 的 GitHub App，选择 **Only select repositories**，只授权这一个私有仓库
4. 选仓库 → Language 自动识别 **Docker** → Instance Type 选 **Free** → 创建
5. 在 **Environment** 里加 `HOST_KEY = 你的口令`
6. 部署完成，打开 `https://xxx.onrender.com/host`，输口令进面板；玩家打开 `https://xxx.onrender.com/` 或扫二维码
7. 以后改代码 `git push`，Render 会自动重新部署（`render.yaml` 里 `autoDeploy: true`）

#### 部署到 Render 的具体步骤（免费档够用）

1. 项目推到 GitHub（新仓库 → `git init && git add . && git commit -m init && git push`）
2. Render 控制台 → **New +** → **Web Service** → 连这个仓库
3. Language 选 **Docker**（会自动读到根目录 `Dockerfile`），Instance Type 选 **Free**
4. Deploy 完拿到地址 `https://xxx.onrender.com`
5. 说书人打开 `https://xxx.onrender.com/host`，点「创建玩家大厅」，二维码就是公网地址，玩家用流量也能扫
6. 免费实例 15 分钟没人访问会休眠，第一次打开等 20–60 秒属正常

#### 想在 VPS 上常驻

```bash
scp -r botc-wiki-crawler user@your-vps:/opt/
ssh user@your-vps
cd /opt/botc-wiki-crawler
docker build -t botc-table .
docker run -d --restart=always --name botc -p 80:8777 botc-table
```

用 Caddy 反代到 80 端口后，二维码会自动用 `https://你的域名/`。

部署后二维码会自动使用公网地址，不再依赖同一 WiFi。免费实例休眠后首次打开会慢几秒，属正常。

## 串成 AI'

```
玩家发言 ──> rag.search(发言, mode="hybrid", role_type=..., top_k=5)
                │  角色能力 / 机制解释 / 技巧
                ▼
         LLM 在「给定角色池 + 引擎校验」下推理
                │
                ├─ engine.build_setup()   本局合法角色池
                ├─ engine.find_jinx()     相克提示
                ├─ engine.first_night()   按顺序驱动夜晚
                └─ engine.Game            校验处决票数/胜负
```

RAG 负责「事实与措辞」，引擎负责「合法与胜负」，模型只负责「推理与表达」。

## 已知限制

- `戏子（改）` 这类改版角色页没有信息框，`scripts` 为空（`crawl_report.json` 会列出）
- 传奇角色/奇遇角色不属于剧本，`scripts: []` 正常，报告里已排除
- 相克规则页有少量非「A 与 B：规则」格式的行，收在 `jinx.json` 里但 `role_a` 为 null
- 教父的 ±1 外来者在引擎里默认按 0 处理（说书人选择）
- 提示标记解析只保留「名称 + 时机」完整的块，散文式说明仍在 `roles.jsonl` 的 `tokens` 原文里
- 面板里的「换板子 / 改人数 / 加旅行者」都在页面内即时完成；但百科数据更新后仍要重新 `panel build`
- 5 个角色（限/暴君/失败的上帝/赦令承旨/首席律师）在百科上没有可用的头像文件，面板里用首字兜底
- 哈希向量不具备语义理解，同义词召回靠 BM25 保底；要真语义请换 `--embedder api`
- 站点没有可用的 `robots.txt`（请求被重写到首页）。数据版权归集石与 The Pandemonium Institute，
  **仅供个人学习/研究**
