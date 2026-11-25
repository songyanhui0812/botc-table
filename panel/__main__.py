"""命令行：python -m panel build。"""

from __future__ import annotations

import argparse
import os
import sys

from .build import build, player_names_from


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser(prog="panel", description="生成夜晚流程面板（单文件 HTML）")
    parser.add_argument("cmd", nargs="?", default="build", choices=["build"], help="默认 build")
    parser.add_argument("--script", default="暗流涌动", help="剧本名")
    parser.add_argument("--players", type=int, default=8)
    parser.add_argument("--seed", type=int, default=1, help="同一个 seed 生成同一套角色")
    parser.add_argument("--names", default="", help="可选：用名字代替座位号，逗号分隔")
    parser.add_argument("--out", default="night_panel.html")
    parser.add_argument("--roles", default="data/roles.jsonl")
    parser.add_argument("--icons-dir", default="data/images", help="角色图标目录")
    parser.add_argument("--icon-size", type=int, default=64, help="图标缩放边长（像素）")
    parser.add_argument("--no-icons", action="store_true", help="不内嵌角色图标")
    parser.add_argument("--open", action="store_true", help="生成后用默认浏览器打开")
    args = parser.parse_args(argv)

    path = build(
        out=args.out,
        script=args.script,
        players=args.players,
        seed=args.seed,
        names=player_names_from(args.names),
        roles_path=args.roles,
        icons_dir=args.icons_dir,
        icon_size=args.icon_size,
        with_icons=not args.no_icons,
    )
    size = os.path.getsize(path) / 1024
    print(f"面板已生成：{path}（{size:.0f} KB，数据已内嵌，可直接双击打开）")
    if args.open:
        try:
            os.startfile(path)  # type: ignore[attr-defined]  # Windows
        except Exception:
            import webbrowser

            webbrowser.open("file://" + path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
