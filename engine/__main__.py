"""命令行：python -m engine ..."""

from __future__ import annotations

import argparse
import json
import sys

from .game import Game
from .jinx import find_jinx
from .night import PHASES, sequence
from .setup import ScriptIndex, build_setup


def _p(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def cmd_setup(args) -> int:
    index = ScriptIndex.load(args.roles)
    setup = build_setup(
        tuple(args.script),
        args.players,
        index=index,
        include=tuple(args.include),
        exclude=tuple(args.exclude),
        seed=args.seed,
    )
    flat = [r for roles in setup["roles"].values() for r in roles]
    setup["jinx"] = find_jinx(flat)
    if args.assign:
        game = Game.deal(setup, index)
        setup["deal"] = [{"player": p.name, "role": p.role} for p in game.players]
    _p(setup)
    return 0


def cmd_night(args) -> int:
    index = ScriptIndex.load(args.roles)
    names = list(args.role) if args.role else []
    if not names:
        setup = build_setup(tuple(args.script), args.players, index=index, seed=args.seed)
        names = [r for roles in setup["roles"].values() for r in roles]
    steps = sequence(names, args.phase, include_all=args.all)
    _p({"phase": args.phase, "roles": names, "steps": steps})
    return 0


def cmd_jinx(args) -> int:
    _p({"roles": args.role, "jinx": find_jinx(args.role)})
    return 0


def cmd_demo(args) -> int:
    index = ScriptIndex.load(args.roles)
    setup = build_setup(("暗流涌动",), 8, index=index, seed=args.seed, include=("男爵",))
    game = Game.deal(setup, index)
    print("配置:", setup["distribution"])
    print("角色:", [f"{p.name}={p.role}" for p in game.players])
    print("相克:", [f"{j['role_a']}+{j['role_b']}" for j in game.jinxes()] or "无")
    for step in game.begin_night():
        print(f"  首夜 {step['index']}. {step['name']}：{step['action'][:60]}……")
    # 一个最小的“恶魔被杀、善良获胜”剧本
    demon = game.demons()[0]
    game.execute(demon.name, votes=game.required_votes())
    print("结局:", game.ending())
    return 0


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser(prog="engine", description="血染钟楼规则引擎")
    parser.add_argument("--roles", default="data/roles.jsonl", help="角色数据路径")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("setup", help="生成合法角色配置")
    p.add_argument("--script", action="append", required=True, help="剧本名，可重复")
    p.add_argument("--players", type=int, required=True)
    p.add_argument("--include", action="append", default=[], help="必须出场（触发设置调整）")
    p.add_argument("--exclude", action="append", default=[])
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--assign", action="store_true", help="顺便发给占位玩家")
    p.set_defaults(func=cmd_setup)

    n = sub.add_parser("night", help="按在场角色过滤夜晚顺序")
    n.add_argument("--script", action="append", default=[])
    n.add_argument("--players", type=int, default=8)
    n.add_argument("--role", action="append", default=[], help="直接给角色，可重复")
    n.add_argument("--phase", choices=PHASES, default="首个夜晚")
    n.add_argument("--all", action="store_true", help="不过滤，返回整张表")
    n.add_argument("--seed", type=int, default=None)
    n.set_defaults(func=cmd_night)

    j = sub.add_parser("jinx", help="检测一组角色的相克规则")
    j.add_argument("role", nargs="+")
    j.set_defaults(func=cmd_jinx)

    d = sub.add_parser("demo", help="跑一遍最小对局")
    d.add_argument("--seed", type=int, default=7)
    d.set_defaults(func=cmd_demo)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
