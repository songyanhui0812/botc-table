"""把角色页的「提示标记」文本解析成结构。

原始文本长这样（`tokens` 字段）：

    死亡

    放置时机：在小恶魔夜晚行动并选择了玩家后放置。
    放置条件：……在该玩家的角色标记旁放置……
    移除时机：在黎明时宣布死亡玩家后……

有的角色有多个标记，第二个标记又是「名称 + 三个时机」，所以解析成
``[{names, place_when, place_condition, remove_when}]``，供夜晚流程面板
和规则引擎直接使用。
"""

from __future__ import annotations

import re

LABELS = {
    "放置时机": "place_when",
    "放置条件": "place_condition",
    "移除时机": "remove_when",
    "移除条件": "remove_when",
}

LABEL_RE = re.compile(r"^(放置时机|放置条件|移除时机|移除条件)\s*[：:]\s*(.*)$", re.S)
#: 一个名称行里可能用这些符号并列多个标记，如「提名善良方&提名邪恶方」
NAME_SPLIT = re.compile(r"[&＆、，,和及与／/]")
#: 这些「名称」其实是「本角色没有提示标记」或者占位符
PLACEHOLDERS = {"无", "没有", "无标记", "-", "——", "/", "／", "—"}


def _new() -> dict:
    return {
        "names": [],
        "place_when": "",
        "place_condition": "",
        "remove_when": "",
    }


def parse_tokens(text: str | None) -> list[dict]:
    if not text or not text.strip():
        return []
    tokens: list[dict] = []
    current: dict | None = None
    new_group = True
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            new_group = True
            continue
        line = line.lstrip("*# ").strip()
        match = LABEL_RE.match(line)
        if match:
            if current is None:
                current = _new()
                tokens.append(current)
            key = LABELS[match.group(1)]
            value = match.group(2).strip()
            current[key] = f"{current[key]}\n{value}".strip() if current[key] else value
            new_group = False
            continue
        if new_group or current is None:
            # 名称行通常很短（「死亡」「提名邪恶方」）；带句号/冒号的长句是散文
            # （如红唇女郎条目里那段建议），不能当标记名，直接忽略。
            if len(line) > 16 or re.search(r"[。：；！？]", line):
                current = None
                new_group = False
                continue
            current = _new()
            tokens.append(current)
        current["names"].extend(n for n in (p.strip() for p in NAME_SPLIT.split(line)) if n)
        new_group = False

    # 清洗：去掉「无」这类占位名称，以及只有名称没有时机的残块
    cleaned: list[dict] = []
    for token in tokens:
        token["names"] = [n for n in token["names"] if n not in PLACEHOLDERS]
        has_timing = bool(token["place_when"] or token["place_condition"] or token["remove_when"])
        if token["names"] and has_timing:
            cleaned.append(token)
    return cleaned


def for_role(record: dict) -> list[dict]:
    return parse_tokens(record.get("tokens"))


def collect(roles: list[dict]) -> dict[str, list[dict]]:
    """``{角色名: [标记...]}``，只保留有标记的角色。"""
    out = {}
    for record in roles:
        tokens = for_role(record)
        if tokens:
            out[record["name"]] = tokens
    return out
