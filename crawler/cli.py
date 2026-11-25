"""命令行入口。"""

from __future__ import annotations

import argparse
import os
import sys

from .client import BROWSER_UA, DEFAULT_API, WikiClient, WikiError
from .pipeline import Crawler


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="botc-crawl",
        description="抓取《血染钟楼 / 染·钟楼谜团》官方中文百科（钟楼百科），输出结构化 JSON 数据集。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""示例:
  python -m crawler                      # 全量抓取到 ./data
  python -m crawler --out data --images  # 顺带下载角色头像
  python -m crawler --markdown           # 额外导出每角色一份 .md
  python -m crawler --only 小恶魔,占卜师  # 只抓指定角色（调试用）
  python -m crawler --refresh            # 忽略缓存，重新请求
""",
    )
    parser.add_argument("--api", default=DEFAULT_API, help="MediaWiki api.php 地址")
    parser.add_argument("--out", default="data", help="输出目录（默认 data）")
    parser.add_argument("--cache", default=".cache", help="HTTP 缓存目录（默认 .cache）")
    parser.add_argument("--delay", type=float, default=0.5, help="两次请求最小间隔秒数（默认 0.5）")
    parser.add_argument("--timeout", type=int, default=30, help="单次请求超时秒数")
    parser.add_argument("--retries", type=int, default=4, help="失败重试次数")
    parser.add_argument("--refresh", action="store_true", help="忽略本地缓存")
    parser.add_argument("--images", action="store_true", help="下载角色头像到 data/images/")
    parser.add_argument("--markdown", action="store_true", help="导出每角色一个 Markdown 文件（便于 RAG）")
    parser.add_argument("--only", default="", help="只抓这些角色，逗号分隔")
    parser.add_argument("--limit", type=int, default=0, help="最多抓多少个角色（0 = 全部）")
    parser.add_argument("--user-agent", default=BROWSER_UA, help="自定义 User-Agent（站点会拒绝爬虫 UA）")
    parser.add_argument("--quiet", action="store_true", help="少打印")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:  # Windows 控制台默认 GBK，中文标题会炸
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    only = {name.strip() for name in args.only.split(",") if name.strip()} or None
    client = WikiClient(
        api=args.api,
        delay=args.delay,
        timeout=args.timeout,
        retries=args.retries,
        cache_dir=args.cache,
        refresh=args.refresh,
        user_agent=args.user_agent,
        verbose=not args.quiet,
    )
    crawler = Crawler(
        client,
        out_dir=args.out,
        download_images=args.images,
        export_markdown=args.markdown,
        only=only,
        limit=args.limit or None,
        verbose=not args.quiet,
    )

    print(f"目标站点: {args.api}")
    print(f"输出目录: {os.path.abspath(args.out)}")

    try:
        discovered, index_groups = crawler.discover()
        roles = crawler.crawl_roles(discovered["names"], discovered["targets"])
        pages = crawler.crawl_knowledge_pages({r["name"] for r in roles})
        # 先落盘再下图片：图片最慢、最容易中断，别让它拖住数据
        crawler.write_outputs(roles, pages)
        crawler.fetch_images(roles)
        crawler.write_report(roles, pages)
    except WikiError as exc:
        print(f"\n[失败] {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\n[中断] 已抓到的内容在缓存里，重跑会续上。", file=sys.stderr)
        return 130

    report = crawler.report
    print("\n完成：")
    print(f"  角色 {len(roles)} 个：{report.get('role_types')}")
    print(f"  知识页（规则/剧本/术语等）{len(pages)} 篇")
    print(f"  相克规则 {sum(1 for r in _load(crawler, 'jinx.json') if r.get('role_a'))} 条")
    print(f"  请求 {client.stats['http']} 次（缓存命中 {client.stats['cache_hits']}），"
          f"耗时 {report.get('elapsed_sec')}s")
    for key in ("missing_english_name", "missing_ability", "missing_scripts"):
        missing = report.get(key) or []
        if missing:
            print(f"  ! {key}: {len(missing)} 个 -> {missing[:8]}{' ...' if len(missing) > 8 else ''}")
    print(f"\n产物: {os.path.abspath(args.out)}")
    print("  roles.jsonl / roles/*.json / pages.jsonl / jinx.json / night_order.json / index.json")
    return 0


def _load(crawler: Crawler, name: str) -> list:
    import json

    path = os.path.join(crawler.out_dir, name)
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
