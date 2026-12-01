"""命令行：python -m panel build（发布单文件）/ build-server（服务器版）。"""

from __future__ import annotations

import argparse
import os
import sys

from .build import (
    WEB_ICONS_DIR,
    build,
    build_server_html,
    build_thumbnails,
    player_names_from,
)
from engine.setup import ScriptIndex


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser(prog="panel", description="生成夜晚流程面板")
    parser.add_argument("cmd", nargs="?", default="build", choices=["build", "build-server"])
    parser.add_argument("--script", default="暗流涌动", help="剧本名")
    parser.add_argument("--players", type=int, default=8)
    parser.add_argument("--seed", type=int, default=1, help="同一个 seed 生成同一套角色")
    parser.add_argument("--names", default="", help="可选：用名字代替座位号，逗号分隔")
    parser.add_argument("--out", default="night_panel.html", help="输出文件（build-server 时为本地预览用的薄壳 HTML）")
    parser.add_argument("--roles", default="data/roles.jsonl")
    parser.add_argument("--icons-dir", default="data/images", help="角色图标目录")
    parser.add_argument("--icons-out", default=WEB_ICONS_DIR, help="缩略图输出目录（build-server）")
    parser.add_argument("--icon-size", type=int, default=64, help="图标缩放边长（像素）")
    parser.add_argument("--no-icons", action="store_true", help="不内嵌角色图标")
    parser.add_argument("--open", action="store_true", help="生成后用默认浏览器打开")
    args = parser.parse_args(argv)

    if args.cmd == "build-server":
        return _build_server(args)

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


def _build_server(args: argparse.Namespace) -> int:
    """生成服务器版：缩略图写进 data/web-icons/（提交），薄壳 HTML 供本地预览（不提交）。"""
    index = ScriptIndex.load(args.roles)
    data_dir = os.path.dirname(args.roles) or "."
    from .build import load_extras

    extras = load_extras(os.path.join(data_dir, "scripts", "extra_roles.jsonl"))
    made = build_thumbnails(index, extras, args.icons_dir, args.icons_out, size=args.icon_size)
    html = build_server_html(
        script=args.script,
        players=args.players,
        seed=args.seed,
        roles_path=args.roles,
        icons_dir=args.icons_dir,
        icons_out=args.icons_out,
    )
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(html)
    print(f"缩略图已生成：{args.icons_out}（{made} 张，需提交到 git）")
    print(f"服务器版预览：{os.path.abspath(args.out)}（{os.path.getsize(args.out) / 1024:.0f} KB，不提交，服务器运行时自己构建）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
