"""抓取「钟楼剧本博物馆」的全部剧本社区专栏。

用法：
    python -m bili_museum list                 # 只列目录（约 60 次请求）
    python -m bili_museum fetch --limit 20     # 先小样本
    python -m bili_museum fetch                # 全量（约 1184 篇 × 1 请求）
    python -m bili_museum build                # 由 raw 生成 scripts.jsonl

产物：
    data/bili/articles.json        投稿目录（cv / 标题 / 期号 / 发布时间）
    data/bili/raw/<cv>.json        每篇专栏的原始返回
    data/bili/scripts.jsonl        解析后的剧本记录
    data/bili/manifest.json        统计与缺字段清单
"""

from __future__ import annotations

import json
import os
import time

from .api import BiliClient, BiliError
from .parse import parse_article

MUSEUM_MID = 44902471
OUT_DIR = "data/bili"


class MuseumCrawler:
    def __init__(self, client: BiliClient | None = None, mid: int = MUSEUM_MID, out_dir: str = OUT_DIR) -> None:
        self.client = client or BiliClient()
        self.mid = mid
        self.out_dir = out_dir
        self.raw_dir = os.path.join(out_dir, "raw")
        os.makedirs(self.raw_dir, exist_ok=True)

    # ---------------------------------------------------------------- 目录
    def list_articles(self, refresh: bool = False) -> list[dict]:
        """翻完空间专栏列表，返回 ``[{cv, title, publish_time}]``。"""
        path = os.path.join(self.out_dir, "articles.json")
        if os.path.exists(path) and not refresh:
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)

        items: list[dict] = []
        seen: set[int] = set()
        page = 1
        total = None
        while True:
            data = self.client.space_articles(self.mid, pn=page, ps=20)
            arts = data.get("articles") or []
            total = data.get("count") or total
            if not arts:
                break
            for art in arts:
                cv = art.get("id")
                if not cv or cv in seen:
                    continue
                seen.add(cv)
                title = art.get("title")
                if isinstance(title, dict):
                    title = title.get("text") or ""
                items.append(
                    {
                        "cv": cv,
                        "title": (title or "").strip(),
                        "publish_time": art.get("publish_time") or art.get("publish_time_text"),
                    }
                )
            print(f"[list] 第 {page} 页，累计 {len(items)} / {total}", flush=True)
            if total and len(items) >= total:
                break
            page += 1
            if page > 200:
                break

        with open(path, "w", encoding="utf-8") as fh:
            json.dump(items, fh, ensure_ascii=False, indent=1)
        return items

    # ---------------------------------------------------------------- 正文
    def fetch_article(self, cv: int) -> dict | None:
        raw_path = os.path.join(self.raw_dir, f"{cv}.json")
        if os.path.exists(raw_path) and os.path.getsize(raw_path) > 10:
            with open(raw_path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        data = None
        try:
            data = self.client.article_view(cv)
        except BiliError:
            data = None
        if not data or not (data.get("content") or "").strip():
            # API 被风控时换网页兜底（另一个限流桶）
            data = self.client.article_page(cv)
        if not data:
            print(f"[warn] cv{cv} 抓取失败（API + 页面都不通）", flush=True)
            return None
        with open(raw_path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        return data

    # ---------------------------------------------------------------- 全量
    def run(self, limit: int | None = None, refresh_list: bool = False) -> list[dict]:
        articles = self.list_articles(refresh=refresh_list)
        if limit:
            articles = articles[:limit]

        records: list[dict] = []
        started = time.time()
        for idx, art in enumerate(articles, 1):
            cv = art["cv"]
            data = self.fetch_article(cv)
            if not data:
                continue
            record = parse_article(cv, data)
            # 目录里的标题更完整（正文标题可能被截断）
            if art.get("title") and len(art["title"]) >= len(record["title"]):
                record["title"] = art["title"]
            records.append(record)
            if idx % 20 == 0 or idx == len(articles):
                rate = idx / max(time.time() - started, 1e-6)
                print(f"[fetch] {idx}/{len(articles)} 篇（{rate:.2f} 篇/秒）", flush=True)
        self.write(records)
        return records

    # ---------------------------------------------------------------- 目录行
    def write_catalog(self) -> list[dict]:
        """只靠目录（标题 + 时间）就能产出的清单，不依赖正文。

        正文被抓爆时，至少先把「有多少板子、叫什么、第几期、什么时候发的」交付掉。
        """
        from .parse import BOOK_RE, ISSUE_RE

        articles = self.list_articles()
        rows = []
        for art in articles:
            title = art.get("title") or ""
            issue = ISSUE_RE.search(title)
            book = BOOK_RE.search(title)
            rows.append(
                {
                    "cv": art["cv"],
                    "issue": int(issue.group(1)) if issue else None,
                    "script_name": book.group(1).strip() if book else "",
                    "title": title,
                    "publish_time": art.get("publish_time"),
                    "url": f"https://www.bilibili.com/read/cv{art['cv']}/",
                }
            )
        rows.sort(key=lambda r: (r["issue"] or 0))
        path = os.path.join(self.out_dir, "catalog.jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        issues = [r["issue"] for r in rows if r["issue"]]
        print(
            json.dumps(
                {
                    "rows": len(rows),
                    "with_issue": len(issues),
                    "issue_range": [min(issues), max(issues)] if issues else [],
                    "unique_names": len({r["script_name"] for r in rows if r["script_name"]}),
                },
                ensure_ascii=False,
            )
        )
        return rows

    # ---------------------------------------------------------------- 落盘
    def write(self, records: list[dict]) -> None:
        os.makedirs(self.out_dir, exist_ok=True)
        jsonl = os.path.join(self.out_dir, "scripts.jsonl")
        with open(jsonl, "w", encoding="utf-8") as fh:
            for record in records:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")

        with_issue = [r for r in records if r["issue"]]
        with_roles = [r for r in records if r["has_role_text"]]
        issues = sorted(r["issue"] for r in with_issue)
        manifest = {
            "source": "bilibili 钟楼剧本博物馆（剧本社区专栏）",
            "mid": self.mid,
            "crawled_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "articles": len(records),
            "with_issue": len(with_issue),
            "issue_range": [issues[0], issues[-1]] if issues else [],
            "with_custom_roles": len(with_roles),
            "custom_roles": sorted({role["name"] for r in with_roles for role in r["roles"]}),
            "missing_issue": [r["cv"] for r in records if not r["issue"]],
            "missing_name": [r["cv"] for r in records if not r["script_name"]],
            "image_only": [r["cv"] for r in records if not r["has_role_text"]],
            "http": self.client.stats,
        }
        with open(os.path.join(self.out_dir, "manifest.json"), "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, ensure_ascii=False, indent=2)
        print(json.dumps({k: manifest[k] for k in ("articles", "with_issue", "with_custom_roles", "issue_range")}, ensure_ascii=False))
