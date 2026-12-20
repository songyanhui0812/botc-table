"""玩家端大厅：一个只用标准库的小服务器。

* ``/``      玩家页面（选座位坐下、等待开始、开始后翻看自己的身份）
* ``/host``  说书人面板（默认由服务器从 data/ 构建的轻量面板；也可用 ``--panel`` 指定单文件面板）
* ``/icons/*`` 角色缩略图（服务器版面板按需加载）
* ``/api/*`` JSON 接口

一次只维护一局（说书人重新「创建大厅」就覆盖），够用且省事。
"""

from __future__ import annotations

import argparse
import gzip
import io
import json
import os
import re
import secrets
import socket
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from engine.setup import BASE_DISTRIBUTION

MAX_BODY = 4 * 1024 * 1024  # 建大厅会带角色图标（data URI），放宽一点

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: 当前这一局的大厅数据（进程内，重启即清空）
_LOCK = threading.Lock()
_UPLOAD_LOCK = threading.Lock()
_DEPLOY_LOCK = threading.RLock()  # _deploy_log 会在持锁时再次进入，必须可重入
STATE: dict[str, Any] = {"session": None}
DEPLOY_STATE: dict[str, Any] = {"running": False, "ok": None, "version": "", "error": "", "log": []}


def _deploy_log(message: str) -> None:
    with _DEPLOY_LOCK:
        log = DEPLOY_STATE.setdefault("log", [])
        log.append(str(message))
        if len(log) > 500:
            del log[: len(log) - 500]


def _run_deploy() -> None:
    try:
        from deploy.update import server_update

        result = server_update(log=_deploy_log)
        with _DEPLOY_LOCK:
            DEPLOY_STATE["ok"] = True
            DEPLOY_STATE["version"] = result.get("version", "")
            DEPLOY_STATE["error"] = ""
    except Exception as exc:  # noqa: BLE001 - 把失败原因原样给面板
        _deploy_log(f"更新失败：{exc}")
        with _DEPLOY_LOCK:
            DEPLOY_STATE["ok"] = False
            DEPLOY_STATE["error"] = str(exc)
    finally:
        with _DEPLOY_LOCK:
            DEPLOY_STATE["running"] = False


def _new_session(script: str, seats: list[dict], role_info: dict, host_name: str, board: dict | None = None) -> dict:
    return {
        "script": script,
        "host_name": host_name,
        "host_token": secrets.token_urlsafe(16),
        "started": False,
        "seats": {
            int(item["seat"]): {
                "role": item["role"],
                "cover": (item.get("cover") or None),
                "dead_vote": False,
                "locked": bool(item.get("locked")),
                "player": None,
                "token": None,
            }
            for item in seats
        },
        "role_info": role_info,
        "board": board if isinstance(board, dict) else {},
        "taken_cards": {},
    }


def _apply_game_setup(session: dict, body: dict, *, require_all_seats: bool = False) -> str | None:
    """按座位号更新配置，保留玩家和凭证。开局前先校验整桌，避免混用新旧身份。"""
    seats = body.get("seats", [])
    if not isinstance(seats, list):
        return "座位配置不正确"
    updates = {}
    for item in seats:
        if not isinstance(item, dict):
            return "座位配置不正确"
        try:
            seat = int(item.get("seat"))
        except (TypeError, ValueError):
            return "座位号不对"
        role = item.get("role")
        if not isinstance(role, str) or not role.strip():
            if require_all_seats:
                return f"请先给 {seat} 号位分配角色"
            continue
        updates[seat] = item
    if require_all_seats and (len(updates) != len(seats) or updates.keys() != session["seats"].keys()):
        return "座位与大厅不一致，请核对人数或重新创建大厅"

    for seat, item in updates.items():
        info = session["seats"].get(seat)
        if info is not None:
            info["role"] = item["role"]
            info["cover"] = item.get("cover") or None
            info["locked"] = bool(item.get("locked"))
    if isinstance(body.get("roleInfo"), dict):
        session["role_info"] = body["roleInfo"]
    if isinstance(body.get("board"), dict):
        session["board"] = body["board"]
    if body.get("script"):
        session["script"] = str(body["script"])
    return None


def _qr_svg(text: str) -> str | None:
    """生成二维码 SVG（优先用随项目 vendor 的 segno，纯 Python）。"""
    try:
        import segno  # type: ignore
    except ImportError:
        import sys

        vendor = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vendor")
        if vendor not in sys.path:
            sys.path.insert(0, vendor)
        try:
            import segno  # type: ignore
        except ImportError:
            return None
    buf = io.BytesIO()
    segno.make(text, error="m").save(buf, kind="svg", scale=6, border=2)
    return buf.getvalue().decode("utf-8")


def _player_board(board: dict | None, fallback_players: int | None = None) -> dict:
    """玩家端看到的板子：不提示哨兵，配板只按人数取基础配比。

    这里再做一次兜底：即使服务器里还存着旧面板发来的 board（旧的 session、
    刚强刷前的页面），玩家端也不会看到哨兵或哨兵调整后的配板。
    """
    if not isinstance(board, dict):
        return {}
    out = dict(board)

    def without_sentinel(rows):
        if not isinstance(rows, list):
            return rows
        cleaned = []
        for row in rows:
            name = row.get("name") if isinstance(row, dict) else row
            if name == "哨兵":
                continue
            cleaned.append(row)
        return cleaned

    if "legendary" in out:
        out["legendary"] = without_sentinel(out.get("legendary"))
    teams = out.get("teams")
    if isinstance(teams, dict):
        out["teams"] = {team: without_sentinel(rows) for team, rows in teams.items()}

    players = out.get("players") or fallback_players
    try:
        players = int(players)
    except (TypeError, ValueError):
        players = None
    if players in BASE_DISTRIBUTION:
        out["dist"] = list(BASE_DISTRIBUTION[players])
    return out


def _upload_dir(server) -> str:
    return getattr(server, "upload_dir", os.path.join(APP_ROOT, "data", "scripts", "uploads"))


def _upload_index(server) -> str:
    return os.path.join(_upload_dir(server), "index.json")


def _safe_upload_name(filename: str) -> str:
    name = os.path.basename(filename or "script.json").strip() or "script.json"
    name = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", name)
    if not name.lower().endswith(".json"):
        name += ".json"
    if name.lower() in {"index.json"}:
        name = "uploaded_" + name
    return name


def _read_upload_index(server) -> list[dict]:
    try:
        with open(_upload_index(server), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _build_uploaded_script(server, filename: str, data: list) -> dict:
    """校验上传的剧本 JSON，并生成面板可直接用的 library 项。"""
    from engine.night import load_book
    from panel.build import build_library
    from scriptjson.importer import collect_defs, parse_script

    upload_dir = _upload_dir(server)
    os.makedirs(upload_dir, exist_ok=True)
    safe_name = _safe_upload_name(filename)
    os.makedirs(upload_dir, exist_ok=True)

    defs = collect_defs([(safe_name, data)])
    parsed = parse_script(safe_name, data, defs)
    if not parsed or parsed.get("kind") != "script":
        raise ValueError("不是可开局的剧本 JSON（需要 5~32 个角色、至少 1 个恶魔）")

    record = {
        "kind": "script",
        "name": parsed["name"],
        "author": parsed.get("author", ""),
        "roles": parsed["roles"],
        "jinxes": parsed.get("jinxes", []),
    }
    fd, temp_path = tempfile.mkstemp(prefix="uploaded_", suffix=".jsonl", dir=upload_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        night_book = load_book(getattr(server, "night_book_path", os.path.join(APP_ROOT, "data", "night_order.json")))
        library = build_library(temp_path, catalog=None, extras={}, links={}, night_book=night_book)
    finally:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
    if not library:
        raise ValueError("这个剧本凑不齐可用的角色配比")
    entry = library[0]

    with open(os.path.join(upload_dir, safe_name), "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    item = {
        "file": safe_name,
        "name": parsed["name"],
        "author": parsed.get("author", ""),
        "roles": parsed["roles"],
        "entry": entry,
    }
    index = [old for old in _read_upload_index(server) if old.get("file") != safe_name]
    index.append(item)
    with open(_upload_index(server), "w", encoding="utf-8") as fh:
        json.dump(index, fh, ensure_ascii=False, indent=2)

    # 同时追加到构建用的 scripts.jsonl，之后重建面板也能带上它
    scripts_path = getattr(server, "scripts_path", os.path.join(APP_ROOT, "data", "scripts", "scripts.jsonl"))
    try:
        os.makedirs(os.path.dirname(scripts_path), exist_ok=True)
        with open(scripts_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return item


def _lobby_view(session: dict | None) -> dict:
    if not session:
        return {"active": False, "seats": [], "started": False, "script": None}
    seats = [
        {"seat": seat, "taken": bool(info["player"]), "player": info["player"]}
        for seat, info in sorted(session["seats"].items())
    ]
    return {
        "active": True,
        "script": session["script"],
        "host": session["host_name"],
        "started": session["started"],
        "seats": seats,
    }


DECOY_PAGE = """<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>404</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#f6f0e4;color:#837767;
font-family:-apple-system,"Microsoft YaHei",sans-serif;font-size:14px}</style></head>
<body><p>页面不存在。</p></body></html>
"""


LOGIN_PAGE = """<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>需要口令</title>
<style>
  body{margin:0;min-height:100vh;display:grid;place-items:center;background:#f6f0e4;color:#2a241d;
  font-family:-apple-system,"Microsoft YaHei",sans-serif}
  .box{background:#fffdf7;border:1px solid #e3d8c3;border-radius:16px;padding:26px 24px;width:min(320px,86vw)}
  h1{font-size:16px;font-weight:600;margin:0 0 6px}
  p{color:#837767;font-size:12px;margin:0 0 14px;line-height:1.6}
  input{width:100%;box-sizing:border-box;font:inherit;padding:10px 12px;border:1px solid #e3d8c3;border-radius:10px;background:#fff}
  button{width:100%;margin-top:12px;font:inherit;padding:10px 12px;border-radius:10px;border:0;background:#2a241d;color:#fff8ea;cursor:pointer}
  .err{color:#9b2c2c;font-size:12px;margin-top:10px;min-height:16px}
</style></head>
<body>
  <div class="box">
    <h1>需要口令</h1>
    <p>这是说书人入口，输入口令后继续。</p>
    <input id="key" type="password" placeholder="说书人口令" autofocus autocomplete="current-password">
    <button id="go">进入</button>
    <div class="err" id="err"></div>
  </div>
<script>
  const input = document.getElementById('key');
  const err = document.getElementById('err');
  async function login() {
    err.textContent = '';
    const key = input.value.trim();
    if (!key) return;
    const res = await fetch('/api/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ key }),
    });
    let data = {};
    try { data = await res.json(); } catch (e) {}
    if (res.ok) { location.href = '/host'; return; }
    err.textContent = data.error || '口令不对';
    input.select();
  }
  document.getElementById('go').onclick = login;
  input.addEventListener('keydown', e => { if (e.key === 'Enter') login(); });
</script>
</body></html>
"""


PLAYER_PAGE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>落座 · 血染钟楼</title>
<style>
  :root { --bg:#f6f0e4; --panel:#fffdf7; --line:#e3d8c3; --ink:#2a241d; --muted:#837767; --blood:#9b2c2c; --gold:#b0842f; }
  * { box-sizing: border-box; }
  body { margin:0; background:var(--bg); color:var(--ink); font-family:"Noto Serif SC","Songti SC","Microsoft YaHei",sans-serif; }
  .wrap { max-width: 860px; margin: 0 auto; padding: 28px 18px 60px; }
  body.is-dead .card { filter: grayscale(.8); opacity: .88; }
  body.is-dead .dead-banner { filter: none; opacity: 1; }
  .dead-banner {
    margin-bottom: 16px; padding: 12px 16px; border-radius: 12px; text-align: center;
    font-size: 14px; letter-spacing: .04em; color: #8a3b3b;
    background: #f7ecec; border: 1px solid #dcc3c3;
  }
  h1 { font-size: 26px; letter-spacing:.08em; margin: 0 0 6px; }
  .sub { color: var(--muted); font-size: 13px; }
  .card { background: var(--panel); border:1px solid var(--line); border-radius:16px; padding:18px 20px; margin-top:16px; }
  .grid { display:grid; grid-template-columns: repeat(auto-fill, minmax(92px,1fr)); gap:10px; margin-top:12px; }
  .seat { border:1px solid var(--line); background:#fff; border-radius:12px; padding:14px 8px; text-align:center; cursor:pointer; font:inherit; }
  .seat b { display:block; font-size:18px; }
  .seat small { color: var(--muted); font-size:11px; }
  .seat.taken { background:#f1e9d8; color:var(--muted); cursor:default; }
  .seat.me { border-color: var(--gold); box-shadow: inset 0 0 0 2px var(--gold); }
  .seat:disabled { cursor:default; }
  .name { width:100%; font:inherit; padding:9px 11px; border:1px solid var(--line); border-radius:10px; margin-top:14px; background:#fff; }
  .hint { color: var(--muted); font-size:12px; margin-top:10px; line-height:1.7; }
  .role { text-align:center; padding: 8px 0 4px; }
  .role-icon { width:96px; height:96px; border-radius:20px; border:1px solid var(--line); background:#fff; object-fit:cover; }
  .role-icon.fallback { display:inline-grid; place-items:center; font-size:34px; color:#b9a88c; }
  .role-seat { font-size:20px; color: var(--muted); letter-spacing:.12em; }
  .role-identity {
    display:flex; align-items:center; justify-content:center; gap:12px;
    margin-top:12px; font-size:26px; color: var(--muted);
  }
  .role-identity .role-icon { width:52px; height:52px; border-radius:14px; object-fit:cover; border:1px solid var(--line); background:#fff; }
  .role-identity .role-icon.fallback { display:inline-grid; place-items:center; font-size:22px; color:#b9a88c; }
  .role-name { font-size:36px; letter-spacing:.06em; color: var(--ink); font-weight:400; }
  .role-dead { margin-top:8px; color: var(--blood); font-size:13px; }

  .draw-title { text-align:center; color: var(--muted); font-size:13px; letter-spacing:.08em; margin-bottom:6px; }
  .draw-stage { position: relative; height: 210px; margin: 4px auto 6px; max-width: 760px; }
  .draw-card {
    position: absolute; left: 50%; top: 50%; width: 96px; height: 128px;
    border-radius:14px; cursor:default; font: inherit; pointer-events:none; opacity:0;
    border:1px solid #3a322a; color:#e8c98a; font-size:40px; font-family: "Songti SC","Noto Serif SC",serif;
    background: radial-gradient(circle at 50% 32%, #3b332b, #1d1814 78%);
    display:grid; place-items:center; will-change: transform;
    transition: transform .45s cubic-bezier(.25,.8,.3,1), opacity .35s ease;
  }
  .draw-stage.shown .draw-card { opacity: 1; }
  .draw-stage.ready .draw-card { cursor:pointer; pointer-events:auto; }
  .draw-stage.ready .draw-card:hover { z-index: 50; scale: 1.06; }
  .draw-stage.shown .draw-card.taken { opacity: .3; filter: grayscale(1) brightness(.65); pointer-events: none; }
  .draw-card.taken::after {
    content: "已选"; position: absolute; bottom: 8px; left: 50%; transform: translateX(-50%);
    font-size: 11px; letter-spacing: .12em; color: #8f8271; font-family: -apple-system, "Microsoft YaHei", sans-serif;
  }
  .draw-stage.dimmed .draw-card:not(.picked) { opacity:.2; }
  .draw-card.picked { z-index: 60; animation: cardZoom .78s ease-in forwards; }
  @keyframes cardZoom {
    0% { scale: 1; rotate: 0deg; }
    55% { scale: 1.35; rotate: 12deg; }
    100% { scale: 2.6; rotate: 24deg; opacity: 0; }
  }
  @media (max-width: 640px) {
    .draw-stage { height: 170px; }
    .draw-card { width: 72px; height: 96px; font-size: 30px; }
  }
  .fullcard {
    position: fixed; inset: 0; z-index: 100; padding: 20px;
    background: rgba(20, 16, 12, .94); display: grid; place-items: center;
  }
  .fullcard[hidden] { display: none; }
  .fc-inner {
    width: min(520px, 92vw); background: var(--panel); border-radius: 22px;
    padding: 26px 24px 22px; text-align: center; box-shadow: 0 30px 80px rgba(0,0,0,.45);
    animation: zoomIn .5s cubic-bezier(.2,.8,.3,1.15);
  }
  @keyframes zoomIn { from { opacity:0; transform: scale(.55) rotate(10deg); } to { opacity:1; transform:none; } }
  .fc-seat { color: var(--muted); font-size: 15px; letter-spacing:.12em; }
  .fc-identity { display:flex; align-items:center; justify-content:center; gap:12px; margin:16px 0 0; font-size: 20px; color: var(--muted); }
  .fc-identity .role-icon { width: 84px; height: 84px; border-radius: 18px; }
  .fc-name { font-size: 40px; color: var(--ink); }
  .fc-ability { margin-top: 18px; padding: 14px 16px; background:#faf5ea; border:1px dashed var(--line); border-radius:12px; font-size:14px; line-height:1.9; text-align:left; }
  .fc-confirm { margin-top: 18px; width: 100%; font: inherit; font-size: 16px; padding: 13px 0; border: 0; border-radius: 12px; background: var(--ink); color: #fff8ea; cursor: pointer; }
  .role-card-enter { animation: roleIn .6s ease-out; }
  @keyframes roleIn { from { opacity:0; transform: translateY(16px) scale(.96); } to { opacity:1; transform:none; } }

  .board-dist {
    display: inline-block; margin-left: 10px; padding: 2px 10px; border-radius: 999px;
    border: 1px solid var(--line); background: #fffdf7; font-size: 12px; color: var(--muted);
    letter-spacing: .04em;
  }
  .board-title { font-size: 15px; letter-spacing:.08em; margin: 0 0 14px; }
  .night-cols { display:grid; grid-template-columns:1fr 1fr; gap:10px; }
  .night-col { background:#fff; border:1px solid var(--line); border-radius:12px; padding:10px 14px; }
  .night-col h4 { margin:0 0 6px; font-size:12px; color: var(--muted); letter-spacing:.08em; }
  .night-col ol { margin:0; padding-left:0; list-style:none; font-size:13px; }
  .night-col li { display:flex; align-items:center; gap:8px; padding:3px 0; }
  .night-col .ni { width:22px; height:22px; border-radius:6px; object-fit:cover; border:1px solid var(--line); background:#fff; flex:0 0 auto; }
  .night-col .ni.fallback { display:grid; place-items:center; font-size:10px; color:#b9a88c; }
  .team { margin-top:18px; }
  .team h4 { margin:0 0 8px; font-size:13px; color: var(--blood); letter-spacing:.08em; }
  .team-grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(250px, 1fr)); gap:8px; }
  .role-row {
    display:flex; gap:9px; background:#fff; border:1px solid var(--line);
    border-radius:10px; padding:8px 10px; align-items:flex-start;
  }
  .role-row.mine { border-color: var(--gold); box-shadow: inset 0 0 0 1px var(--gold); }
  .role-row img, .role-row .fallback {
    width:34px; height:34px; border-radius:8px; object-fit:cover; flex:0 0 auto;
    border:1px solid var(--line); background:#fff;
  }
  .role-row .fallback { display:grid; place-items:center; font-size:14px; color:#b9a88c; }
  .role-row .rn { font-size:14px; color: var(--ink); }
  .role-row .ra { font-size:12px; color: var(--muted); line-height:1.65; margin-top:2px; }
  .role-row .tag {
    font-style: normal; font-size:10px; color: var(--muted); border:1px solid var(--line);
    border-radius:4px; padding:0 4px; margin-left:4px;
  }
  @media (max-width: 640px) { .night-cols { grid-template-columns:1fr; } }
  .role-ability { margin-top:16px; padding:14px 16px; background:#faf5ea; border:1px dashed var(--line); border-radius:12px; font-size:14px; line-height:1.9; }
  .started-badge { display:inline-block; background: var(--blood); color:#fff8ea; border-radius:999px; padding:3px 12px; font-size:12px; }
  .waiting { text-align:center; color: var(--muted); padding: 28px 0; }
  .dot { animation: blink 1.4s infinite; }
  @keyframes blink { 0%,100%{opacity:.25} 50%{opacity:1} }
</style>
</head>
<body>
<div class="wrap">
  <div class="dead-banner" id="deadBanner" hidden>你已经死亡，直到游戏结束你将只会有一次投票机会</div>
  <div class="sub" id="scriptLine">等待说书人创建大厅…</div>

  <div class="card" id="joinCard" hidden>
    <div class="sub">选一个空座位坐下，等说书人开始游戏。</div>
    <input class="name" id="nameInput" maxlength="16" placeholder="你的名字（可留空）">
    <div class="grid" id="seats"></div>
    <div class="hint" id="hint">坐下后不要关页面，开始游戏时身份会直接显示在这里。</div>
  </div>

  <div class="card" id="waitCard" hidden>
    <div class="waiting">已入座 <b id="mySeat"></b>，等待说书人开始游戏<span class="dot">…</span></div>
    <div class="hint" style="text-align:center">说书人开始后，这里会自动显示你的身份。</div>
  </div>

  <div class="card" id="roleCard" hidden>
    <div class="role" id="roleBox"></div>
    <div class="role-ability" id="abilityBox"></div>
  </div>

  <div class="card draw" id="drawCard" hidden>
    <div class="draw-title">从下面选一张身份牌</div>
    <div class="draw-stage" id="drawStage"></div>
  </div>

  <div class="fullcard" id="fullCard" hidden>
    <div class="fc-inner">
      <div class="fc-seat" id="fcSeat"></div>
      <div class="fc-identity" id="fcIdentity"></div>
      <div class="fc-ability" id="fcAbility"></div>
      <button class="fc-confirm" id="fcConfirm">确认，开始游戏</button>
    </div>
  </div>

  <div class="card board" id="boardCard" hidden>
    <div class="board-title" id="boardTitle"></div>
    <div class="night-cols" id="nightCols"></div>
    <div id="teamSections"></div>
  </div>
</div>

<script>
const TOKEN_KEY = 'botc-player-token';
const urlToken = new URLSearchParams(location.search).get('token') || '';
let token = urlToken || localStorage.getItem(TOKEN_KEY) || '';
if (urlToken) localStorage.setItem(TOKEN_KEY, urlToken);
let lobby = null;
let mySeat = null;

const $ = id => document.getElementById(id);

async function api(path, body) {
  const res = await fetch(path, {
    method: body ? 'POST' : 'GET',
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  return res.json();
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, ch => ({ '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;' }[ch]));
}

function renderLobby() {
  const active = lobby && lobby.active;
  $('scriptLine').textContent = active
    ? `剧本：${lobby.script}${lobby.host ? ' · 说书人：' + lobby.host : ''} · ${lobby.seats.length} 人局`
    : '等待说书人创建大厅…';
  if (!active) $('scriptLine').hidden = false;

  const started = active && lobby.started;
  $('joinCard').hidden = !active || started || !!mySeat;
  $('waitCard').hidden = !active || started || !mySeat;

  if (active) {
    $('seats').innerHTML = lobby.seats.map(s => `
      <button class="seat ${s.taken ? 'taken' : ''} ${mySeat === s.seat ? 'me' : ''}"
        data-seat="${s.seat}" ${s.taken || mySeat ? 'disabled' : ''}>
        <b>${s.seat}号位</b><small>${s.taken ? esc(s.player || '已坐') : '空位'}</small>
      </button>`).join('');
    $('seats').querySelectorAll('[data-seat]:not([disabled])').forEach(btn => {
      btn.addEventListener('click', () => join(Number(btn.dataset.seat)));
    });
  }
}

async function join(seat) {
  const name = $('nameInput').value.trim();
  const res = await api('/api/join', { seat, name });
  if (res.error) { $('hint').textContent = res.error; return; }
  token = res.token;
  mySeat = res.seat;
  localStorage.setItem(TOKEN_KEY, token);
  await tick();
}

let drawBusy = false;
let lastMe = null;

function cardTransform(x, y, rot) {
  return `translate(calc(-50% + ${x}px), calc(-50% + ${y}px)) rotate(${rot}deg)`;
}

function showDraw(me) {
  const count = (me.board && me.board.players) || (lobby && lobby.seats && lobby.seats.length) || 8;
  const stage = $('drawStage');
  const takenList = (me.takenCards || []).filter(i => i !== me.card);
  const takenKey = takenList.join(',');
  // 仅在抽牌页仍打开时复用牌面。上一局抽过的牌已移除一次性点击监听。
  if (!$('drawCard').hidden && stage.dataset.count === String(count)
      && stage.dataset.taken === takenKey && stage.children.length) return;
  $('drawCard').hidden = false;
  $('roleCard').hidden = true;
  $('boardCard').hidden = true;
  stage.dataset.count = String(count);
  stage.dataset.taken = takenKey;
  stage.classList.remove('dimmed', 'ready', 'shown');
  stage.innerHTML = '';

  const width = stage.clientWidth || 700;
  const gap = Math.min(74, (width - 130) / Math.max(count - 1, 1));
  const cards = [];
  for (let i = 0; i < count; i++) {
    const el = document.createElement('button');
    el.className = 'draw-card';
    el.dataset.card = String(i);
    el.textContent = '?';
    const t = i - (count - 1) / 2;
    el.dataset.x = String(t * gap);
    el.dataset.y = String(Math.abs(t) * 4);
    el.dataset.rot = String(t * 5);
    el.style.transform = cardTransform(0, -6 - (i % 3) * 2, 0);
    if (takenList.includes(i)) el.classList.add('taken');
    stage.appendChild(el);
    if (!takenList.includes(i)) el.addEventListener('click', () => pickCard(el, stage), { once: true });
    cards.push(el);
  }

  const place = (mode, stagger) => {
    cards.forEach((el, i) => {
      const x = Number(el.dataset.x), y = Number(el.dataset.y), rot = Number(el.dataset.rot);
      el.style.transitionDelay = stagger ? (i * 45) + 'ms' : '0ms';
      el.style.transform = mode === 'stack'
        ? cardTransform((i % 3 - 1) * 2, -6 - (i % 3) * 2, 0)
        : cardTransform(x, y, rot);
    });
  };

  // ① 牌摊在桌面上
  requestAnimationFrame(() => {
    stage.classList.add('shown');
    place('spread', true);
  });

  // ② 收拢成一叠
  setTimeout(() => place('stack', false), 1050);

  // ③ 从牌堆发到桌面上
  setTimeout(() => place('spread', true), 1750);

  // ④ 发完可以点
  setTimeout(() => stage.classList.add('ready'), 1750 + count * 45 + 500);
  // 兜底：动画万一被浏览器节流，最多 6 秒后也允许点
  setTimeout(() => stage.classList.add('ready'), 6000);
}

async function pickCard(card, stage) {
  if (drawBusy) return;
  drawBusy = true;
  const index = Number(card.dataset.card);
  stage.classList.add('dimmed');
  card.classList.add('picked');
  let ok = true;
  try {
    const res = await api('/api/draw', { token, card: index });
    if (res.error) ok = false;
  } catch (e) { ok = false; }
  if (!ok) {
    // 被别人抢走了：重新拉牌面
    drawBusy = false;
    stage.classList.remove('dimmed');
    card.classList.remove('picked');
    stage.dataset.count = '';
    stage.dataset.taken = '';
    stage.innerHTML = '';
    return tick();
  }
  setTimeout(() => showFullCard(lastMe), 800);
}

function showFullCard(me) {
  const info = (me && me.roleInfo) || {};
  $('fcSeat').textContent = me ? `（${me.seat}）号` : '';
  const icon = me && me.icon
    ? `<img class="role-icon" src="${esc(me.icon)}" alt="">`
    : `<span class="role-icon fallback">${esc(((me && me.role) || '?').slice(0, 1))}</span>`;
  $('fcIdentity').innerHTML = `你的身份是 ${icon}<span class="fc-name">${esc((me && me.role) || '')}</span>`;
  $('fcAbility').textContent = info.a || '（这个角色没有能力文本）';
  $('fcConfirm').disabled = false;
  $('fullCard').hidden = false;
}

async function confirmReveal() {
  if (!drawBusy) return;
  $('fcConfirm').disabled = true;
  let ok = true;
  try {
    const res = await api('/api/reveal', { token });
    if (res.error) ok = false;
  } catch (e) { ok = false; }
  if (!ok) {
    // 失败时允许重按，不要卡死在禁用状态
    $('fcConfirm').disabled = false;
    return;
  }
  drawBusy = false;
  $('fullCard').hidden = true;
  const role = $('roleCard');
  role.hidden = false;
  role.classList.add('role-card-enter');
  setTimeout(() => role.classList.remove('role-card-enter'), 700);
  await tick();
}

async function renderMe() {
  if (!token) return;
  const me = await api('/api/me?token=' + encodeURIComponent(token));
  if (!me.active) { token = ''; localStorage.removeItem(TOKEN_KEY); mySeat = null; return; }
  mySeat = me.seat;
  lastMe = me;
  document.body.classList.toggle('is-dead', !!me.deadVote);
  $('deadBanner').hidden = !me.deadVote;
  $('scriptLine').hidden = !!me.started;
  if (me.started && me.role && !me.revealed) {
    if (me.card !== null && me.card !== undefined) {
      $('drawCard').hidden = true;
      if ($('fullCard').hidden) showFullCard(me);
      return;
    }
    showDraw(me);
    return;
  }
  $('drawCard').hidden = true;
  if (!me.started || !me.role) {
    $('roleCard').hidden = true;
    $('boardCard').hidden = true;
    $('fullCard').hidden = true;
    drawBusy = false;
    return;
  }
  const info = me.roleInfo || {};
  lastMe = me;
  $('roleCard').hidden = false;
  $('mySeat').textContent = me.seat + '号位';
  const icon = me.icon
    ? `<img class="role-icon" src="${esc(me.icon)}" alt="${esc(me.role)}">`
    : `<span class="role-icon fallback">${esc((me.role || '?').slice(0, 1))}</span>`;
  $('roleBox').innerHTML = `
    <div class="role-seat">（${me.seat}）号</div>
    <div class="role-identity">你的身份是 ${icon}<span class="role-name">${esc(me.role)}</span></div>
    ${me.dead ? '<div class="role-dead">你已经死亡</div>' : ''}`;
  $('abilityBox').textContent = info.a || '（这个角色没有能力文本）';
  renderBoard(me.board, me.role);
}

function renderBoard(board, myRole) {
  const card = $('boardCard');
  if (!card) return;
  if (!board || !board.teams) { card.hidden = true; return; }
  card.hidden = false;
  const dist = (board.dist && board.dist.length)
    ? board.dist
    : ['镇民','外来者','爪牙','恶魔'].map(t => (board.teams && board.teams[t] || []).length);
  $('boardTitle').innerHTML = `${esc(board.script || '')} · ${board.players || ''} 人局 · 夜晚行动顺序一览
    <span class="board-dist">配板 ${dist.join(' / ')}</span>`;
  const iconOf = {};
  Object.values(board.teams || {}).forEach(list => (list || []).forEach(row => { iconOf[row.name] = row.icon || ''; }));
  const col = (title, names) => `<div class="night-col"><h4>${title}</h4>
    <ol>${(names || []).map(n => {
      const icon = iconOf[n];
      return `<li>${icon
        ? `<img class="ni" src="${esc(icon)}" alt="">`
        : `<span class="ni fallback">${esc((n || '?').slice(0, 1))}</span>`}<span>${esc(n)}</span></li>`;
    }).join('')}</ol></div>`;
  $('nightCols').innerHTML = col('首个夜晚行动顺序', board.firstNight) + col('其他夜晚行动顺序', board.otherNight);
  const order = ['镇民','外来者','爪牙','恶魔','旅行者','传奇角色','奇遇角色'];
  const legend = board.legendary || [];
  const legendHtml = legend.length
    ? `<div class="team legendary"><h4>传奇角色（${legend.length}）</h4>
      <div class="team-grid">${legend.map(row => `
        <div class="role-row">
          ${row.icon ? `<img src="${esc(row.icon)}" alt="">` : `<span class="fallback">${esc((row.name || '?').slice(0, 1))}</span>`}
          <div><div class="rn">${esc(row.name)}</div><div class="ra">${esc(row.a || '')}</div></div>
        </div>`).join('')}</div></div>`
    : '';
  $('teamSections').innerHTML = legendHtml + order
    .filter(t => (board.teams[t] || []).length)
    .map(t => `<div class="team"><h4>${t}（${board.teams[t].length}）</h4>
      <div class="team-grid">${board.teams[t].map(row => `
        <div class="role-row ${row.name === myRole ? 'mine' : ''}">
          ${row.icon ? `<img src="${esc(row.icon)}" alt="">` : `<span class="fallback">${esc((row.name || '?').slice(0, 1))}</span>`}
          <div><div class="rn">${esc(row.name)}${row.first ? '<i class="tag">首夜</i>' : ''}${row.other ? '<i class="tag">夜晚</i>' : ''}</div>
          <div class="ra">${esc(row.a || '')}</div></div>
        </div>`).join('')}</div></div>`).join('');
}

document.getElementById('fcConfirm').addEventListener('click', confirmReveal);

async function tick() {
  lobby = await api('/api/lobby');
  await renderMe();
  if (mySeat) $('mySeat').textContent = mySeat + '号位';
  renderLobby();
}

renderLobby();
tick();
setInterval(tick, 1500);
</script>
</body>
</html>
"""


def _send(
    handler: BaseHTTPRequestHandler,
    body: bytes,
    content_type: str,
    status: int = 200,
    cache_control: str = "no-store",
    gzip_ok: bool = True,
) -> None:
    """发送字节响应；大一点的文本响应按需 gzip（图标本身已压缩，跳过）。"""
    accept = handler.headers.get("Accept-Encoding", "")
    if gzip_ok and "gzip" in accept and len(body) >= 512:
        body = gzip.compress(body)
        handler.send_response(status)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Encoding", "gzip")
        handler.send_header("Vary", "Accept-Encoding")
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Cache-Control", cache_control)
        handler.end_headers()
        handler.wfile.write(body)
        return
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", cache_control)
    handler.end_headers()
    handler.wfile.write(body)


def _json(handler: BaseHTTPRequestHandler, payload: dict, status: int = 200) -> None:
    _send(handler, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", status)


def _html(handler: BaseHTTPRequestHandler, body: str, status: int = 200) -> None:
    _send(handler, body.encode("utf-8"), "text/html; charset=utf-8", status)


class Handler(BaseHTTPRequestHandler):
    server_version = "BOTC-Lobby/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:  # 安静一点
        return

    # ---------------------------------------------------------------- helpers
    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except (ValueError, UnicodeDecodeError):
            return {}

    def _cookies(self) -> dict:
        raw = self.headers.get("Cookie") or ""
        out = {}
        for part in raw.split(";"):
            if "=" in part:
                key, value = part.split("=", 1)
                out[key.strip()] = value.strip()
        return out

    def _panel_html(self) -> str | None:
        """面板文件改了自动重读，不用重启服务器。"""
        path = getattr(self.server, "panel_path", None)
        if not path:
            return getattr(self.server, "panel_html", None)
        try:
            st = os.stat(path)
        except OSError:
            return getattr(self.server, "panel_html", None)
        cache = getattr(self.server, "panel_cache", None)
        if cache and cache[0] == st.st_mtime_ns and cache[1] == st.st_size:
            return cache[2]
        try:
            with open(path, encoding="utf-8") as handle:
                html = handle.read()
        except OSError:
            return getattr(self.server, "panel_html", None)
        self.server.panel_cache = (st.st_mtime_ns, st.st_size, html)  # type: ignore[attr-defined]
        return html

    def _serve_icon(self, name: str) -> None:
        """服务器版图标：从 data/web-icons/ 按需返回，浏览器可缓存。

        缩略图文件名本身是百分号编码的（和 URL 一致），所以这里按原样匹配，
        不做 unquote，避免和磁盘上的文件名对不上。
        """
        if not name or ".." in name or "/" in name or "\\" in name:
            return _json(self, {"error": "bad icon"}, 404)
        icons_dir = getattr(self.server, "icons_dir", None) or os.path.join(APP_ROOT, "data", "web-icons")
        file_path = os.path.join(icons_dir, name)
        if not os.path.isfile(file_path):
            return _json(self, {"error": "not found"}, 404)
        try:
            with open(file_path, "rb") as fh:
                data = fh.read()
        except OSError:
            return _json(self, {"error": "not found"}, 404)
        content_type = "image/png" if name.lower().endswith(".png") else "application/octet-stream"
        _send(self, data, content_type, cache_control="public, max-age=86400, immutable", gzip_ok=False)

    def _is_host(self) -> bool:
        key = getattr(self.server, "host_key", "")
        return bool(key) and self._cookies().get("botc_host") == key

    def _query(self) -> dict:
        from urllib.parse import parse_qs, urlparse

        return {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}

    # ---------------------------------------------------------------- routes
    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path.startswith("/icons/"):
            return self._serve_icon(path[len("/icons/"):])
        if path == "/":
            return _html(self, PLAYER_PAGE)
        if path == "/host":
            key = self._query().get("key", "")
            if key and key == getattr(self.server, "host_key", ""):
                # 说书人入口：种 cookie 后跳转，地址栏不留密钥
                self.send_response(302)
                self.send_header(
                    "Set-Cookie",
                    f"botc_host={key}; Path=/; HttpOnly; SameSite=Lax; Max-Age=31536000",
                )
                self.send_header("Location", "/host")
                self.end_headers()
                return
            if not self._is_host():
                return _html(self, LOGIN_PAGE)
            panel = self._panel_html()
            if panel is None:
                return _html(self, "<p>面板构建失败：请确认 data/roles.jsonl 等数据已提交，或改用 --panel 指定一个单文件面板。</p>", 404)
            return _html(self, panel)
        if path == "/api/host-link":
            if not self._is_host():
                return _json(self, {"error": "只有说书人能看到入口"}, 403)
            base = self._join_url().rstrip("/")
            return _json(self, {"url": f"{base}/host?key={self.server.host_key}"})
        if path == "/api/qr":
            text = self._query().get("text", "")
            if not text or len(text) > 512:
                return _json(self, {"error": "二维码内容不合法"}, 400)
            svg = _qr_svg(text)
            if svg is None:
                return _json(self, {"error": "二维码组件不可用"}, 500)
            data = svg.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/api/scripts/uploaded":
            if not self._is_host():
                return _json(self, {"error": "只有说书人能看到上传的剧本"}, 403)
            with _UPLOAD_LOCK:
                return _json(self, {"ok": True, "scripts": _read_upload_index(self.server)})
        if path == "/api/deploy/status":
            if not self._is_host():
                return _json(self, {"error": "只有说书人能看到更新状态"}, 403)
            with _DEPLOY_LOCK:
                payload = {
                    "running": DEPLOY_STATE["running"],
                    "ok": DEPLOY_STATE["ok"],
                    "version": DEPLOY_STATE["version"],
                    "error": DEPLOY_STATE["error"],
                    "log": list(DEPLOY_STATE.get("log", [])),
                }
            return _json(self, payload)
        if path == "/api/lobby":
            with _LOCK:
                return _json(self, _lobby_view(STATE["session"]))
        if path == "/api/me":
            token = self._query().get("token", "")
            with _LOCK:
                session = STATE["session"]
                if not session:
                    return _json(self, {"active": False})
                for seat, info in session["seats"].items():
                    if info["token"] and info["token"] == token:
                        role = (info.get("cover") or info["role"]) if session["started"] else None
                        info_role = session["role_info"].get(role, {}) if role else {}
                        return _json(self, {
                            "active": True,
                            "seat": seat,
                            "name": info["player"],
                            "started": session["started"],
                            "role": role,
                            "roleInfo": info_role,
                            "icon": info_role.get("icon") or "",
                            "board": _player_board(session.get("board"), len(session["seats"])),
                            "revealed": bool(info.get("revealed")),
                            "card": info.get("card"),
                            "takenCards": sorted(int(k) for k in (session.get("taken_cards") or {}).keys()),
                            "dead": bool(info.get("dead")),
                            "deadVote": bool(info.get("dead_vote")),
                        })
                return _json(self, {"active": True, "seat": None, "started": session["started"]})
        if path == "/api/session":
            with _LOCK:
                session = STATE["session"]
                return _json(self, {
                    "active": bool(session),
                    "started": bool(session and session["started"]),
                    "joinUrl": self._join_url() if session else "",
                })
        return _json(self, {"error": "not found"}, 404)

    def _join_url(self) -> str:
        """玩家要访问的地址：本地用局域网 IP，部署到公网时用请求的域名。"""
        host_header = self.headers.get("Host") or ""
        host = host_header.split(":")[0]
        proto = self.headers.get("X-Forwarded-Proto") or "http"
        port = self.server.server_address[1]
        private = (
            not host
            or host in ("127.0.0.1", "localhost", "0.0.0.0")
            or host.startswith("192.168.")
            or host.startswith("10.")
            or host.startswith("172.")
        )
        if private:
            return f"http://{lan_ip()}:{port}/"
        # 公网域名（Render/Fly/VPS）：带回端口就用请求里的 Host，否则用域名
        if ":" in host_header:
            return f"{proto}://{host_header}/"
        return f"{proto}://{host}/"

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        body = self._body()

        if path == "/api/login":
            key = str(body.get("key") or "")
            if not key or key != getattr(self.server, "host_key", ""):
                return _json(self, {"error": "口令不对"}, 403)
            self.send_response(200)
            self.send_header(
                "Set-Cookie",
                f"botc_host={key}; Path=/; HttpOnly; SameSite=Lax; Max-Age=31536000",
            )
            payload = json.dumps({"ok": True}).encode("utf-8")
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        if path == "/api/deploy":
            if not self._is_host():
                return _json(self, {"error": "只有说书人能更新服务器"}, 403)
            if os.name == "nt":
                return _json(self, {"error": "更新服务器只能在部署的 Linux 服务器面板使用；本地请先 push 到 GitHub"}, 400)
            docker_mode = os.environ.get("BOTC_DOCKER") == "1"
            if not docker_mode and not os.path.isdir(os.path.join(APP_ROOT, ".git")):
                return _json(self, {"error": "服务器不是 git 仓库，无法从 GitHub 拉取"}, 400)
            with _DEPLOY_LOCK:
                if DEPLOY_STATE["running"]:
                    return _json(self, {"error": "已有更新正在进行"}, 409)
                DEPLOY_STATE.update({
                    "running": True, "ok": None, "version": "", "error": "", "log": [],
                })
                _deploy_log("开始从 GitHub 拉取…")
            try:
                from deploy.update import server_update

                result = server_update(log=_deploy_log)
                with _DEPLOY_LOCK:
                    DEPLOY_STATE["ok"] = True
                    DEPLOY_STATE["version"] = result.get("version", "")
                return _json(self, {"ok": True, **result})
            except Exception as exc:  # noqa: BLE001 - 把可读错误给面板
                _deploy_log(f"更新失败：{exc}")
                with _DEPLOY_LOCK:
                    DEPLOY_STATE["ok"] = False
                    DEPLOY_STATE["error"] = str(exc)
                return _json(self, {"error": str(exc)}, 400)
            finally:
                with _DEPLOY_LOCK:
                    DEPLOY_STATE["running"] = False
        if path == "/api/scripts/upload":
            if not self._is_host():
                return _json(self, {"error": "只有说书人能上传剧本"}, 403)
            data = body.get("data")
            if isinstance(data, dict) and isinstance(data.get("roles"), list):
                data = data["roles"]
            if not isinstance(data, list):
                return _json(self, {"error": "JSON 必须是剧本角色数组"}, 400)
            with _UPLOAD_LOCK:
                try:
                    item = _build_uploaded_script(self.server, str(body.get("filename") or "script.json"), data)
                except Exception as exc:  # noqa: BLE001 - 把可读错误返回给面板
                    return _json(self, {"error": str(exc)}, 400)
            return _json(self, {"ok": True, **item})
        if path == "/api/session":
            if not self._is_host():
                return _json(self, {"error": "只有说书人能开大厅"}, 403)
            seats = body.get("seats") or []
            if not seats:
                return _json(self, {"error": "没有座位配置"}, 400)
            with _LOCK:
                STATE["session"] = _new_session(
                    str(body.get("script") or ""),
                    seats,
                    body.get("roleInfo") or {},
                    str(body.get("hostName") or ""),
                    body.get("board") or {},
                )
                session = STATE["session"]
            return _json(self, {
                "ok": True,
                "hostToken": session["host_token"],
                "joinUrl": self._join_url(),
                "seats": len(session["seats"]),
            })

        if path == "/api/join":
            try:
                seat = int(body.get("seat"))
            except (TypeError, ValueError):
                return _json(self, {"error": "座位号不对"}, 400)
            with _LOCK:
                session = STATE["session"]
                if not session:
                    return _json(self, {"error": "说书人还没开大厅"}, 400)
                info = session["seats"].get(seat)
                if not info:
                    return _json(self, {"error": "没有这个座位"}, 400)
                if info["player"]:
                    return _json(self, {"error": "这个座位已经有人了"}, 400)
                if session["started"]:
                    return _json(self, {"error": "游戏已经开始了"}, 400)
                name = str(body.get("name") or "").strip()[:16] or f"{seat}号玩家"
                info["player"] = name
                info["token"] = secrets.token_urlsafe(12)
                info["revealed"] = False
                info["card"] = None
                return _json(self, {"ok": True, "seat": seat, "token": info["token"]})

        if path == "/api/newgame":
            if not self._is_host():
                return _json(self, {"error": "只有说书人能开新局"}, 403)
            with _LOCK:
                session = STATE["session"]
                if not session:
                    return _json(self, {"error": "还没有大厅"}, 400)
                if body.get("hostToken") != session["host_token"]:
                    return _json(self, {"error": "说书人凭证不对"}, 403)
                error = _apply_game_setup(session, body)
                if error:
                    return _json(self, {"error": error}, 400)
                for info in session["seats"].values():
                    info["revealed"] = False
                    info["card"] = None
                    info["dead"] = False
                    info["dead_vote"] = False
                session["taken_cards"] = {}
                session["started"] = False
                players = sum(1 for i in session["seats"].values() if i["player"])
                return _json(self, {"ok": True, "players": players, "seats": len(session["seats"])})

        if path == "/api/dead":
            if not self._is_host():
                return _json(self, {"error": "只有说书人能标记死亡"}, 403)
            try:
                seat = int(body.get("seat"))
            except (TypeError, ValueError):
                return _json(self, {"error": "座位号不对"}, 400)
            with _LOCK:
                session = STATE["session"]
                if not session:
                    return _json(self, {"error": "还没有大厅"}, 400)
                if body.get("hostToken") != session["host_token"]:
                    return _json(self, {"error": "说书人凭证不对"}, 403)
                info = session["seats"].get(seat)
                if not info:
                    return _json(self, {"error": "没有这个座位"}, 400)
                info["dead"] = bool(body.get("dead"))
                if "vote" in body:
                    info["dead_vote"] = bool(body.get("vote"))
                return _json(self, {
                    "ok": True,
                    "seat": seat,
                    "dead": info["dead"],
                    "deadVote": bool(info.get("dead_vote")),
                })

        if path == "/api/draw":
            token = str(body.get("token") or "")
            try:
                card = int(body.get("card"))
            except (TypeError, ValueError):
                return _json(self, {"error": "牌号不对"}, 400)
            with _LOCK:
                session = STATE["session"]
                if not session or not session["started"]:
                    return _json(self, {"error": "游戏还没开始"}, 400)
                taken = session.setdefault("taken_cards", {})
                if str(card) in taken or card in taken:
                    return _json(self, {"error": "这张牌已经被拿走了"}, 409)
                for info in session["seats"].values():
                    if info["token"] and info["token"] == token:
                        if info.get("card") is not None:
                            return _json(self, {"error": "你已经抽过牌了", "card": info["card"]}, 409)
                        info["card"] = card
                        taken[str(card)] = info["player"]
                        return _json(self, {"ok": True, "card": card})
                return _json(self, {"error": "找不到这个座位"}, 403)

        if path == "/api/reveal":
            token = str(body.get("token") or "")
            with _LOCK:
                session = STATE["session"]
                if not session or not session["started"]:
                    return _json(self, {"error": "游戏还没开始"}, 400)
                for info in session["seats"].values():
                    if info["token"] and info["token"] == token:
                        info["revealed"] = True
                        return _json(self, {"ok": True})
                return _json(self, {"error": "找不到这个座位"}, 403)

        if path == "/api/start":
            if not self._is_host():
                return _json(self, {"error": "只有说书人能开始游戏"}, 403)
            with _LOCK:
                session = STATE["session"]
                if not session:
                    return _json(self, {"error": "还没有大厅"}, 400)
                if body.get("hostToken") != session["host_token"]:
                    return _json(self, {"error": "说书人凭证不对"}, 403)
                if session["started"]:
                    return _json(self, {"error": "游戏已经开始了"}, 409)
                # 旧面板只传 hostToken。新面板在同一把锁内同步最终配置并开放抽牌。
                if "seats" in body:
                    error = _apply_game_setup(session, body, require_all_seats=True)
                    if error:
                        return _json(self, {"error": error}, 400)
                session["started"] = True
                return _json(self, {"ok": True})

        if path == "/api/reset":
            if not self._is_host():
                return _json(self, {"error": "只有说书人能重置"}, 403)
            with _LOCK:
                session = STATE["session"]
                if not session:
                    return _json(self, {"ok": True})
                if body.get("hostToken") != session["host_token"]:
                    return _json(self, {"error": "说书人凭证不对"}, 403)
                session["taken_cards"] = {}
                for info in session["seats"].values():
                    info["player"] = None
                    info["token"] = None
                    info["revealed"] = False
                    info["card"] = None
                info["card"] = None
                session["started"] = False
                return _json(self, {"ok": True})

        return _json(self, {"error": "not found"}, 404)


def load_or_create_key(key_file: str | None, explicit: str | None) -> str:
    """说书人口令：显式指定 > 环境变量 > 本地文件（第一次随机生成后固定下来）。"""
    if explicit:
        return explicit
    env = os.environ.get("HOST_KEY")
    if env:
        return env
    if key_file:
        try:
            with open(key_file, encoding="utf-8") as handle:
                saved = handle.read().strip()
                if saved:
                    return saved
        except OSError:
            pass
        key = secrets.token_urlsafe(12)
        try:
            with open(key_file, "w", encoding="utf-8") as handle:
                handle.write(key)
            os.chmod(key_file, 0o600)
        except OSError:
            pass
        return key
    return secrets.token_urlsafe(12)


def _build_panel_html() -> str | None:
    """服务器版面板：从 git 里提交的 data/ 构建（图标走 /icons/，不内联）。"""
    try:
        from panel.build import build_server_html

        return build_server_html()
    except Exception as exc:  # noqa: BLE001 - 数据缺失时给可读日志，不打断启动
        print(f"[panel] 服务器面板构建失败（缺 data/？）：{exc}", flush=True)
        return None


def create_server(
    port: int = 8777,
    host: str = "0.0.0.0",
    panel_path: str | None = None,
    host_key: str | None = None,
    key_file: str | None = None,
    upload_dir: str | None = None,
    scripts_path: str | None = None,
    night_book_path: str | None = None,
    icons_dir: str | None = None,
) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), Handler)
    server.host_key = load_or_create_key(key_file, host_key)  # type: ignore[attr-defined]
    server.upload_dir = upload_dir or os.path.join(APP_ROOT, "data", "scripts", "uploads")  # type: ignore[attr-defined]
    server.scripts_path = scripts_path or os.path.join(APP_ROOT, "data", "scripts", "scripts.jsonl")  # type: ignore[attr-defined]
    server.night_book_path = night_book_path or os.path.join(APP_ROOT, "data", "night_order.json")  # type: ignore[attr-defined]
    server.icons_dir = icons_dir or os.path.join(APP_ROOT, "data", "web-icons")  # type: ignore[attr-defined]

    panel_html = None
    if panel_path:
        try:
            with open(panel_path, encoding="utf-8") as handle:
                panel_html = handle.read()
        except OSError:
            panel_html = None
    if panel_html is None:
        # 没指定 --panel（或文件不存在）：服务器自己从 data/ 构建轻量面板
        panel_html = _build_panel_html()

    server.panel_html = panel_html  # type: ignore[attr-defined]
    # panel_path 只在「读文件」模式下有意义；构建模式下置空，走内存缓存
    server.panel_path = panel_path if (panel_path and panel_html is not None and os.path.exists(panel_path)) else None  # type: ignore[attr-defined]
    server.panel_cache = None  # type: ignore[attr-defined]
    return server


def lan_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="血染钟楼 · 玩家端大厅")
    parser.add_argument("--port", type=int, default=8777)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--panel", default=None, help="可选：指定已构建的单文件面板；不填则服务器从 data/ 自己构建轻量面板")
    parser.add_argument(
        "--host-key",
        default="",
        help="说书人口令；不填则用 HOST_KEY 环境变量，再不行用 --key-file 里保存的，第一次会自动生成并保存",
    )
    parser.add_argument("--key-file", default=".host_key", help="口令保存文件（默认 .host_key）")
    args = parser.parse_args(argv)

    server = create_server(
        args.port, args.host, args.panel, host_key=args.host_key or None, key_file=args.key_file
    )
    host_key = server.host_key  # type: ignore[attr-defined]
    ip = lan_ip()
    print(f"玩家端：   http://{ip}:{args.port}/")
    print(f"说书人端： http://{ip}:{args.port}/host")
    print(f"说书人口令：{host_key}")
    print(f"（口令已保存在 {os.path.abspath(args.key_file)}，下次启动不变；别人打开 /host 只会看到输入口令）")
    print("（Ctrl+C 结束）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
