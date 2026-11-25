"""命令行：python -m scriptjson import --dir "<剧本JSON目录>"。"""

from __future__ import annotations

import argparse
import json
import sys

from .importer import import_dir, write_outputs


def cmd_import(args) -> int:
    result = import_dir(args.dir, roles_path=args.roles)
    stats = write_outputs(result, out_dir=args.out)
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    print(f"\n产物：{args.out}/scripts.jsonl、extra_roles.jsonl、index.json")
    return 0


def cmd_links(args) -> int:
    from .bili_links import write_links

    links = write_links(args.out_links, args.catalog)
    print(f"B 站索引 {len(links)} 条 -> {args.out_links}")
    return 0


def cmd_stats(args) -> int:
    import os

    path = os.path.join(args.out, "index.json")
    if not os.path.exists(path):
        print("还没导入过，先跑 python -m scriptjson import --dir <目录>")
        return 1
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    print(json.dumps({k: v for k, v in data.items() if k != "names"}, ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser(prog="scriptjson", description="导入剧本 JSON 文件夹")
    parser.add_argument("--out", default="data/scripts")
    parser.add_argument("--roles", default="data/roles.jsonl", help="百科角色表，用来算覆盖率和找自制角色")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("import", help="递归导入目录")
    p.add_argument("--dir", required=True)
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("links", help="按剧名把剧本对上 B 站期号")
    p.add_argument("--catalog", default="data/bili/catalog.jsonl")
    p.add_argument("--out-links", default="data/scripts/bili_links.json")
    p.set_defaults(func=cmd_links)

    p = sub.add_parser("stats", help="看上次导入的统计")
    p.set_defaults(func=cmd_stats)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
