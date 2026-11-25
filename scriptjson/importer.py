"""导入「剧本 JSON」文件夹（官方剧本工具 / 在线魔典导出的格式）。

一个剧本 JSON 长这样：

    [
      {"id": "_meta", "name": "剧本名", "author": "作者", "logo": "..."},
      {"id": "washerwoman", "name": "洗衣妇", "team": "townsfolk",
       "ability": "……", "firstNight": 1, "reminders": ["镇民"], "name_eng": "Washerwoman"}
    ]

坑：不少文件只写 ``{"id": "washerwoman"}``，没有名字和阵营。所以导入分两遍：
第一遍把全目录里出现过的角色定义收成 ``id -> 角色`` 字典，第二遍拿它回填。
"""

from __future__ import annotations

import json
import os
import re

#: 英文 team -> 百科里的中文角色类型
TEAM_MAP = {
    "townsfolk": "镇民",
    "outsider": "外来者",
    "minion": "爪牙",
    "demon": "恶魔",
    "traveller": "旅行者",
    "traveler": "旅行者",
    "fabled": "传奇角色",
    "loric": "奇遇角色",
    "": "未知",
}

SKIP_IDS = {"", "_meta", "meta"}


def _read_json(path: str):
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            with open(path, "r", encoding=encoding) as fh:
                return json.load(fh)
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    return None


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def normalize_team(team: str) -> str:
    return TEAM_MAP.get((team or "").strip().lower(), "未知")


def iter_raw(root: str) -> list[tuple[str, list]]:
    """遍历目录，返回 ``[(路径, 解析后的数组)]``。"""
    files: list[str] = []
    for base, _dirs, names in os.walk(root):
        for name in names:
            if name.lower().endswith(".json"):
                files.append(os.path.join(base, name))
    files.sort()
    raws: list[tuple[str, list]] = []
    for path in files:
        data = _read_json(path)
        if isinstance(data, list):
            raws.append((path, data))
    return raws


def collect_defs(raws: list[tuple[str, list]]) -> dict[str, dict]:
    """从所有文件里收集 ``id -> 角色定义``（取字段最全的一份）。"""
    defs: dict[str, dict] = {}
    for _path, data in raws:
        for entry in data:
            if not isinstance(entry, dict):
                continue
            rid = entry.get("id") or ""
            if rid.lower() in SKIP_IDS or not entry.get("name"):
                continue
            score = sum(bool(entry.get(k)) for k in ("name", "team", "ability", "name_eng", "reminders"))
            old = defs.get(rid)
            if not old or score > old["_score"]:
                defs[rid] = {**entry, "_score": score}
    return defs


def _entry_to_role(entry: dict, defs: dict[str, dict]) -> tuple[dict | None, bool]:
    rid = entry.get("id") or ""
    base = defs.get(rid, {})
    name = (entry.get("name") or base.get("name") or "").strip()
    if not name:
        return None, False
    if "&" in name or "＆" in name:
        return {"__jinx__": True, "pair": name, "text": (entry.get("ability") or base.get("ability") or "").strip()}, False
    filled = bool(entry.get("name")) and bool(entry.get("team"))
    image = entry.get("image", base.get("image", ""))
    if isinstance(image, list):
        image = image[0] if image else ""
    return (
        {
            "id": rid,
            "name": name,
            "name_eng": entry.get("name_eng") or base.get("name_eng", ""),
            "team": normalize_team(entry.get("team") or base.get("team", "")),
            "ability": (entry.get("ability") or base.get("ability") or "").strip(),
            "reminders": entry.get("reminders") or base.get("reminders") or [],
            "first_night": entry.get("firstNight", base.get("firstNight")),
            "other_night": entry.get("otherNight", base.get("otherNight")),
            "setup": bool(entry.get("setup", base.get("setup"))),
            "image": image,
            "flavor": (entry.get("flavor") or base.get("flavor") or "").strip(),
            "edition": entry.get("edition") or base.get("edition", ""),
        },
        not filled,
    )


def parse_script(path: str, data: list, defs: dict[str, dict] | None = None) -> dict | None:
    defs = defs or {}
    meta: dict = {}
    roles: list[dict] = []
    jinxes: list[dict] = []
    resolved = 0
    for entry in data:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("id", "")).lower() in SKIP_IDS:
            meta = entry
            continue
        role, from_dict = _entry_to_role(entry, defs)
        if role and role.get("__jinx__"):
            jinxes.append({"pair": role["pair"], "text": role["text"]})
            continue
        if not role:
            continue
        resolved += int(from_dict)
        roles.append(role)

    if not roles:
        return None

    counts: dict[str, int] = {}
    for role in roles:
        counts[role["team"]] = counts.get(role["team"], 0) + 1
    game_roles = [r for r in roles if r["team"] in {"镇民", "外来者", "爪牙", "恶魔"}]

    return {
        "name": (meta.get("name") or os.path.splitext(os.path.basename(path))[0]).strip(),
        "author": (meta.get("author") or "").strip(),
        "logo": meta.get("logo") or "",
        "almanac": meta.get("almanac") or "",
        "roles": roles,
        "jinxes": jinxes,
        "counts": counts,
        "game_size": len(game_roles),
        # 普通剧本会把整副角色都列出来（暗流涌动就有 22 个），
        # 只有 40 个以上的才是「角色合集 / 角色集」
        "kind": "collection" if len(game_roles) > 40 else "script",
        "filled_from_dict": resolved,
        "source": path,
    }


def import_dir(root: str, roles_path: str = "data/roles.jsonl") -> dict:
    """递归导入整个文件夹，返回统计。"""
    raws = iter_raw(root)
    defs = collect_defs(raws)
    wiki_names, wiki_eng = load_wiki_roles(roles_path)

    scripts: list[dict] = []
    seen: dict[tuple, str] = {}
    duplicates: list[dict] = []
    failed: list[dict] = []
    for path, data in raws:
        parsed = parse_script(path, data, defs)
        if not parsed:
            failed.append({"path": path, "reason": "没有可识别的角色"})
            continue
        key = (parsed["name"], tuple(sorted(r["name"] for r in parsed["roles"])))
        if key in seen:
            duplicates.append({"path": path, "same_as": seen[key], "name": parsed["name"]})
            continue
        seen[key] = path
        scripts.append(parsed)

    # 角色覆盖：和百科已有的 233 个角色比对（中文名 / 英文 id 双路匹配）
    extra: dict[str, dict] = {}
    matched = 0
    total_roles = 0
    for script in scripts:
        for role in script["roles"]:
            total_roles += 1
            if role["name"] in wiki_names or _norm(role["name_eng"] or role["id"]) in wiki_eng:
                matched += 1
                continue
            key = role["name"]
            entry = extra.setdefault(
                key,
                {
                    "name": role["name"],
                    "id": role["id"],
                    "name_eng": role["name_eng"],
                    "team": role["team"],
                    "ability": role["ability"],
                    "reminders": role["reminders"],
                    "first_night": role["first_night"],
                    "other_night": role["other_night"],
                    "image": role.get("image", ""),
                    "scripts": [],
                },
            )
            if script["name"] not in entry["scripts"]:
                entry["scripts"].append(script["name"])

    stats = {
        "root": root,
        "json_files": len(raws),
        "scripts_total": len(scripts),
        "scripts": sum(1 for s in scripts if s["kind"] == "script"),
        "collections": sum(1 for s in scripts if s["kind"] == "collection"),
        "jinx_cards": sum(len(s["jinxes"]) for s in scripts),
        "defs_in_dict": len(defs),
        "filled_from_dict": sum(s["filled_from_dict"] for s in scripts),
        "duplicates": len(duplicates),
        "failed": len(failed),
        "role_entries": total_roles,
        "matched_wiki_roles": matched,
        "matched_ratio": round(matched / total_roles, 3) if total_roles else 0,
        "extra_roles": len(extra),
    }
    return {
        "stats": stats,
        "scripts": scripts,
        "extra_roles": sorted(extra.values(), key=lambda r: (-len(r["scripts"]), r["name"])),
        "duplicates": duplicates,
        "failed": failed,
    }


def load_wiki_roles(roles_path: str = "data/roles.jsonl") -> tuple[set[str], set[str]]:
    names: set[str] = set()
    eng: set[str] = set()
    if not os.path.exists(roles_path):
        return names, eng
    with open(roles_path, "r", encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            record = json.loads(line)
            names.add(record["name"])
            if record.get("english_name"):
                eng.add(_norm(record["english_name"]))
    return names, eng


def write_outputs(result: dict, out_dir: str = "data/scripts") -> dict:
    os.makedirs(out_dir, exist_ok=True)
    scripts = result["scripts"]

    def strip(role: dict) -> dict:
        return {
            "id": role["id"],
            "name": role["name"],
            "name_eng": role["name_eng"],
            "team": role["team"],
            "ability": role["ability"],
            "reminders": role["reminders"],
            "first_night": role["first_night"],
            "other_night": role["other_night"],
            "setup": role["setup"],
        }

    with open(os.path.join(out_dir, "scripts.jsonl"), "w", encoding="utf-8") as fh:
        for script in scripts:
            fh.write(
                json.dumps(
                    {
                        "name": script["name"],
                        "author": script["author"],
                        "logo": script["logo"],
                        "almanac": script["almanac"],
                        "kind": script["kind"],
                        "counts": script["counts"],
                        "game_size": script["game_size"],
                        "roles": [strip(r) for r in script["roles"]],
                        "jinxes": script["jinxes"],
                        "source": script["source"],
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )

    with open(os.path.join(out_dir, "extra_roles.jsonl"), "w", encoding="utf-8") as fh:
        for role in result["extra_roles"]:
            fh.write(json.dumps(role, ensure_ascii=False) + "\n")

    with open(os.path.join(out_dir, "index.json"), "w", encoding="utf-8") as fh:
        json.dump(
            {
                **result["stats"],
                "duplicate_examples": result["duplicates"][:10],
                "failed_examples": result["failed"][:10],
                "names": sorted({s["name"] for s in scripts}),
            },
            fh,
            ensure_ascii=False,
            indent=2,
        )
    return result["stats"]
