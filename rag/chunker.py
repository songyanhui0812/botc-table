"""把 roles.jsonl / pages.jsonl 切成适合检索的块。

切块策略
--------
* **按角色切**：一个角色 = 一张「卡片块」+ 若干「小节块」。卡片块把
  名称、英文名、类型、剧本、能力揉在一起，专治「只说名字/只说能力」的查询。
* **按小节切**：角色简介、范例、运作方式、善良技巧、邪恶技巧、对抗/伪装、
  相克规则、提示标记各自成块，避免一个 4000 字的角色把整段塞进上下文。
* **长小节二次切分**：按段落贪心打包到 ``max_chars``，段落超长就硬切，
  相邻块留 ``overlap`` 字重叠，防止答案正好被切断。

每块都带 metadata（角色类型、能力类型、剧本、来源链接），检索时可以硬过滤。
"""

from __future__ import annotations

import hashlib
import json
import os
import re

DEFAULT_MAX_CHARS = 700
DEFAULT_OVERLAP = 80
MIN_CHARS = 60  # 太短的块合并进上一块

#: 角色小节 -> (chunk kind, 权重提示文字)
ROLE_SECTIONS = {
    "overview": ("overview", "角色简介"),
    "examples": ("examples", "范例"),
    "how_to_run": ("how_to_run", "运作方式"),
    "tokens": ("tokens", "提示标记"),
    "rules_detail": ("rules_detail", "规则细节"),
    "background": ("background", "背景故事"),
}


def split_text(text: str, max_chars: int = DEFAULT_MAX_CHARS, overlap: int = DEFAULT_OVERLAP) -> list[str]:
    """按段落打包，超长段落硬切并带重叠。"""
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    pieces: list[str] = []
    buf = ""
    for para in paragraphs:
        if len(para) > max_chars:
            if buf:
                pieces.append(buf)
                buf = ""
            start = 0
            while start < len(para):
                pieces.append(para[start : start + max_chars])
                start += max_chars - overlap
            continue
        if len(buf) + len(para) + 2 <= max_chars:
            buf = f"{buf}\n\n{para}" if buf else para
        else:
            pieces.append(buf)
            tail = buf[-overlap:] if overlap and buf else ""
            buf = f"{tail}\n{para}" if tail else para
    if buf:
        pieces.append(buf)
    return [p.strip() for p in pieces if p.strip()]


def _chunk_id(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:12]


def _meta(record: dict, kind: str, **extra) -> dict:
    meta = {
        "kind": kind,
        "name": record.get("name"),
        "english_name": record.get("english_name"),
        "role_type": record.get("role_type"),
        "ability_types": record.get("ability_types") or [],
        "scripts": record.get("scripts") or [],
        "url": record.get("url"),
        "source": "roles",
    }
    meta.update(extra)
    return meta


def chunks_from_role(record: dict, max_chars: int = DEFAULT_MAX_CHARS, overlap: int = DEFAULT_OVERLAP) -> list[dict]:
    """一个角色 -> 多个块。"""
    name = record["name"]
    chunks: list[dict] = []

    def add(kind: str, text: str, part: str = "", **extra) -> None:
        text = (text or "").strip()
        if not text:
            return
        for i, piece in enumerate(split_text(text, max_chars, overlap)):
            suffix = part + (f"（{i + 1}）" if i else "")
            # 小节块正文本身不含角色名，补上《名字》后「洗衣妇怎么伪装」这类
            # 点名查询才能命中她自己，而不是命中谈论她的别的页面。
            body = piece if kind == "card" else f"《{name}》{part}：{piece}" if part else f"《{name}》：{piece}"
            chunks.append(
                {
                    "id": _chunk_id(name, kind, suffix),
                    "text": body,
                    "meta": _meta(record, kind, part=suffix, **extra),
                }
            )

    header = f"《{name}》"
    if record.get("english_name"):
        header += f"（{record['english_name']}）"
    header += f"。类型：{record.get('role_type') or '未知'}"
    if record.get("ability_types"):
        header += f"。能力类型：{'、'.join(record['ability_types'])}"
    if record.get("scripts"):
        header += f"。剧本：{'、'.join(record['scripts'])}"
    add("card", f"{header}。能力：{record.get('ability') or '（无）'}")
    add("ability", record.get("ability", ""))

    for key, (kind, label) in ROLE_SECTIONS.items():
        add(kind, record.get(key, ""), part=label)

    tips = record.get("tips") or {}
    add("tips_good", tips.get("good", ""), part="作为善良")
    add("tips_evil", tips.get("evil", ""), part="作为邪恶")
    add("tips", tips.get("general", ""), part="通用技巧")

    counters = record.get("counters") or {}
    if counters:
        text = "\n\n".join(f"【{k}】{v}" for k, v in counters.items())
        add("counters", text, part="对抗与伪装")

    if record.get("jinx"):
        text = "\n".join(f"与{j['with']}相克：{j['text']}" for j in record["jinx"])
        add("jinx", text, part="相克规则")

    return chunks


def chunks_from_page(page: dict, max_chars: int = DEFAULT_MAX_CHARS, overlap: int = DEFAULT_OVERLAP) -> list[dict]:
    """规则/剧本/术语页 -> 多个块（按小节）。"""
    title = page["title"]
    chunks: list[dict] = []

    def add(kind: str, text: str, section: str = "") -> None:
        text = (text or "").strip()
        if not text:
            return
        for i, piece in enumerate(split_text(text, max_chars, overlap)):
            chunks.append(
                {
                    "id": _chunk_id(title, section, str(i)),
                    "text": f"《{title}》{section}：{piece}" if section else f"《{title}》：{piece}",
                    "meta": {
                        "kind": kind,
                        "title": title,
                        "section": section,
                        "url": page.get("url"),
                        "source": "pages",
                    },
                }
            )

    add("rule_lead", page.get("lead", ""), "导语")
    for section in page.get("sections") or []:
        add("rule", section.get("text", ""), section.get("title", ""))
    return chunks


def build_chunks(
    roles_path: str = "data/roles.jsonl",
    pages_path: str = "data/pages.jsonl",
    max_chars: int = DEFAULT_MAX_CHARS,
    overlap: int = DEFAULT_OVERLAP,
    include_pages: bool = True,
) -> list[dict]:
    chunks: list[dict] = []
    with open(roles_path, "r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                chunks.extend(chunks_from_role(json.loads(line), max_chars, overlap))
    if include_pages and os.path.exists(pages_path):
        with open(pages_path, "r", encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    chunks.extend(chunks_from_page(json.loads(line), max_chars, overlap))
    return chunks
