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
from urllib.parse import quote

from engine.jinx import load_rules
from engine.night import load_book
from engine.setup import BASE_DISTRIBUTION, ScriptIndex, build_setup
from engine.tokens import for_role
from .icons import (
    DEFAULT_IMAGES,
    fetch_icon_bytes,
    find_icon,
    icon_for,
    icon_from_url,
    write_thumbnail,
)
from scriptjson.bili_links import normalize_name

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "template.html")
NIGHT_LOGIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "night_logic.js")
DEFAULT_OUT = "night_panel.html"
DEFAULT_ICON_SIZE = 64  # 整本目录都要带图，64px 是清晰度和体积的平衡点
CUSTOM_ICON_LIMIT = 600  # 自制角色最多尝试补前 N 个（含失败重试），成功约一半
CUSTOM_ICON_SIZE = 48   # 自制头像用 48px，体积只有官方的 1/3

#: 服务器版面板：图标不走 data URI，而是引用提交在 data/web-icons/ 的缩略图
WEB_ICONS_DIR = "data/web-icons"
ICON_URL_PREFIX = "/icons/"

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


def icon_file_name(name: str) -> str:
    """角色名 -> 缩略图文件名（百分号编码，和 data/images/ 的命名规则一致）。"""
    return quote(name, safe="") + ".png"


def icon_url_for(name: str, thumbnails_dir: str, prefix: str = ICON_URL_PREFIX) -> str | None:
    """服务器版图标 URL：缩略图文件存在才返回路径，否则 None（前端用首字兜底）。"""
    if thumbnails_dir and os.path.exists(os.path.join(thumbnails_dir, icon_file_name(name))):
        return prefix + icon_file_name(name)
    return None


def build_thumbnails(
    index: ScriptIndex,
    extras: dict,
    icons_dir: str,
    out_dir: str,
    size: int = DEFAULT_ICON_SIZE,
    custom_limit: int = CUSTOM_ICON_LIMIT,
    cache_dir: str = "data/scripts/icons",
) -> int:
    """生成提交进 git 的缩略图（官方角色从 data/images/，自制角色从图床下载）。

    只在本地构建时调用；服务器直接读这些已提交的文件，不重新下载。
    """
    os.makedirs(out_dir, exist_ok=True)
    made = 0

    # 官方角色：data/images/<角色名>.png -> 缩略图
    for name in index.roles:
        src = find_icon(name, icons_dir)
        if not src:
            continue
        try:
            with open(src, "rb") as fh:
                raw = fh.read()
        except OSError:
            continue
        if write_thumbnail(raw, os.path.join(out_dir, icon_file_name(name)), size):
            made += 1

    # 自制角色：按被引用次数从多到少，最多补前 N 个（并发下载，图床连挂就跳过）
    targets = [(name, extras[name]["image"]) for name in extras if extras[name].get("image")]
    targets.sort(key=lambda item: extras[item[0]].get("scripts", 0), reverse=True)
    targets = targets[:custom_limit]
    if not targets:
        return made

    dead_hosts: set[str] = set()
    fails: dict[str, int] = {}
    lock = threading.Lock()

    def host_of(url: str) -> str:
        return url.split("/")[2] if "//" in url else ""

    def work(item):
        name, url = item
        host = host_of(url)
        with lock:
            if host in dead_hosts:
                return 0
        raw = fetch_icon_bytes(url, cache_dir=cache_dir, timeout=10)
        if not raw:
            with lock:
                fails[host] = fails.get(host, 0) + 1
                if fails[host] >= 2:
                    dead_hosts.add(host)
            return 0
        if write_thumbnail(raw, os.path.join(out_dir, icon_file_name(name)), CUSTOM_ICON_SIZE):
            return 1
        return 0

    with ThreadPoolExecutor(max_workers=10) as pool:
        made += sum(pool.map(work, targets))
    return made


def build_catalog(
    index: ScriptIndex,
    icons_dir: str,
    icon_size: int,
    with_icons: bool,
    icon_mode: str = "inline",
    icons_url_prefix: str = ICON_URL_PREFIX,
    thumbnails_dir: str | None = None,
) -> dict:
    catalog: dict[str, dict] = {}
    for name, record in index.roles.items():
        tokens = for_role(record)
        entry = {
            "t": record.get("role_type"),
            "a": record.get("ability", ""),
            "s": record.get("scripts") or [],
            "k": tokens,
        }
        # 服务器版（url）不在这里塞图标，等 build_library 补完自制角色后再统一赋值
        if with_icons and icon_mode == "inline":
            icon = icon_for(name, icons_dir, icon_size)
            if icon:
                entry["i"] = icon
        catalog[name] = entry
    return catalog


def _num(value, default: int = 0):
    """读夜晚序号：整数保持整数，``1.01`` 这类小数必须原样保留。

    社区剧本用 1.01 / 1.03 / 1.2 把角色插在整数顺序之间，以前 ``int()``
    截断会让这些角色挤在一起、顺序和剧本 JSON 对不上。
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number or number in (float("inf"), float("-inf")):
        return default
    return int(number) if number.is_integer() else number


#: 夜晚章节 -> (页面里用的 key, 章节名, 剧本 JSON 字段)
NIGHT_PHASES = (
    ("first", "首个夜晚", "first_night"),
    ("other", "其他夜晚", "other_night"),
)


def _plausible_night_number(number: float, timeline_max: float) -> bool:
    """剧本序号是否像「直接排在百科时间线上」的数字（而不是 ×100 或超大占位）。"""
    return 0.5 <= number <= max(timeline_max * 2, 2)


def script_night_order(roles: list[dict], night_book: list[dict] | None = None) -> dict[str, list[list]]:
    """按**这一份剧本自己的 JSON** 生成两个夜晚的角色顺序。

    返回 ``{"first": [[角色名, 坐标], ...], "other": [...]}``，坐标和百科的
    ``nightBook.index`` 同一量纲，前端可以直接和固定步骤（黄昏/爪牙信息/黎明……）
    一起排序。自制角色用剧本 JSON 里的 ``firstNight`` / ``otherNight`` 插在相邻
    官方角色之间；同一角色在不同板子里序号不同，所以必须逐板计算，不能共用
    聚合后的 ``extra_roles.jsonl`` 数值。
    """
    night_book = night_book or []
    board = [(role.get("name") or "").strip() for role in roles]
    result: dict[str, list[list]] = {}
    for key, label, field in NIGHT_PHASES:
        wiki: dict[str, float] = {}
        for entry in night_book:
            if entry.get("phase") != label:
                continue
            name = entry.get("name")
            index = entry.get("index")
            if name and isinstance(index, (int, float)):
                wiki[name] = index

        # 剧本 JSON 里有 Night 序号的角色，按序号排序（相同序号保持原表顺序）
        pairs: list[tuple[float, str]] = []
        seen: set[str] = set()
        for role in roles:
            name = (role.get("name") or "").strip()
            if not name or name in seen:
                continue
            number = _num(role.get(field))
            if number > 0:
                seen.add(name)
                pairs.append((number, name))
        pairs.sort(key=lambda item: item[0])

        timeline_max = max(wiki.values(), default=0)
        max_number = max((number for number, _ in pairs), default=0)
        min_number = min((number for number, _ in pairs), default=0)
        anchors = [(i, wiki[name]) for i, (_number, name) in enumerate(pairs) if name in wiki]
        coords: dict[str, float] = {}

        for i, (number, name) in enumerate(pairs):
            if name in wiki:
                coords[name] = wiki[name]
                continue
            previous = None
            following = None
            for position, wiki_index in anchors:
                if position < i:
                    previous = (position, wiki_index)
                elif position > i:
                    following = (position, wiki_index)
                    break
            if previous and following:
                # 夹在两个官方角色之间：按剧本序号线性插值，保住前后顺序
                gap = following[0] - previous[0]
                ratio = (i - previous[0]) / gap if gap else 0.0
                coords[name] = previous[1] + (following[1] - previous[1]) * ratio
            elif previous:
                previous_index = previous[1]
                if _plausible_night_number(number, timeline_max) and number > previous_index:
                    coords[name] = number
                else:
                    # 排在最后一个锚点之后：按剧本序号在剩余时间线里分摊
                    base_number = pairs[previous[0]][0]
                    span = max(timeline_max - previous_index, 0.5)
                    denominator = max_number - base_number
                    ratio = (number - base_number) / denominator if denominator > 0 else 0.5
                    coords[name] = previous_index + min(max(ratio, 0.01), 1.0) * span
            elif following:
                following_index = following[1]
                if _plausible_night_number(number, timeline_max) and number < following_index:
                    coords[name] = number
                else:
                    # 排在第一个锚点之前：按剧本序号分摊到时间线开头
                    next_number = pairs[following[0]][0]
                    span = max(following_index - 1, 0.5)
                    denominator = next_number - min_number
                    ratio = (number - min_number) / denominator if denominator > 0 else 0.5
                    coords[name] = 1 + min(max(ratio, 0.01), 0.99) * span
            else:
                # 整块板子都没有百科锚点：序号在合理范围内就直接用，否则按名次摊开
                if _plausible_night_number(max_number, timeline_max):
                    coords[name] = number
                else:
                    span = max(timeline_max - 1, 0.5)
                    denominator = max_number - min_number
                    ratio = (number - min_number) / denominator if denominator > 0 else 0.5
                    coords[name] = 1 + ratio * span

        # 官方角色在剧本 JSON 里可能没写序号（首夜不行动等），但百科表里有，
        # 这些也要列出来，才能保持整块板子的完整顺序。
        for name in board:
            if name and name not in coords and name in wiki:
                coords[name] = wiki[name]

        # sorted 是稳定的：同坐标时保留剧本原表顺序
        result[key] = [[name, coord] for name, coord in sorted(coords.items(), key=lambda item: item[1])]
    return result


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
    night_book: list[dict] | None = None,
) -> list[dict]:
    """把导入的剧本 JSON 变成「板子库」，并顺手把原创角色补进 catalog。

    只收 5~32 个角色的可开局剧本（再大的基本是角色合集，开不了）。
    ``roles`` 只存 ``[名字, 阵营]``，能力文本统一挂在 catalog 里，避免重复占体积。
    ``night`` 存**这一份剧本自己的**两夜顺序（含坐标），自制角色才能按板子的
    JSON 而不是全局聚合序号插入。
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
                "night": script_night_order(roles, night_book),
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
    icon_mode: str = "inline",
    icons_url_prefix: str = ICON_URL_PREFIX,
    thumbnails_dir: str | None = None,
) -> dict:
    if index is None and not os.path.exists(roles_path):
        raise SystemExit(
            f"缺少 {roles_path}\n"
            "面板需要爬虫数据：先在 botc-crawler 仓库运行\n"
            "  python -m crawler --out data\n"
            "然后把 data/roles.jsonl 和 data/scripts/ 复制到本仓库的 data/ 目录，\n"
            "并运行 python -m panel build-server 重新生成 data/web-icons/ 缩略图。"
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

    catalog = build_catalog(index, icons_dir, icon_size, with_icons, icon_mode, icons_url_prefix, thumbnails_dir)
    data_dir = os.path.dirname(roles_path) or "."
    extras = load_extras(os.path.join(data_dir, "scripts", "extra_roles.jsonl"))
    links = load_bili_links(os.path.join(data_dir, "scripts", "bili_links.json"))
    night_book = load_book(os.path.join(data_dir, "night_order.json"))
    library = build_library(
        os.path.join(data_dir, "scripts", "scripts.jsonl"),
        catalog=catalog,
        extras=extras,
        links=links,
        night_book=night_book,
    )
    custom_icon_count = 0
    if with_icons:
        if icon_mode == "url" and thumbnails_dir:
            # 服务器版：图标统一指向提交好的缩略图文件（官方 + 自制都覆盖）
            for name in list(catalog):
                url = icon_url_for(name, thumbnails_dir, icons_url_prefix)
                if url:
                    catalog[name]["i"] = url
        elif custom_icons:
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
        "nightBook": night_book,
        "jinx": load_rules(os.path.join(os.path.dirname(roles_path) or ".", "jinx.json")),
    }


def render(payload: dict, template_path: str = TEMPLATE) -> str:
    with open(template_path, "r", encoding="utf-8") as fh:
        template = fh.read()
    with open(NIGHT_LOGIC, "r", encoding="utf-8") as fh:
        night_logic = fh.read()
    data = json.dumps(payload, ensure_ascii=False)
    # 防止数据里出现 </script> 提前闭合标签
    data = data.replace("</", "<\\/")
    # 纯逻辑单独成文件，方便 tests/night_logic.test.js 用 Node 直接测
    html = template.replace("/*__NIGHT_LOGIC__*/", night_logic)
    return html.replace("/*__DATA__*/null", data)


def build_server_html(
    script: str = "暗流涌动",
    players: int = 8,
    seed: int = 1,
    roles_path: str = "data/roles.jsonl",
    icons_dir: str = DEFAULT_IMAGES,
    icons_out: str = WEB_ICONS_DIR,
) -> str:
    """服务器版面板 HTML：数据仍内联，但图标走 ``/icons/`` URL。

    缩略图由本地 ``build_thumbnails`` 预生成并提交到 git；服务器构建时不再下载、
    也不再依赖 Pillow，只把 catalog 里的 ``i`` 指向缩略图路径。
    """
    index = ScriptIndex.load(roles_path)
    payload = build_payload(
        script,
        players,
        seed,
        index=index,
        roles_path=roles_path,
        icons_dir=icons_dir,
        with_icons=True,
        custom_icons=False,
        icon_mode="url",
        thumbnails_dir=icons_out,
    )
    return render(payload)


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
