"""命令行：python -m rag build / search / stats。"""

from __future__ import annotations

import argparse
import json
import sys

from .store import DEFAULT_DIR, RagStore


def cmd_build(args) -> int:
    store = RagStore.build(
        out_dir=args.dir,
        roles_path=args.roles,
        pages_path=args.pages,
        max_chars=args.max_chars,
        overlap=args.overlap,
        include_pages=not args.roles_only,
        embedder=args.embedder,
        dim=args.dim,
    )
    stats = store.stats()
    print(f"索引已写入 {args.dir}")
    print(f"  块 {stats['chunks']} 个，词表 {stats['tokens']} 条，平均长度 {stats['avg_dl']} 字")
    print(f"  块类型：{stats['kinds']}")
    return 0


def cmd_search(args) -> int:
    store = RagStore.load(args.dir)
    hits = store.search(
        args.query,
        top_k=args.top_k,
        mode=args.mode,
        role_type=args.role_type,
        ability_type=args.ability_type,
        script=args.script,
        kind=args.kind,
        name=args.name,
        roles_only=args.roles_only,
    )
    if args.json:
        print(json.dumps(hits, ensure_ascii=False, indent=2))
        return 0
    if not hits:
        print("没检索到内容，试试去掉过滤条件或换个说法")
        return 0
    for rank, hit in enumerate(hits, 1):
        meta = hit["meta"]
        label = meta.get("name") or meta.get("title")
        print(f"\n[{rank}] {label}  ({meta.get('kind')}, score={hit['score']})")
        print(f"    {hit['text'][: int(args.preview)]}")
        if meta.get("url"):
            print(f"    {meta['url']}")
    return 0


def cmd_stats(args) -> int:
    store = RagStore.load(args.dir)
    print(json.dumps(store.stats(), ensure_ascii=False, indent=2))
    return 0


def cmd_eval(args) -> int:
    from .eval import DEFAULT_QUERIES, evaluate, load_queries

    store = RagStore.load(args.dir)
    queries = load_queries(args.queries or DEFAULT_QUERIES)
    report = evaluate(store, queries, k=args.k)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print(f"查询 {len(queries)} 条，k={args.k}，索引 {store.stats()['chunks']} 块\n")
    print(f"{'模式':<8}{'recall@k':>10}{'hit@1':>9}{'MRR':>8}")
    for mode, row in report.items():
        print(f"{mode:<8}{row['recall_at_k']:>10.3f}{row['hit_at_1']:>9.3f}{row['mrr']:>8.3f}")
    for mode, row in report.items():
        if row["misses"]:
            print(f"\n[{mode}] 未命中 {len(row['misses'])} 条：")
            for miss in row["misses"]:
                print(f"  - {miss['q']}  期望 {miss['expect']}  实得 {miss['got']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser(prog="rag", description="血染钟楼百科 RAG 索引")
    parser.add_argument("--dir", default=DEFAULT_DIR, help="索引目录")
    parser.add_argument("--roles", default="data/roles.jsonl")
    parser.add_argument("--pages", default="data/pages.jsonl")
    sub = parser.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="从 roles.jsonl 切块并建索引")
    b.add_argument("--max-chars", type=int, default=700)
    b.add_argument("--overlap", type=int, default=80)
    b.add_argument("--roles-only", action="store_true", help="不收录规则页，只索引角色")
    b.add_argument("--embedder", default="hash", choices=["hash", "api", "st", "none"], help="向量后端")
    b.add_argument("--dim", type=int, default=512, help="哈希向量维度")
    b.set_defaults(func=cmd_build)

    s = sub.add_parser("search", help="检索")
    s.add_argument("query")
    s.add_argument("--top-k", type=int, default=5)
    s.add_argument("--role-type", default=None, help="镇民/外来者/爪牙/恶魔/旅行者/传奇角色/奇遇角色")
    s.add_argument("--ability-type", default=None, help="能力类型，如 获取信息 / 死亡触发能力")
    s.add_argument("--script", default=None, help="剧本，如 暗流涌动")
    s.add_argument("--kind", default=None, help="块类型，如 tips_evil / overview / rule")
    s.add_argument("--name", default=None, help="只查某个角色")
    s.add_argument("--roles-only", action="store_true", help="只在角色块里搜")
    s.add_argument("--preview", type=int, default=160, help="每块预览字数")
    s.add_argument("--mode", default=None, choices=["bm25", "vector", "hybrid"], help="检索模式")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_search)

    e = sub.add_parser("eval", help="对比 BM25 / 向量 / 混合检索效果")
    e.add_argument("--queries", default=None)
    e.add_argument("--k", type=int, default=3)
    e.add_argument("--json", action="store_true")
    e.set_defaults(func=cmd_eval)

    t = sub.add_parser("stats", help="看索引统计")
    t.set_defaults(func=cmd_stats)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
