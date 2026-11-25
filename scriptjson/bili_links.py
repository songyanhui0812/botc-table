"""把剧本 JSON 里的剧本和 B 站「剧本社区」的期号对上。

B 站那 1168 篇只给了「第 N 期《剧名》」，剧本 JSON 给的是结构化角色表，两边
唯一的公共键就是**剧名**。剧名里会混进书名号、版本号、井号、空格，所以先归一化
再精确匹配（不做模糊匹配，宁可漏也不要错配）。
"""

from __future__ import annotations

import json
import os
import re

#: 书名号、引号、括号、井号、空格、常见分隔符
STRIP_CHARS = re.compile(r"[《》〈〉「」『』“”‘’\"'#＃\s·•.。,，:：;；!！?？()（）\[\]【】\-–—_/／]")


def normalize_name(name: str) -> str:
    text = STRIP_CHARS.sub("", name or "")
    # 去掉结尾的版本号：V1.0 / v2 / 1.3版
    text = re.sub(r"(?i)v?\d+(\.\d+)*版?$", "", text)
    return text.lower()


def build_links(catalog_path: str = "data/bili/catalog.jsonl") -> dict[str, dict]:
    links: dict[str, dict] = {}
    if not os.path.exists(catalog_path):
        return links
    with open(catalog_path, "r", encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            row = json.loads(line)
            name = (row.get("script_name") or "").strip()
            if not name or not row.get("issue"):
                continue
            key = normalize_name(name)
            if not key:
                continue
            old = links.get(key)
            # 同期名重复时保留期号最小的那一篇（通常是最早的正式介绍）
            if old and old["issue"] <= row["issue"]:
                continue
            links[key] = {
                "script_name": name,
                "issue": row["issue"],
                "cv": row.get("cv"),
                "url": row.get("url"),
                "title": row.get("title"),
            }
    return links


def attach(scripts: list[dict], links: dict[str, dict]) -> int:
    """给板子库里的每个剧本挂上 B 站期号，返回命中数。"""
    hits = 0
    for script in scripts:
        link = links.get(normalize_name(script.get("name") or ""))
        if link:
            script["issue"] = link["issue"]
            script["url"] = link["url"]
            hits += 1
    return hits


def write_links(out_path: str = "data/scripts/bili_links.json", catalog_path: str = "data/bili/catalog.jsonl") -> dict:
    links = build_links(catalog_path)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(links, fh, ensure_ascii=False, indent=1)
    return links
