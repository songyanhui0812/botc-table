"""把一篇「剧本社区」专栏解析成结构化记录。

专栏正文的结构（观察到的）：
* 固定的展馆片头语（可丢弃）
* 「本期介绍的是由 … @作者 带来的剧本《剧名》」
* 【剧本介绍】一段设计思路
* 【自制角色介绍】若干「【角色名】角色类型：… 能力标签：… 角色简介：… 角色能力：…」
* 一张剧本卡图（角色表通常在图里，正文不含角色清单）
"""

from __future__ import annotations

import html
import re

TAG_RE = re.compile(r"<(?:br\s*/?|/p|/div|/h\d|/li)>", re.I)
IMG_RE = re.compile(r'<img[^>]+src="([^"]+)"', re.I)
HREF_RE = re.compile(r'href="([^"]+)"', re.I)
ISSUE_RE = re.compile(r"第\s*(\d+)\s*期")
BOOK_RE = re.compile(r"《([^》]+)》")
MENTION_RE = re.compile(r"@([\w\u4e00-\u9fff\-－·]{1,24})")
ROLE_HEAD_RE = re.compile(r"【([^【】]{1,16})】")
ROLE_FIELD_RE = re.compile(r"(角色类型|角色定位|能力标签|角色简介|角色能力|背景故事|范例|运作方式|提示标记|规则细节)[：:]")

BOILERPLATE_HINTS = ("欢迎来访博物馆", "剧本艺术展", "DIY的前沿资讯站", "点赞、投币与收藏")

#: 这些「【…】」是小节标题而不是角色名（例：【说明资料表】【作者的话】）
SECTION_TITLES = {
    "剧本介绍",
    "作者的话",
    "背景故事",
    "自制角色介绍",
    "角色介绍",
    "角色列表",
    "说明资料表",
    "说书人建议",
    "相克规则",
    "本期剧本",
    "玩法说明",
    "剧本特色",
}


def html_to_text(content: str) -> str:
    text = re.sub(r"<script.*?</script>", "", content, flags=re.S | re.I)
    text = TAG_RE.sub("\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    text = text.replace("\u200b", "").replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def parse_roles(text: str) -> list[dict]:
    """从正文里抠「自制角色」块；没有时返回空列表。"""
    roles: list[dict] = []
    heads = list(ROLE_HEAD_RE.finditer(text))
    for i, head in enumerate(heads):
        name = head.group(1).strip()
        if name in SECTION_TITLES:
            continue
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        block = text[head.end() : end].strip()
        if not ROLE_FIELD_RE.search(block):
            continue
        fields: dict[str, str] = {}
        marks = list(ROLE_FIELD_RE.finditer(block))
        for j, mark in enumerate(marks):
            value_end = marks[j + 1].start() if j + 1 < len(marks) else len(block)
            value = block[mark.end() : value_end].strip(" ：:\n")
            fields[mark.group(1)] = value
        if not (fields.get("角色类型") or fields.get("角色能力")):
            continue
        roles.append(
            {
                "name": name,
                "role_type": fields.get("角色类型", ""),
                "role_tag": fields.get("角色定位", ""),
                "ability_tags": [t for t in re.split(r"[、，,/\s]+", fields.get("能力标签", "")) if t],
                "summary": fields.get("角色简介", ""),
                "ability": fields.get("角色能力", ""),
                "background": fields.get("背景故事", ""),
                "examples": fields.get("范例", ""),
                "how_to_run": fields.get("运作方式", ""),
                "tokens": fields.get("提示标记", ""),
                "rules_detail": fields.get("规则细节", ""),
            }
        )
    return roles


def parse_article(cv: int, data: dict) -> dict:
    title = (data.get("title") or "").strip()
    content = data.get("content") or ""
    text = html_to_text(content)

    issue_match = ISSUE_RE.search(title)
    book_match = BOOK_RE.search(title)
    name = book_match.group(1).strip() if book_match else ""

    # 去掉片头套话，剩下的才是这一期的信息
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    body = [ln for ln in lines if not any(hint in ln for hint in BOILERPLATE_HINTS)]

    intro = ""
    intro_match = re.search(r"【剧本介绍】(.+?)(?:【|$)", "\n".join(body), re.S)
    if intro_match:
        intro = intro_match.group(1).strip()

    authors = []
    for mention in MENTION_RE.findall("\n".join(body)):
        if mention not in authors and mention not in ("染钟楼",):
            authors.append(mention)

    images = list(dict.fromkeys((data.get("image_urls") or []) + (data.get("origin_image_urls") or [])))
    links = list(dict.fromkeys(HREF_RE.findall(content)))

    return {
        "cv": cv,
        "url": f"https://www.bilibili.com/read/cv{cv}/",
        "title": title,
        "issue": int(issue_match.group(1)) if issue_match else None,
        "script_name": name,
        "authors": authors,
        "publish_time": data.get("publish_time"),
        "summary": (data.get("summary") or "").strip(),
        "intro": intro,
        "roles": parse_roles("\n".join(body)),
        "images": images,
        "links": links,
        "text": "\n".join(body),
        "text_length": len("\n".join(body)),
        "image_count": len(images),
        "has_role_text": bool(parse_roles("\n".join(body))),
    }
