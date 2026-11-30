"""把百科数据装配成夜晚流程面板。

面板是**单文件 HTML**：数据和图标直接嵌进页面，双击就能开，不用起服务、不用联网。

为了让页面里能「换板子 / 改人数 / 加旅行者」，嵌进去的不再是「一局的快照」，
而是整本角色目录 + 配比表 + 完整夜晚顺序表，由页面自己发牌。
"""

from __future__ import annotations

import json
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from engine.jinx import load_rules
from engine.night import load_book
from engine.setup import BASE_DISTRIBUTION, ScriptIndex, build_setup
from engine.tokens import for_role
from .icons import DEFAULT_IMAGES, icon_for, icon_from_url
from scriptjson.bili_links import normalize_name

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "template.html")
DEFAULT_OUT = "night_panel.html"
DEFAULT_ICON_SIZE = 64  # 整本目录都要带图，64px 是清晰度和体积的平衡点
CUSTOM_ICON_LIMIT = 600  # 自制角色最多尝试补前 N 个（含失败重试），成功约一半
CUSTOM_ICON_SIZE = 48   # 自制头像用 48px，体积只有官方的 1/3

#: 页面里可切换的板子（有序，官方剧本在前）
SELECTABLE_SCRIPTS = [
    "暗流涌动",
    "黯月初升",
    "梦殒春宵",
    "游园惊梦",
    "无名之墓",
    "凶宅魅影",
    "窃窃私语",
    "无上愉悦",
    "实验性角色",
    "绝世演出",
    "华灯初上",
    "山雨欲来",
]

#: 设置调整：角色 -> [外来者增减, 爪牙增减, 恶魔增减]，与 engine/setup.py 的 BASE_MODIFIERS 对齐
SETUP_MODIFIERS: dict[str, list[int]] = {
    "男爵": [2, 0, 0],
    "教父": [-1, 0, 0],
    "方古": [1, 0, 0],
    "亡骨魔": [-1, 0, 0],
    "气球驾驶员": [1, 0, 0],
    "隐士": [-1, 0, 0],
    "召唤师": [0, 0, -1],
    "哨兵": [1, 0, 0],
    "赶尸人": [-1, 0, 0],
    "穷奇": [1, 0, 0],
    "饕餮": [1, 0, 0],
    "小怪宝": [0, 1, 0],
}

_MOD_DIRS = {"外来者": 0, "镇民": 1, "爪牙": 2, "恶魔": 3}


def _parse_setup_modifier(ability: str) -> list[int] | None:
    """从角色能力文本里读设置调整（只认作者写在方括号/括号里的备注）。

    社区剧本通常把配比改动写在能力末尾，例如 ``[+1外来者]``、
    ``[-1外来者，+1善良的爪牙]``、``（-1镇民）``。只看括号里的内容，
    避免把「你会得知一名外来者」这种描述误判成配比变化。
    """
    import re

    if not ability:
        return None
    delta = [0, 0, 0, 0]
    hits = 0
    cn = {"一": 1, "两": 2, "二": 2, "三": 3}
    for seg in re.findall(r"[\[（(]([^\]）)]*)[\]）)]", ability):
        seg = seg.replace(" ", "").replace("\u3000", "")
        for m in re.finditer(r"([+-])(\d)(名|个)?(外来者|镇民|爪牙|恶魔)", seg):
            hits += 1
            delta[_MOD_DIRS[m.group(4)]] += int(m.group(1) + m.group(2))
        for m in re.finditer(r"(外来者|镇民|爪牙|恶魔)(数量)?([+-])(\d)", seg):
            hits += 1
            delta[_MOD_DIRS[m.group(1)]] += int(m.group(3) + m.group(4))
        for m in re.finditer(r"(增加|减少)(一|两|二|三)(名|个)?(外来者|镇民|爪牙|恶魔)", seg):
            hits += 1
            delta[_MOD_DIRS[m.group(4)]] += cn[m.group(2)] * (1 if m.group(1) == "增加" else -1)
    if hits and any(delta):
        # 输出与 SETUP_MODIFIERS 对齐：[外来者, 爪牙, 恶魔]；
        # 「镇民 +1」等价于「外来者 -1」（总人数固定，镇民是余数）
        return [
            max(-3, min(3, delta[0] - delta[1])),
            max(-3, min(3, delta[2])),
            max(-3, min(3, delta[3])),
        ]
    return None


#: 会改动「谁能拿到什么牌」的角色：面板只提示，不假装能替你决定
SPECIAL_ROLES = {
    "酒鬼": "真正拿到酒鬼标记的是一名镇民（认知覆盖）",
    "疯子": "与恶魔同种类则不变，否则要额外放一个恶魔标记",
    "提线木偶": "需在发牌后指定与恶魔相邻的玩家为提线木偶",
    "卡扎力": "爪牙由首夜能力产生，配比表按 0 爪牙处理",
    "堤丰之首": "爪牙由首夜能力产生，配比表按 0 爪牙处理",
    "军团": "超过半数标记替换成军团，需手工配牌",
    "无神论者": "移除所有邪恶角色，配置完全由说书人决定",
    "戏子": "所有善良标记替换成戏子",
}


def seat_label(seat: int) -> str:
    return f"{seat}号位"


def _scripts_with_roles(index: ScriptIndex) -> list[str]:
    """过滤出「能真的开一局」的板子：至少 5 个镇民、1 个恶魔、1 个爪牙。"""
    out = []
    for script in SELECTABLE_SCRIPTS:
        comp = index.composition(script)
        if comp.get("镇民", 0) >= 5 and comp.get("恶魔", 0) >= 1 and comp.get("爪牙", 0) >= 1:
            out.append(script)
    return out


def build_catalog(index: ScriptIndex, icons_dir: str, icon_size: int, with_icons: bool) -> dict:
    catalog: dict[str, dict] = {}
    for name, record in index.roles.items():
        tokens = for_role(record)
        entry = {
            "t": record.get("role_type"),
            "a": record.get("ability", ""),
            "s": record.get("scripts") or [],
            "k": tokens,
        }
        if with_icons:
            icon = icon_for(name, icons_dir, icon_size)
            if icon:
                entry["i"] = icon
        catalog[name] = entry
    return catalog


def _num(value, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def load_bili_links(path: str = "data/scripts/bili_links.json") -> dict[str, dict]:
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def load_extras(path: str = "data/scripts/extra_roles.jsonl") -> dict[str, dict]:
    """自制角色：夜晚序号 + 图片地址 + 出现在多少个剧本里。"""
    extras: dict[str, dict] = {}
    if not os.path.exists(path):
        return extras
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            role = json.loads(line)
            extras[role["name"]] = {
                "fn": _num(role.get("first_night")),
                "on": _num(role.get("other_night")),
                "image": role.get("image") or "",
                "scripts": len(role.get("scripts") or []),
            }
    return extras


def attach_custom_icons(
    catalog: dict,
    extras: dict,
    limit: int = CUSTOM_ICON_LIMIT,
    cache_dir: str = "data/scripts/icons",
    size: int = CUSTOM_ICON_SIZE,
) -> int:
    """给「被引用最多」的自制角色补头像（并发下载 + 本地缓存），返回成功数。"""
    targets = [
        (name, catalog[name], extras[name]["image"])
        for name in catalog
        if catalog[name].get("custom") and name in extras and extras[name].get("image")
    ]
    targets.sort(key=lambda item: extras[item[0]]["scripts"], reverse=True)
    targets = targets[:limit]
    if not targets:
        return 0

    dead_hosts: set[str] = set()
    fails: dict[str, int] = {}
    lock = threading.Lock()

    def host_of(url: str) -> str:
        return url.split("/")[2] if "//" in url else ""

    def work(item):
        name, entry, url = item
        host = host_of(url)
        with lock:
            if host in dead_hosts:
                return 0
        uri = icon_from_url(url, cache_dir=cache_dir, size=size, timeout=10)
        if not uri:
            # 同一个图床连续失败两次（DNS/超时）就跳过，省时间
            with lock:
                fails[host] = fails.get(host, 0) + 1
                if fails[host] >= 2:
                    dead_hosts.add(host)
            return 0
        entry["i"] = uri
        return 1

    with ThreadPoolExecutor(max_workers=10) as pool:
        return sum(pool.map(work, targets))


def build_library(
    scripts_path: str = "data/scripts/scripts.jsonl",
    catalog: dict | None = None,
    extras: dict | None = None,
    links: dict | None = None,
    max_size: int = 32,
) -> list[dict]:
    """把导入的剧本 JSON 变成「板子库」，并顺手把原创角色补进 catalog。

    只收 5~32 个角色的可开局剧本（再大的基本是角色合集，开不了）。
    ``roles`` 只存 ``[名字, 阵营]``，能力文本统一挂在 catalog 里，避免重复占体积。
    """
    if not scripts_path or not os.path.exists(scripts_path):
        return []
    extras = extras or {}
    links = links or {}
    library: list[dict] = []
    with open(scripts_path, "r", encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            record = json.loads(line)
            if record.get("kind") != "script":
                continue
            roles = record.get("roles") or []
            if not (5 <= len(roles) <= max_size):
                continue
            if not any(r.get("team") == "恶魔" for r in roles):
                continue
            pairs = []
            for role in roles:
                name = (role.get("name") or "").strip()
                if not name:
                    continue
                if catalog is not None and name not in catalog:
                    reminders = role.get("reminders") or []
                    extra = extras.get(name, {})
                    catalog[name] = {
                        "t": role.get("team") or "",
                        "a": role.get("ability") or "",
                        "s": [],
                        "k": [{"names": [str(x)], "place_when": "", "place_condition": "", "remove_when": ""} for x in reminders],
                        "custom": 1,
                        "fn": extra.get("fn", 0),
                        "on": extra.get("on", 0),
                    }
                pairs.append([name, role.get("team") or ""])
            entry = {
                "name": record.get("name") or "未命名",
                "author": record.get("author") or "",
                "roles": pairs,
                "jinx": [j.get("pair") for j in (record.get("jinxes") or []) if j.get("pair")],
            }
            link = links.get(normalize_name(entry["name"]))
            if link:
                entry["issue"] = link.get("issue")
                entry["url"] = link.get("url")
            library.append(entry)
    library.sort(key=lambda s: s["name"])
    return library


def build_payload(
    script: str = "暗流涌动",
    players: int = 8,
    seed: int = 1,
    names: list[str] | None = None,
    index: ScriptIndex | None = None,
    roles_path: str = "data/roles.jsonl",
    icons_dir: str = DEFAULT_IMAGES,
    icon_size: int = DEFAULT_ICON_SIZE,
    with_icons: bool = True,
    custom_icons: bool = True,
    custom_icon_limit: int = CUSTOM_ICON_LIMIT,
) -> dict:
    if index is None and not os.path.exists(roles_path):
        raise SystemExit(
            f"缺少 {roles_path}\n"
            "面板需要爬虫数据：先在 botc-crawler 仓库运行\n"
            "  python -m crawler --out data\n"
            "然后把 data/roles.jsonl 和 data/scripts/ 复制到本仓库的 data/ 目录。\n"
            "（仓库里已带构建好的 examples/night_panel.html，只跑服务器不需要重建面板）"
        )
    index = index or ScriptIndex.load(roles_path)
    setup = build_setup((script,), players, index=index, seed=seed)
    flat = [role for role_type in ("镇民", "外来者", "爪牙", "恶魔") for role in setup["roles"].get(role_type, [])]
    if not flat:
        raise ValueError(f"剧本 {script} 在 {players} 人下没有可用角色")

    rng = random.Random(seed)
    rng.shuffle(flat)
    names = list(names or [])

    player_rows = []
    for i, role in enumerate(flat):
        record = index.roles.get(role) or {}
        player_rows.append(
            {
                "id": f"p{i + 1}",
                "seat": i + 1,
                # 说书人场上只认座位号：默认「1号位」，--names 可覆盖
                "name": names[i] if i < len(names) else seat_label(i + 1),
                "role": role,
                "roleType": record.get("role_type", ""),
            }
        )

    catalog = build_catalog(index, icons_dir, icon_size, with_icons)
    data_dir = os.path.dirname(roles_path) or "."
    extras = load_extras(os.path.join(data_dir, "scripts", "extra_roles.jsonl"))
    links = load_bili_links(os.path.join(data_dir, "scripts", "bili_links.json"))
    library = build_library(
        os.path.join(data_dir, "scripts", "scripts.jsonl"),
        catalog=catalog,
        extras=extras,
        links=links,
    )
    custom_icon_count = 0
    if with_icons and custom_icons:
        custom_icon_count = attach_custom_icons(
            catalog,
            extras,
            limit=custom_icon_limit,
            cache_dir=os.path.join(data_dir, "scripts", "icons"),
        )
    travelers = sorted(n for n, r in index.roles.items() if r.get("role_type") == "旅行者")

    return {
        "meta": {
            "script": script,
            "players": players,
            "seed": seed,
            "generatedAt": time.strftime("%Y-%m-%d %H:%M"),
            "distribution": setup["distribution"],
            "warnings": setup["warnings"],
            "customIcons": custom_icon_count,
        },
        "players": player_rows,
        "catalog": catalog,
        "scripts": _scripts_with_roles(index),
        "distribution": {str(n): list(v) for n, v in BASE_DISTRIBUTION.items()},
        "modifiers": dict(SETUP_MODIFIERS, **{
            name: mod
            for name, entry in catalog.items()
            if name not in SETUP_MODIFIERS
            for mod in [_parse_setup_modifier(entry.get("a") or "")]
            if mod
        }),
        "specialRoles": SPECIAL_ROLES,
        "travelers": travelers,
        "library": library,
        "nightBook": load_book(os.path.join(os.path.dirname(roles_path) or ".", "night_order.json")),
        "jinx": load_rules(os.path.join(os.path.dirname(roles_path) or ".", "jinx.json")),
    }


def render(payload: dict, template_path: str = TEMPLATE) -> str:
    with open(template_path, "r", encoding="utf-8") as fh:
        template = fh.read()
    data = json.dumps(payload, ensure_ascii=False)
    # 防止数据里出现 </script> 提前闭合标签
    data = data.replace("</", "<\\/")
    return template.replace("/*__DATA__*/null", data)


def build(
    out: str = DEFAULT_OUT,
    script: str = "暗流涌动",
    players: int = 8,
    seed: int = 1,
    names: list[str] | None = None,
    roles_path: str = "data/roles.jsonl",
    icons_dir: str = DEFAULT_IMAGES,
    icon_size: int = DEFAULT_ICON_SIZE,
    with_icons: bool = True,
    custom_icons: bool = True,
    custom_icon_limit: int = CUSTOM_ICON_LIMIT,
) -> str:
    payload = build_payload(
        script,
        players,
        seed,
        names,
        roles_path=roles_path,
        icons_dir=icons_dir,
        icon_size=icon_size,
        with_icons=with_icons,
        custom_icons=custom_icons,
        custom_icon_limit=custom_icon_limit,
    )
    html = render(payload)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(html)
    return os.path.abspath(out)


def player_names_from(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [n.strip() for n in re.split(r"[,，、\s]+", raw) if n.strip()]
