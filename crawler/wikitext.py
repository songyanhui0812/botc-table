"""wikitext -> 结构化数据。

钟楼百科的角色条目有非常稳定的骨架：

    [[File:imp.png|link=小恶魔|200px]]
    == 背景故事 ==
    == 角色能力 ==
    == 角色简介 ==
    == 范例 ==
    == 运作方式 ==
    == 提示标记 ==
    == 规则细节 ==             （部分角色有）
    == 提示与技巧 ==           （部分角色按善良 / 邪恶再分小节）
    == 对抗小恶魔 == / == 伪装成小恶魔 ==
    == 角色信息 ==
    * 英文名：Imp
    * 所属剧本：[[暗流涌动]]
    * 角色类型：[[恶魔]]
    * 角色能力类型：[[角色变化]]、[[死亡触发能力]]

因此不需要 HTML 解析器，正则 + 分节就够，而且比 DOM 更抗改版。
"""

from __future__ import annotations

import re

# ---------------------------------------------------------------- 常量 / 正则

NAMESPACE_PREFIXES = (
    "file",
    "文件",
    "image",
    "图像",
    "category",
    "分类",
    "模板",
    "template",
    "特殊",
    "special",
    "帮助",
    "help",
)

HEADING_RE = re.compile(r"^(={2,6})\s*(.+?)\s*\1\s*$", re.M)
FILE_RE = re.compile(r"\[\[(?:File|文件|Image|图像):((?:[^\[\]]|\[\[[^\]]*\]\])*)\]\]", re.I)
REF_RE = re.compile(r"<ref[^>]*>.*?</ref>|<ref[^>]*/>", re.I | re.S)
TAG_RE = re.compile(r"</?(?:br|p|div|span|center|small|big|u|s|sup|sub|code|nowiki)\b[^>]*/?>", re.I)
TEMPLATE_RE = re.compile(r"\{\{[^{}]*\}\}")
LINK_RE = re.compile(r"\[\[([^\[\]|#]+)(?:#[^\[\]|]*)?(?:\|([^\[\]]*))?\]\]")
EXTLINK_RE = re.compile(r"\[(https?://[^\s\]]+)\s+([^\]]*)\]")
COMMENT_RE = re.compile(r"<!--.*?-->", re.S)

ROLE_TYPES = ("镇民", "外来者", "爪牙", "恶魔", "旅行者", "传奇角色", "奇遇角色")

TIPS_KEYS = {
    "提示与技巧": "general",
    "提示与技巧（作为善良）": "good",
    "提示与技巧（作为善良阵营）": "good",
    "提示与技巧（作为邪恶）": "evil",
    "提示与技巧（作为邪恶阵营）": "evil",
}

#: 章节标题 -> 结构化字段名
SECTION_FIELDS = {
    "背景故事": "background",
    "角色能力": "ability",
    "角色简介": "overview",
    "范例": "examples",
    "示例": "examples",
    "运作方式": "how_to_run",
    "提示标记": "tokens",
    "规则细节": "rules_detail",
}


# ------------------------------------------------------------------ 基础工具
def split_sections(text: str) -> tuple[str, list[dict]]:
    """把条目切成 ``(导语, [{"level","title","body"}...])``。

    支持多级标题：二级标题下的三级标题会作为独立 section 返回，但会带上
    ``parent`` 字段，方便还原层级。
    """
    text = COMMENT_RE.sub("", text)
    matches = list(HEADING_RE.finditer(text))
    lead = text[: matches[0].start()] if matches else text
    sections: list[dict] = []
    stack: list[str] = []
    for idx, match in enumerate(matches):
        level = len(match.group(1))
        title = match.group(2).strip()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        body = text[match.end() : end]
        while stack and len(stack) >= level - 1:
            stack.pop()
        sections.append(
            {
                "level": level,
                "title": title,
                "body": body,
                "parent": stack[-1] if stack else None,
            }
        )
        stack.append(title)
    return lead, sections


def strip_markup(text: str) -> str:
    """把 wikitext 变成可读纯文本（保留换行结构）。"""
    text = COMMENT_RE.sub("", text)
    text = REF_RE.sub("", text)
    text = FILE_RE.sub("", text)
    text = EXTLINK_RE.sub(lambda m: m.group(2) or m.group(1), text)
    # 链接 -> 显示文本（没有显示文本就用目标页名）
    text = LINK_RE.sub(lambda m: (m.group(2) or m.group(1)).strip(), text)
    text = TEMPLATE_RE.sub("", text)
    text = TAG_RE.sub(lambda m: "\n" if m.group(0).lower().startswith("<br") else "", text)
    text = re.sub(r"'{2,5}", "", text)  # 粗体 / 斜体
    text = re.sub(r"^[*#:;]+\s*", "", text, flags=re.M)  # 列表符号
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    text = re.sub(r"[ \t\u3000]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_links(text: str) -> list[str]:
    """抽取条目里的站内链接目标（去重、去命名空间、排除自身）。"""
    seen: list[str] = []
    for match in LINK_RE.finditer(FILE_RE.sub("", text)):
        target = match.group(1).strip()
        if not target:
            continue
        low = target.lower()
        if any(low.startswith(prefix + ":") for prefix in NAMESPACE_PREFIXES):
            continue
        if target not in seen:
            seen.append(target)
    return seen


def _split_values(text: str) -> list[str]:
    """``A、B、C`` / ``A，B`` / ``A, B`` -> 列表。"""
    parts = re.split(r"[、，,;；/|]", strip_markup(text))
    return [p.strip() for p in parts if p.strip()]


# --------------------------------------------------------------- gallery 解析
def parse_galleries(text: str) -> list[dict]:
    """解析 ``<gallery>`` 块，并按所在章节分组。

    每个条目形如 ``File:Grandmother.png|link=祖母|[[祖母]]``，
    返回 ``[{"section": "镇民", "entries": [{"file","link","caption"}]}]``。
    """
    groups: list[dict] = []
    # 用章节位置给每个 gallery 定位
    headings = [(m.start(), m.group(2).strip()) for m in HEADING_RE.finditer(text)]
    for match in re.finditer(r"<gallery[^>]*>(.*?)</gallery>", text, re.S | re.I):
        section = ""
        for pos, title in headings:
            if pos < match.start():
                section = title
            else:
                break
        entries: list[dict] = []
        for line in match.group(1).splitlines():
            line = line.strip()
            if not line or not line.lower().startswith(("file:", "文件:", "image:", "图像:")):
                continue
            payload = re.sub(r"^(?:file|文件|image|图像):", "", line, flags=re.I)
            parts = [p.strip() for p in payload.split("|")]
            file_name = parts[0]
            link = ""
            caption = ""
            for part in parts[1:]:
                low = part.lower()
                if low.startswith("link="):
                    link = part.split("=", 1)[1].strip()
                elif part.startswith("[[") or part.startswith("[["):
                    caption = part
                elif not low.startswith(("alt=", "width", "height", "px", "class", "style")):
                    if not caption:
                        caption = part
            entries.append({"file": file_name, "link": link, "caption": strip_markup(caption)})
        if entries:
            groups.append({"section": section, "entries": entries})
    return groups


# ---------------------------------------------------------------- 角色信息框
def parse_role_info(body: str) -> dict[str, list[str]]:
    """解析 ``== 角色信息 ==`` 里的 ``* 键：值`` 列表。"""
    info: dict[str, list[str]] = {}
    for line in body.splitlines():
        line = line.strip()
        if not line.startswith("*") and not line.startswith("|"):
            continue
        line = line.lstrip("*|").strip()
        match = re.match(r"^([^：:]{1,12})\s*[：:]\s*(.+)$", line)
        if not match:
            continue
        key = match.group(1).strip()
        values = _split_values(match.group(2))
        if values:
            info.setdefault(key, []).extend(values)
    return info


# --------------------------------------------------------------------- 角色
def parse_role(name: str, wikitext: str, image_url: str | None = None) -> dict:
    """把一个角色条目的 wikitext 解析成 AI 可用的结构化记录。"""
    lead, sections = split_sections(wikitext)

    record: dict = {
        "name": name,
        "english_name": None,
        "role_type": None,
        "role_subtype": None,
        "scripts": [],
        "ability_types": [],
        "ability": "",
        "ability_raw": "",
        "background": "",
        "overview": "",
        "examples": "",
        "how_to_run": "",
        "tokens": "",
        "rules_detail": "",
        "tips": {},
        "counters": {},  # 对抗X / 伪装成X
        "extra_sections": {},
        "sections": [],
        "links": [],
        "image": image_url,
        "word_count": 0,
    }

    for section in sections:
        title = section["title"]
        body = section["body"]
        plain = strip_markup(body)
        record["sections"].append({"title": title, "text": plain})

        if title == "角色信息":
            info = parse_role_info(body)
            if "英文名" in info:
                record["english_name"] = info["英文名"][0]
            if "角色类型" in info:
                record["role_type"] = info["角色类型"][0]
            if "角色子类型" in info or "子类型" in info:
                record["role_subtype"] = (info.get("角色子类型") or info.get("子类型"))[0]
            for key in ("所属剧本", "推荐剧本", "剧本"):
                if key in info:
                    record["scripts"] = info[key]
                    break
            if "角色能力类型" in info:
                record["ability_types"] = info["角色能力类型"]
            continue

        if title in SECTION_FIELDS:
            record[SECTION_FIELDS[title]] = plain
            if SECTION_FIELDS[title] == "ability":
                record["ability_raw"] = body.strip()
            continue

        if title in TIPS_KEYS:
            key = TIPS_KEYS[title]
            if key == "general":
                record["tips"]["general"] = plain
            else:
                record["tips"][key] = plain
            continue

        # 「提示与技巧（作为善良）」这种带括号的变体
        if title.startswith("提示与技巧"):
            key = "good" if "善" in title else "evil" if "恶" in title else "general"
            record["tips"][key] = "\n\n".join(filter(None, [record["tips"].get(key), plain]))
            continue

        if title.startswith("对抗"):
            record["counters"]["对抗:" + title[2:].strip()] = plain
            continue
        if title.startswith("伪装成"):
            record["counters"]["伪装:" + title[3:].strip()] = plain
            continue

        record["extra_sections"][title] = plain

    # 英文名兜底：条目顶部通常是 [[File:imp.png|...]]，文件名多为英文名
    if not record["english_name"]:
        file_match = FILE_RE.search(wikitext)
        if file_match:
            file_name = file_match.group(1).split("|")[0].strip()
            stem = re.sub(r"\.(png|jpg|jpeg|gif|webp)$", "", file_name, flags=re.I)
            stem = re.sub(r"(_new|new)$", "", stem, flags=re.I)
            if re.fullmatch(r"[A-Za-z][A-Za-z' \-]{1,30}", stem):
                record["english_name"] = stem.replace("_", " ").title()

    # 角色类型不在这里兜底：类型页的 gallery 里会引用别的类型（传奇角色页里
    # 就写着「旅行者」），全篇扫 ROLE_TYPES 会误判。类型交给索引页交叉推导。

    record["links"] = extract_links(wikitext)
    record["word_count"] = len(re.sub(r"\s+", "", "".join(s["text"] for s in record["sections"])))
    return record


# ------------------------------------------------------------------ 相克规则
def parse_jinx(wikitext: str) -> list[dict]:
    """解析「相克规则」页：``[[A]]与[[B]]：规则内容``。

    该页每个小节都可能有不同格式，统一按「行」扫，能识别的行入库，
    识别不了的原文保留在 ``raw`` 里，避免丢信息。
    """
    _, sections = split_sections(wikitext)
    rules: list[dict] = []
    pair_re = re.compile(
        r"^\s*\[\[([^\[\]|]+)\]\][\s　]*与[\s　]*\[\[([^\[\]|]+)\]\][\s　]*[：:]\s*(.+)$"
    )
    for section in sections:
        # 「相关说明」只是通用解释，不是具体角色组合；其余小节（含
        # 「与华灯初上系列角色相关的相克规则」「建议额外设立的组合」）都要收
        if section["title"].startswith("相关说明"):
            continue
        for line in section["body"].splitlines():
            line = line.strip()
            if not line or line.startswith("="):
                continue
            match = pair_re.match(line)
            if match:
                rules.append(
                    {
                        "role_a": match.group(1).strip(),
                        "role_b": match.group(2).strip(),
                        "text": strip_markup(match.group(3)),
                        "group": section["title"],
                    }
                )
            else:
                rules.append(
                    {
                        "role_a": None,
                        "role_b": None,
                        "text": strip_markup(line),
                        "group": section["title"],
                        "raw": line,
                    }
                )
    return rules


# ---------------------------------------------------------------- 夜晚顺序
def parse_night_order(wikitext: str) -> list[dict]:
    """解析「夜晚行动顺序一览」。

    每行：``[[File:Imp.png|link=小恶魔|50px]]'''小恶魔'''：说明（调整理由：…）``
    """
    _, sections = split_sections(wikitext)
    result: list[dict] = []
    for section in sections:
        phase = section["title"]
        index = 0
        for line in section["body"].splitlines():
            line = line.strip()
            if not line:
                continue
            bold = re.search(r"'''(.+?)'''", line)
            if not bold:
                continue
            name = bold.group(1).strip()
            rest = line[bold.end() :].lstrip()
            rest = rest.lstrip("：:　 ").strip()
            note = ""
            note_match = re.search(r"[（(]调整理由[：:](.+?)[）)]", rest)
            if note_match:
                note = note_match.group(1).strip()
                rest = (rest[: note_match.start()] + rest[note_match.end() :]).strip()
            link_match = re.search(r"link=([^|\]]+)", line)
            index += 1
            result.append(
                {
                    "phase": phase,  # 首个夜晚 / 其他夜晚
                    "index": index,
                    "name": name,
                    "page": link_match.group(1).strip() if link_match else None,
                    "action": strip_markup(rest),
                    "note": note,
                }
            )
    return result
