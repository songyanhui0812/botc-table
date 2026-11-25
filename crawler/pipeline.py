"""抓取流程编排：发现 -> 抓取 -> 解析 -> 落盘。

一次完整抓取只需约 20 次 API 请求：
全站 400 多个条目按 50 个一批取 wikitext，然后在本地判断哪些是角色页
（有「== 角色信息 ==」小节）、哪些是索引页（类型页 / 剧本页，用 gallery 列角色）。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from .client import WikiClient
from .wikitext import (
    ROLE_TYPES,
    extract_links,
    parse_galleries,
    parse_jinx,
    parse_night_order,
    parse_role,
    split_sections,
    strip_markup,
)

#: 索引页：按角色类型索引 & 按剧本索引。gallery 里列出的角色会被交叉核对。
INDEX_PAGES = [
    # 按类型
    "镇民",
    "外来者",
    "爪牙",
    "恶魔",
    "旅行者",
    "传奇角色",
    "奇遇角色",
    # 按剧本
    "暗流涌动",
    "黯月初升",
    "梦殒春宵",
    "游园惊梦",
    "无名之墓",
    "凶宅魅影",
    "实验性角色",
    "绝世演出",
    "无上愉悦",
    "窃窃私语",
    "华灯初上",
    "山雨欲来",
]

SCRIPT_PAGES = {
    "暗流涌动",
    "黯月初升",
    "梦殒春宵",
    "游园惊梦",
    "无名之墓",
    "凶宅魅影",
    "实验性角色",
    "绝世演出",
    "无上愉悦",
    "窃窃私语",
    "华灯初上",
    "山雨欲来",
}

JINX_PAGE = "相克规则"
NIGHT_ORDER_PAGE = "夜晚行动顺序一览"


def _site_url(base: str, title: str) -> str:
    return f"{base}/index.php?title={urllib.parse.quote(title)}"


def _safe_filename(title: str) -> str:
    """把页面标题变成 Windows 也吃得下的文件名。

    中文文件名本身没问题，真正会炸的是 ``\\ / : * ? " < > |`` 和超过 255
    字符的路径（长标题 URL 编码后必超），所以：非法字符换掉、截断到 60 字、
    前面加短哈希防重名。
    """
    digest = hashlib.sha1(title.encode("utf-8")).hexdigest()[:8]
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", title).strip()[:60]
    return f"{digest}_{cleaned}"


class Crawler:
    def __init__(
        self,
        client: WikiClient,
        out_dir: str = "data",
        download_images: bool = False,
        export_markdown: bool = False,
        only: set[str] | None = None,
        limit: int | None = None,
        verbose: bool = True,
    ) -> None:
        self.client = client
        self.out_dir = out_dir
        self.download_images = download_images
        self.export_markdown = export_markdown
        self.only = only
        self.limit = limit
        self.verbose = verbose
        self.base = client.api.rsplit("/api.php", 1)[0]
        self.started = time.time()
        self.report: dict = {"warnings": []}

    # ------------------------------------------------------------------ 工具
    def _warn(self, msg: str) -> None:
        self.report["warnings"].append(msg)
        if self.verbose:
            print(f"  ! {msg}", flush=True)

    def _write_json(self, relpath: str, payload) -> str:
        path = os.path.join(self.out_dir, relpath)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        return path

    # -------------------------------------------------------------- 1. 发现
    def discover(self) -> tuple[dict[str, dict], dict[str, dict]]:
        """返回 (role_targets, index_groups)。

        role_targets: ``{角色名: {"appearances": [{"page","section"}], "file": "Imp.png"}}``
        """
        titles = self.client.all_pages()
        self.report["pages_total"] = len(titles)
        raw = self.client.wikitext(titles)
        self.raw_pages = raw

        # 全站 wikitext 落盘，作为原始备份（wiki 小，一共几 MB）
        raw_dir = os.path.join(self.out_dir, "raw")
        os.makedirs(raw_dir, exist_ok=True)
        manifest: dict[str, str] = {}
        for title, item in raw.items():
            file_name = _safe_filename(title) + ".wiki"
            manifest[file_name] = title
            with open(os.path.join(raw_dir, file_name), "w", encoding="utf-8") as fh:
                fh.write(item["content"])
        with open(os.path.join(raw_dir, "_manifest.json"), "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, ensure_ascii=False, indent=2)

        role_targets: dict[str, dict] = {}
        index_groups: dict[str, dict] = {}

        for title in titles:
            item = raw.get(title)
            if not item:
                continue
            content = item["content"]
            has_info = "== 角色信息 ==" in content
            groups = parse_galleries(content)
            if not groups:
                continue
            index_groups[title] = {"groups": groups}
            for group in groups:
                for entry in group["entries"]:
                    target = entry["link"] or entry["caption"]
                    if not target or target not in raw:
                        continue
                    entry_info = role_targets.setdefault(
                        target, {"appearances": [], "file": entry["file"], "from": []}
                    )
                    entry_info["appearances"].append(
                        {"page": title, "section": group["section"]}
                    )
                    if entry["file"] and not entry_info.get("file"):
                        entry_info["file"] = entry["file"]

        # 角色页判定：有「角色信息」小节；或是只有「角色能力」、没有 gallery 的
        # 变体角色页（如「戏子（改）」）。索引页（类型页 / 剧本页）一律排除，
        # 它们靠 gallery 引用角色，本身不是角色。
        role_names: list[str] = []
        for title in titles:
            content = raw.get(title, {}).get("content", "")
            if not content or title in INDEX_PAGES:
                continue
            if "== 角色信息 ==" in content:
                role_names.append(title)
            elif "== 角色能力 ==" in content and "<gallery" not in content.lower():
                role_names.append(title)

        self.report["index_pages"] = sorted(index_groups)
        self.report["role_candidates"] = len(role_names)

        if self.only:
            role_names = [n for n in role_names if n in self.only]
        if self.limit:
            role_names = role_names[: self.limit]

        return {"names": sorted(role_names), "targets": role_targets}, index_groups

    # -------------------------------------------------------- 2. 推导类型/剧本
    def _derive_meta(self, name: str, targets: dict, record: dict) -> dict:
        appearances = targets.get(name, {}).get("appearances", [])
        scripts: list[str] = list(record.get("scripts") or [])
        role_type = record.get("role_type")
        collections: list[dict] = []

        for app in appearances:
            page, section = app["page"], app["section"]
            if page in SCRIPT_PAGES and section in ROLE_TYPES:
                if page not in scripts:
                    scripts.append(page)
                if not role_type:
                    role_type = section
            elif page in ROLE_TYPES and section in SCRIPT_PAGES:
                if page in ROLE_TYPES:
                    role_type = role_type or page
                if section not in scripts:
                    scripts.append(section)
            elif page in ROLE_TYPES:
                role_type = role_type or page
                collections.append({"page": page, "section": section})
            elif page in SCRIPT_PAGES:
                # 剧本页里还挂着「包含于卡牌版中的实验性角色」这类附加清单，
                # 出现在这些小节里不等于属于该剧本（利维坦就被这样标进了暗流涌动）。
                if section in ROLE_TYPES:
                    if page not in scripts:
                        scripts.append(page)
                else:
                    collections.append({"page": page, "section": section})
            else:
                collections.append({"page": page, "section": section})

        record["scripts"] = scripts
        record["role_type"] = role_type
        record["collections"] = collections
        return record

    # ------------------------------------------------------------- 3. 抓角色
    def crawl_roles(self, names: list[str], targets: dict) -> list[dict]:
        roles: list[dict] = []
        # 图片直链：先收集角色页顶部的 File:xxx.png
        file_of: dict[str, str] = {}
        for name in names:
            content = self.raw_pages[name]["content"]
            file_name = targets.get(name, {}).get("file")
            if not file_name:
                head = content.strip().splitlines()[0] if content.strip() else ""
                if head.lower().startswith(("[[file:", "[[文件:")):
                    file_name = head.split(":", 1)[1].split("|")[0].strip()
            if file_name:
                file_of[name] = file_name

        images: dict[str, dict] = {}
        file_list = sorted({f"File:{f}" if not f.lower().startswith(("file:", "文件:")) else f for f in file_of.values()})
        if file_list:
            images = self.client.imageinfo(file_list)
            self.report["images_indexed"] = len(images)

        for name in names:
            item = self.raw_pages[name]
            file_name = file_of.get(name)
            image_url = None
            if file_name:
                key = file_name if file_name.lower().startswith(("file:", "文件:")) else f"File:{file_name}"
                image_url = (images.get(key) or {}).get("url")
            record = parse_role(name, item["content"], image_url=image_url)
            record = self._derive_meta(name, targets, record)
            record["url"] = _site_url(self.base, name)
            record["revision_id"] = item.get("revid")
            record["fetched_at"] = item.get("timestamp")
            record["image_file"] = file_name
            roles.append(record)
            if self.verbose and len(roles) % 25 == 0:
                print(f"  [parse] {len(roles)}/{len(names)} 个角色", flush=True)

        roles.sort(key=lambda r: (ROLE_TYPES.index(r["role_type"]) if r["role_type"] in ROLE_TYPES else 99, r["name"]))
        return roles

    # --------------------------------------------------------- 4. 其它知识页
    def crawl_knowledge_pages(self, role_names: set[str]) -> list[dict]:
        pages: list[dict] = []
        for title, item in self.raw_pages.items():
            if title in role_names:
                continue
            content = item["content"]
            lead, sections = split_sections(content)
            if len(content) < 200 and not sections:
                continue
            pages.append(
                {
                    "title": title,
                    "url": _site_url(self.base, title),
                    "lead": strip_markup(lead),
                    "sections": [
                        {"title": s["title"], "text": strip_markup(s["body"]), "level": s["level"]}
                        for s in sections
                    ],
                    "links": extract_links(content),
                    "revision_id": item.get("revid"),
                    "fetched_at": item.get("timestamp"),
                }
            )
        pages.sort(key=lambda p: p["title"])
        return pages

    # ----------------------------------------------------------- 5. 图片下载
    def fetch_images(self, roles: list[dict], workers: int = 6, delay: float = 0.1) -> int:
        """下载角色头像。

        图片走 CDN，和 api.php 不是一条链路，所以单独用一个轻量限速，
        不占用 API 的全局节流（否则 4 个线程会被同一把锁串行化，慢到离谱）。
        已存在的文件直接跳过，中断后重跑即续传。
        """
        if not self.download_images:
            return 0
        img_dir = os.path.join(self.out_dir, "images")
        os.makedirs(img_dir, exist_ok=True)
        targets = [(r["name"], r["image_file"], r["image"]) for r in roles if r.get("image")]
        if not targets:
            self.report["images_downloaded"] = 0
            return 0

        local = threading.local()

        def fetch(item: tuple[str, str, str]) -> bool:
            name, file_name, url = item
            ext = os.path.splitext(file_name or "")[1] or ".png"
            dest = os.path.join(img_dir, urllib.parse.quote(name, safe="") + ext)
            if os.path.exists(dest) and os.path.getsize(dest) > 0:
                return True
            try:
                time.sleep(delay)  # 每个线程各自睡，不互相等
                req = urllib.request.Request(
                    url, headers={"User-Agent": self.client.user_agent, "Accept": "image/*,*/*"}
                )
                with urllib.request.urlopen(req, timeout=45) as resp:
                    data = resp.read()
                tmp = f"{dest}.{os.getpid()}.{threading.get_ident()}.tmp"
                with open(tmp, "wb") as fh:
                    fh.write(data)
                os.replace(tmp, dest)
                return True
            except Exception:
                return False

        done = 0
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(fetch, t) for t in targets]
            for idx, fut in enumerate(futures, 1):
                done += int(fut.result())
                if self.verbose and idx % 40 == 0:
                    print(f"  [image] {idx}/{len(targets)}（成功 {done}）", flush=True)
        self.report["images_downloaded"] = done
        if self.verbose:
            print(f"  [image] 完成 {done}/{len(targets)} 张", flush=True)
        return done

    # --------------------------------------------------------------- 6. 落盘
    def write_outputs(self, roles: list[dict], pages: list[dict]) -> None:
        os.makedirs(self.out_dir, exist_ok=True)

        # 相克规则 / 夜晚顺序先解析，回填进角色后再写角色文件
        jinx: list[dict] = []
        if JINX_PAGE in self.raw_pages:
            jinx = parse_jinx(self.raw_pages[JINX_PAGE]["content"])
        self._write_json("jinx.json", jinx)

        night_order: list[dict] = []
        if NIGHT_ORDER_PAGE in self.raw_pages:
            night_order = parse_night_order(self.raw_pages[NIGHT_ORDER_PAGE]["content"])
        self._write_json("night_order.json", night_order)

        by_name = {r["name"]: r for r in roles}
        for rule in jinx:
            a, b = rule.get("role_a"), rule.get("role_b")
            if a and b:
                if a in by_name:
                    by_name[a].setdefault("jinx", []).append({"with": b, "text": rule["text"]})
                if b in by_name:
                    by_name[b].setdefault("jinx", []).append({"with": a, "text": rule["text"]})

        # 角色：JSONL（喂给模型/做索引最方便）+ 单文件（人看）
        jsonl_path = os.path.join(self.out_dir, "roles.jsonl")
        with open(jsonl_path, "w", encoding="utf-8") as fh:
            for role in roles:
                fh.write(json.dumps(role, ensure_ascii=False) + "\n")

        for role in roles:
            self._write_json(os.path.join("roles", f"{role['name']}.json"), role)

        if self.export_markdown:
            md_dir = os.path.join(self.out_dir, "markdown")
            os.makedirs(md_dir, exist_ok=True)
            for role in roles:
                with open(os.path.join(md_dir, f"{role['name']}.md"), "w", encoding="utf-8") as fh:
                    fh.write(self._role_markdown(role))

        # 知识页（规则、剧本介绍、术语……）
        with open(os.path.join(self.out_dir, "pages.jsonl"), "w", encoding="utf-8") as fh:
            for page in pages:
                fh.write(json.dumps(page, ensure_ascii=False) + "\n")

        # 总索引
        type_counts = Counter(r["role_type"] or "未知" for r in roles)
        index = {
            "site": self.base,
            "api": self.client.api,
            "crawled_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "stats": {
                "roles": len(roles),
                "knowledge_pages": len(pages),
                "jinx_rules": sum(1 for r in jinx if r.get("role_a")),
                "night_order_entries": len(night_order),
                "wiki_pages_total": self.report.get("pages_total"),
            },
            "role_types": dict(type_counts),
            "roles": [
                {
                    "name": r["name"],
                    "english_name": r["english_name"],
                    "role_type": r["role_type"],
                    "scripts": r["scripts"],
                    "ability": r["ability"],
                    "image": r["image"],
                    "url": r["url"],
                }
                for r in roles
            ],
        }
        self._write_json("index.json", index)

        # 抓取报告（图片下载完会再写一次，把下载数带上）
        self.write_report(roles, pages)

    def write_report(self, roles: list[dict], pages: list[dict]) -> None:
        type_counts = Counter(r["role_type"] or "未知" for r in roles)
        self.report.update(
            {
                "elapsed_sec": round(time.time() - self.started, 1),
                "http": self.client.stats,
                "roles": len(roles),
                "knowledge_pages": len(pages),
                "role_types": dict(type_counts),
                "missing_english_name": [r["name"] for r in roles if not r["english_name"]],
                "missing_ability": [r["name"] for r in roles if not r["ability"]],
                "missing_role_type": [r["name"] for r in roles if not r["role_type"]],
                # 传奇角色 / 奇遇角色本来就不属于任何剧本，不算缺失
                "missing_scripts": [
                    r["name"]
                    for r in roles
                    if not r["scripts"] and r["role_type"] not in ("传奇角色", "奇遇角色")
                ],
            }
        )
        self._write_json("crawl_report.json", self.report)

    # -------------------------------------------------------------- markdown
    @staticmethod
    def _role_markdown(role: dict) -> str:
        lines = [
            "---",
            f"name: {role['name']}",
            f"english_name: {role.get('english_name') or ''}",
            f"role_type: {role.get('role_type') or ''}",
            f"scripts: {', '.join(role.get('scripts') or [])}",
            f"ability_types: {', '.join(role.get('ability_types') or [])}",
            f"source: {role.get('url') or ''}",
            "---",
            "",
            f"# {role['name']}（{role.get('english_name') or '?'}）",
            "",
            f"**角色能力**：{role.get('ability') or ''}",
            "",
        ]
        for section in role["sections"]:
            if section["title"] in ("角色能力", "角色信息") or not section["text"]:
                continue
            lines += [f"## {section['title']}", "", section["text"], ""]
        if role.get("jinx"):
            lines += ["## 相克规则", ""]
            lines += [f"- **{j['with']}**：{j['text']}" for j in role["jinx"]]
            lines.append("")
        return "\n".join(lines)
