"""设置规则引擎：人数配比、剧本角色池、设置调整（男爵 / 教父 / 卡扎力……）。

数据来源
--------
* 人数配比：官方「旅行者列表」上的固定表（5~15 人）。该表在百科里是图片，
  文字页只给出「角色类型/阵营分布根据玩家人数固定」这句话，所以表本身硬编码
  在这里，并由 ``tests/test_engine.py`` 用人数守恒做校验。
* 设置调整：百科 `设置调整` 页（`data/raw/*_设置调整.wiki`），包括优先级顺序、
  「先加总再取整」的钳制规则，以及各角色的增减量。
* 角色池：``data/roles.jsonl`` 的 ``scripts`` 字段（第 1 步爬虫的产物）。
"""

from __future__ import annotations

import json
import os
import random
from collections import Counter
from dataclasses import dataclass, field

#: 人数 -> (镇民, 外来者, 爪牙, 恶魔)。来源：官方旅行者列表。
BASE_DISTRIBUTION: dict[int, tuple[int, int, int, int]] = {
    5: (3, 0, 1, 1),
    6: (3, 1, 1, 1),
    7: (5, 0, 1, 1),
    8: (5, 1, 1, 1),
    9: (5, 2, 1, 1),
    10: (7, 0, 2, 1),
    11: (7, 1, 2, 1),
    12: (7, 2, 2, 1),
    13: (9, 0, 3, 1),
    14: (9, 1, 3, 1),
    15: (9, 2, 3, 1),
}

MIN_PLAYERS, MAX_PLAYERS = 5, 15

TYPES = ("镇民", "外来者", "爪牙", "恶魔")


@dataclass(frozen=True)
class SetupModifier:
    """一个角色的设置调整效果（``设置调整`` 页的「相关角色」表）。"""

    outsiders: int = 0
    minions: int = 0
    demons: int = 0
    note: str = ""


#: 基础配置变动：直接加减某类型数量，缺口由镇民补齐（见页面第 4 条规则）。
BASE_MODIFIERS: dict[str, SetupModifier] = {
    "男爵": SetupModifier(outsiders=+2, note="+2 外来者，-2 镇民"),
    "教父": SetupModifier(outsiders=0, note="+1 或 -1 外来者，由说书人选择（默认不变）"),
    "方古": SetupModifier(outsiders=+1, note="+1 外来者，-1 镇民"),
    "亡骨魔": SetupModifier(outsiders=-1, note="-1 外来者，+1 镇民"),
    "气球驾驶员": SetupModifier(outsiders=+1, note="+0~1 外来者，-对应镇民"),
    "隐士": SetupModifier(outsiders=-1, note="-0~1 外来者，+对应镇民"),
    "召唤师": SetupModifier(demons=-1, note="-1 恶魔，+1 镇民"),
    "哨兵": SetupModifier(outsiders=+1, note="+1 或 -1 外来者，或不变"),
    "赶尸人": SetupModifier(outsiders=-1, note="-1 外来者，+1 镇民"),
    "穷奇": SetupModifier(outsiders=+1, note="+1 外来者，-1 镇民"),
    "饕餮": SetupModifier(outsiders=+1, note="+1 外来者，-1 镇民"),
    # 这两个是 0 净变化，但要提醒说书人去做额外动作
    "小怪宝": SetupModifier(minions=+1, note="+1 爪牙，自己不进入盲抽袋（无需 -1 镇民）"),
    "卡扎力": SetupModifier(minions=0, note="移除所有爪牙，加镇民补足人数"),
    "堤丰之首": SetupModifier(minions=0, note="移除所有爪牙，加镇民补足人数"),
}

#: 认知覆盖 / 特殊设置：数量上的处理规则已写明，但需要说书人手工指定具体玩家。
COGNITIVE_MODIFIERS: dict[str, SetupModifier] = {
    "酒鬼": SetupModifier(outsiders=-1, note="-1 酒鬼、+1 镇民：真正拿到酒鬼标记的是那名镇民"),
    "疯子": SetupModifier(note="与恶魔同种类则不变；否则 -1 疯子 +1 恶魔（线上可用任意恶魔）"),
    "提线木偶": SetupModifier(note="-1 提线木偶 +1 镇民，抽取后再指定与恶魔相邻的善良玩家"),
    "悟道者": SetupModifier(outsiders=+1, note="-1 悟道者、+1 外来者"),
    "赏金猎人": SetupModifier(note="设置时先放一名邪恶镇民，首夜再告知其转变"),
}

#: 会彻底改变抽牌方式的角色：引擎只提示，不代劳。
EXOTIC_MODIFIERS: dict[str, str] = {
    "军团": "超过半数的角色标记替换成军团，其余善良角色由说书人决定",
    "无神论者": "移除所有邪恶角色，说书人可任意配置，只要标记数等于玩家人数",
    "戏子": "所有善良角色标记替换成戏子",
    "教皇": "加入重复的善良角色",
    "遗忘之门": "由说书人从袋中抽标记，不交给玩家",
    "园丁": "由说书人决定每名玩家的角色",
}

INCREASE_SPECIFIC_ROLES: dict[str, str] = {
    "唱诗男孩": "+1 国王，-1 其他镇民",
    "村夫": "+0~2 村夫，-对应数量的其他镇民",
    "巡山人": "+1 落难少女，-1 镇民",
}


@dataclass
class ScriptIndex:
    """从 roles.jsonl 建的索引：剧本 -> 各类型角色。"""

    roles: dict[str, dict] = field(default_factory=dict)

    @classmethod
    def load(cls, path: str = "data/roles.jsonl") -> "ScriptIndex":
        index = cls()
        if not os.path.exists(path):
            raise FileNotFoundError(
                f"找不到 {path}，先跑一次爬虫：python -m crawler --out data"
            )
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    record = json.loads(line)
                    index.roles[record["name"]] = record
        return index

    def names(self) -> set[str]:
        return set(self.roles)

    def by_type(self, role_type: str, scripts: tuple[str, ...] | None = None) -> list[str]:
        out = []
        for name, record in self.roles.items():
            if record.get("role_type") != role_type:
                continue
            if scripts and not (set(record.get("scripts") or []) & set(scripts)):
                continue
            out.append(name)
        return sorted(out)

    def by_script(self, script: str, role_type: str | None = None) -> list[str]:
        return sorted(
            name
            for name, record in self.roles.items()
            if script in (record.get("scripts") or [])
            and (role_type is None or record.get("role_type") == role_type)
        )

    def composition(self, script: str) -> Counter:
        return Counter(
            record.get("role_type")
            for name, record in self.roles.items()
            if script in (record.get("scripts") or [])
        )

    def ability(self, name: str) -> str:
        return (self.roles.get(name) or {}).get("ability", "")


def base_distribution(players: int) -> tuple[int, int, int, int]:
    if players < MIN_PLAYERS:
        raise ValueError(f"{players} 人不够开局：《染》最少 {MIN_PLAYERS} 人")
    if players > MAX_PLAYERS:
        # 超过 15 人时，多出来的人以旅行者身份加入，基础配置仍按 15 人算
        players = MAX_PLAYERS
    return BASE_DISTRIBUTION[players]


def build_setup(
    scripts: tuple[str, ...] | list[str],
    players: int,
    *,
    index: ScriptIndex | None = None,
    include: tuple[str, ...] = (),
    exclude: tuple[str, ...] = (),
    seed: int | None = None,
) -> dict:
    """生成一套合法的角色配置。

    返回 ``{players, scripts, distribution, roles, warnings, jinxes, special}``。
    ``distribution`` 是钳制后的 ``{镇民, 外来者, 爪牙, 恶魔}``，``roles`` 是对应
    角色名单；``warnings`` 收集需要说书人手工处理的点（酒鬼、提线木偶、军团……）。
    """
    index = index or ScriptIndex.load()
    scripts = tuple(scripts) if isinstance(scripts, (list, tuple)) else (scripts,)
    rng = random.Random(seed)
    warnings: list[str] = []

    if players > MAX_PLAYERS:
        warnings.append(f"{players} 人局：基础配置按 15 人，多出的 {players - MAX_PLAYERS} 人应为旅行者")

    townsfolk, outsiders, minions, demons = base_distribution(players)

    # 可用池：只在给定剧本里选；不足时报错而不是悄悄降级
    pool = {t: index.by_type(t, scripts) for t in TYPES}
    for forced in include:
        record = index.roles.get(forced)
        if not record:
            raise ValueError(f"未知角色：{forced}")
        script_hit = set(record.get("scripts") or []) & set(scripts)
        if not script_hit:
            warnings.append(f"{forced} 不属于剧本 {scripts}，按自定义局处理")
        pool.setdefault(record["role_type"], []).append(forced)

    # ---- 设置调整：先加总所有增减，再统一钳制（页面第 4 条） ----
    present = set(include)
    delta_outsiders = 0
    delta_minions = 0
    delta_demons = 0
    special: list[str] = []
    for name, mod in {**BASE_MODIFIERS, **COGNITIVE_MODIFIERS}.items():
        if name in present:
            delta_outsiders += mod.outsiders
            delta_minions += mod.minions
            delta_demons += mod.demons
            if mod.note:
                warnings.append(f"{name}：{mod.note}")
    for name, text in EXOTIC_MODIFIERS.items():
        if name in present:
            special.append(f"{name}：{text}")
    for name, text in INCREASE_SPECIFIC_ROLES.items():
        if name in present:
            warnings.append(f"{name}：{text}")

    cap_outsiders = len(pool["外来者"])
    cap_minions = len(pool["爪牙"])
    cap_demons = max(1, len(pool["恶魔"]))

    raw_outsiders = outsiders + delta_outsiders
    outsiders = max(0, min(raw_outsiders, cap_outsiders))
    if outsiders != raw_outsiders:
        warnings.append(
            f"外来者 {outsiders + delta_outsiders:+d} 被钳制为 {outsiders}（剧本只有 {cap_outsiders} 个外来者）"
        )

    raw_minions = minions + delta_minions
    minions = max(0, min(raw_minions, cap_minions))
    demons = max(1, min(demons + delta_demons, cap_demons))

    # 卡扎力 / 堤丰之首：爪牙在首夜才由能力产生，配比表直接改成 0 爪牙，
    # 空出来的位置由镇民填（页面里写作「移除所有爪牙，随后加入镇民直到人数相等」）。
    if {"卡扎力", "堤丰之首"} & present:
        minions = 0
        warnings.append("卡扎力/堤丰之首：配比表里爪牙为 0，首夜由能力制造爪牙")

    # 人数守恒：外来者/爪牙的增减全部由镇民吸收
    townsfolk = players - outsiders - minions - demons
    if townsfolk < 1:
        warnings.append(f"配比异常：镇民只剩 {townsfolk} 个，请检查剧本与设置调整")
    if townsfolk > len(pool["镇民"]) and pool["镇民"]:
        warnings.append(f"剧本里只有 {len(pool['镇民'])} 个镇民，不够填 {townsfolk} 个位置")

    distribution = {"镇民": townsfolk, "外来者": outsiders, "爪牙": minions, "恶魔": demons}

    # ---- 抽角色 ----
    chosen: dict[str, list[str]] = {}
    for role_type in TYPES:
        want = distribution[role_type]
        forced = [n for n in pool.get(role_type, []) if n in present]
        candidates = [n for n in pool.get(role_type, []) if n not in present and n not in exclude]
        rng.shuffle(candidates)
        picked = forced[:want] + candidates[: max(0, want - len(forced))]
        if len(picked) < want:
            warnings.append(f"{role_type}不足：需要 {want} 个，只有 {len(picked)} 个可选")
        chosen[role_type] = picked

    return {
        "players": players,
        "scripts": list(scripts),
        "distribution": distribution,
        "roles": chosen,
        "warnings": warnings,
        "special": special,
    }
