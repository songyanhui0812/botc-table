"""检索效果评估：recall@k / hit@1 / MRR，逐模式对比。

查询集在 ``rag/eval_queries.json``：每条是「玩家可能会怎么问」+ 期望命中的角色。
期望只写我有把握的角色（一到两个），宁可漏掉同义角色，也不把评估集写成
「怎么答都对」的样子。
"""

from __future__ import annotations

import json
import os

DEFAULT_QUERIES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "eval_queries.json")


def load_queries(path: str = DEFAULT_QUERIES) -> list[dict]:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _names(hits: list[dict]) -> list[str]:
    return [hit["meta"].get("name") or hit["meta"].get("title") for hit in hits]


def evaluate(store, queries: list[dict], k: int = 3, modes=("bm25", "vector", "hybrid")) -> dict:
    report: dict = {}
    for mode in modes:
        if mode == "vector" and not store.vectors:
            continue
        if mode == "hybrid" and not store.vectors:
            continue
        recalls, hit1, rr, misses = [], 0, [], []
        for item in queries:
            expect = set(item["expect"])
            names = _names(store.search(item["q"], top_k=k, mode=mode))
            found = expect & set(names)
            recalls.append(len(found) / len(expect))
            if names and names[0] in expect:
                hit1 += 1
            rank = next((i + 1 for i, name in enumerate(names) if name in expect), None)
            rr.append(1.0 / rank if rank else 0.0)
            if not found:
                misses.append({"q": item["q"], "expect": sorted(expect), "got": names})
        total = len(queries)
        report[mode] = {
            "queries": total,
            "recall_at_k": round(sum(recalls) / total, 3),
            "hit_at_1": round(hit1 / total, 3),
            "mrr": round(sum(rr) / total, 3),
            "misses": misses,
        }
    return report


def main(argv: list[str] | None = None) -> int:
    import argparse

    from .store import DEFAULT_DIR, RagStore

    parser = argparse.ArgumentParser(prog="rag eval", description="对比 BM25 / 向量 / 混合检索")
    parser.add_argument("--dir", default=DEFAULT_DIR)
    parser.add_argument("--queries", default=DEFAULT_QUERIES)
    parser.add_argument("--k", type=int, default=3)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    store = RagStore.load(args.dir)
    report = evaluate(store, load_queries(args.queries), k=args.k)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print(f"查询 {len(load_queries(args.queries))} 条，k={args.k}，索引 {store.stats()['chunks']} 块\n")
    print(f"{'模式':<8}{'recall@k':>10}{'hit@1':>9}{'MRR':>8}")
    for mode, row in report.items():
        print(f"{mode:<8}{row['recall_at_k']:>10.3f}{row['hit_at_1']:>9.3f}{row['mrr']:>8.3f}")
    for mode, row in report.items():
        if row["misses"]:
            print(f"\n[{mode}] 未命中 {len(row['misses'])} 条：")
            for miss in row["misses"]:
                print(f"  - {miss['q']}  期望 {miss['expect']}  实得 {miss['got']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
