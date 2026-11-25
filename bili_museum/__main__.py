"""命令行：python -m bili_museum list|fetch|build。"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys

from .api import BiliClient
from .crawl import OUT_DIR, MuseumCrawler
from .parse import parse_article


def cmd_list(args) -> int:
    crawler = MuseumCrawler(BiliClient(delay=args.delay), out_dir=args.out)
    items = crawler.list_articles(refresh=args.refresh)
    print(f"共 {len(items)} 篇专栏，目录已写入 {os.path.join(args.out, 'articles.json')}")
    return 0


def cmd_fetch(args) -> int:
    crawler = MuseumCrawler(BiliClient(delay=args.delay, refresh=args.refresh), out_dir=args.out)
    crawler.run(limit=args.limit, refresh_list=args.refresh)
    return 0


def cmd_catalog(args) -> int:
    crawler = MuseumCrawler(BiliClient(delay=args.delay), out_dir=args.out)
    crawler.write_catalog()
    return 0


def cmd_build(args) -> int:
    """不联网，从 data/bili/raw 重新解析（改了 parse.py 之后用）。"""
    records = []
    for path in sorted(glob.glob(os.path.join(args.out, "raw", "*.json"))):
        cv = int(os.path.basename(path)[:-5])
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        records.append(parse_article(cv, data))
    crawler = MuseumCrawler(BiliClient(delay=0), out_dir=args.out)
    crawler.write(records)
    print(f"从 {len(records)} 份 raw 重建完成")
    return 0


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser(prog="bili_museum", description="B 站剧本社区爬虫")
    parser.add_argument("--out", default=OUT_DIR)
    parser.add_argument("--delay", type=float, default=1.6, help="请求间隔秒数（低于 1.2 容易被 -509）")
    parser.add_argument("--refresh", action="store_true", help="忽略缓存")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("list", help="拉投稿目录")
    p.set_defaults(func=cmd_list)
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("fetch", help="抓正文并解析")
    p.add_argument("--limit", type=int, default=None)
    p.set_defaults(func=cmd_fetch)

    p = sub.add_parser("catalog", help="只按目录产清单（不抓正文）")
    p.set_defaults(func=cmd_catalog)

    p = sub.add_parser("build", help="由 raw 重新解析")
    p.set_defaults(func=cmd_build)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
