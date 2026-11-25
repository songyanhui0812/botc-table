"""极简对局状态机：发牌、夜晚推进、处决、胜负判定。

刻意不做「能力自动结算」——《染》的能力大多依赖说书人裁量与对话，硬编码只会
错得自信。这里只固化**规则的硬骨架**：

* 存活/死亡与旅行者不参与胜负人数
* 处决门槛：票数 >= 存活玩家人数的一半（向上取整）
* 胜负：恶魔全灭 -> 善良胜；存活非旅行者 <= 2 -> 邪恶胜
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .jinx import find_jinx
from .night import other_nights, first_night

TRAVELER = "旅行者"


@dataclass
class Player:
    name: str
    role: str
    role_type: str
    alive: bool = True
    death_cause: str = ""
    votes_used: bool = False

    @property
    def is_traveler(self) -> bool:
        return self.role_type == TRAVELER


@dataclass
class Game:
    players: list[Player] = field(default_factory=list)
    day: int = 0
    log: list[str] = field(default_factory=list)

    # ---------------------------------------------------------------- 构造
    @classmethod
    def deal(cls, setup: dict, index, names: list[str] | None = None) -> "Game":
        """把 ``build_setup`` 的产物发给玩家。

        ``names`` 省略时用「玩家1…玩家N」占位；角色顺序打散，避免按类型聚集。
        注意：这里不做随机洗牌，保证同 seed 的复现性交给调用方。
        """
        flat = [role for role_type in ("爪牙", "恶魔", "镇民", "外来者")
                for role in setup["roles"].get(role_type, [])]
        if names and len(names) != len(flat):
            raise ValueError(f"玩家数 {len(names)} 与角色数 {len(flat)} 不一致")
        players = []
        for i, role in enumerate(flat):
            record = index.roles.get(role) or {}
            players.append(
                Player(
                    name=(names[i] if names else f"玩家{i + 1}"),
                    role=role,
                    role_type=record.get("role_type", ""),
                )
            )
        return cls(players=players)

    # ---------------------------------------------------------------- 查询
    def alive(self, include_travelers: bool = False) -> list[Player]:
        return [
            p for p in self.players
            if p.alive and (include_travelers or not p.is_traveler)
        ]

    def by_name(self, name: str) -> Player:
        for player in self.players:
            if player.name == name:
                return player
        raise KeyError(f"没有这名玩家：{name}")

    def demons(self) -> list[Player]:
        return [p for p in self.players if p.role_type == "恶魔"]

    def role_names(self) -> list[str]:
        return [p.role for p in self.players]

    def jinxes(self) -> list[dict]:
        return find_jinx(self.role_names())

    # ---------------------------------------------------------------- 夜晚
    def begin_night(self) -> list[dict]:
        """进入夜晚，返回需要执行的步骤表。"""
        self.day += 1
        steps = first_night(self.role_names()) if self.day == 1 else other_nights(self.role_names())
        self.log.append(f"第 {self.day} 夜开始，共 {len(steps)} 个步骤")
        return steps

    def kill(self, name: str, cause: str = "") -> None:
        player = self.by_name(name)
        if not player.alive:
            self.log.append(f"{name} 已经死了，忽略这次死亡")
            return
        player.alive = False
        player.death_cause = cause
        self.log.append(f"{name}（{player.role}）死亡" + (f"：{cause}" if cause else ""))

    def kill_demon(self) -> None:
        for demon in self.demons():
            if demon.alive:
                self.kill(demon.name, "恶魔被击杀")

    # ---------------------------------------------------------------- 白天
    def required_votes(self) -> int:
        """处决门槛：存活玩家人数的一半，向上取整。"""
        return math.ceil(len(self.alive()) / 2)

    def execute(self, name: str, votes: int) -> dict:
        threshold = self.required_votes()
        ok = votes >= threshold
        self.log.append(f"处决 {name}：{votes} 票 / 需要 {threshold} 票 -> {'通过' if ok else '未通过'}")
        if ok:
            self.kill(name, f"处决（{votes} 票）")
        return {"nominee": name, "votes": votes, "threshold": threshold, "executed": ok}

    # ---------------------------------------------------------------- 结算
    def winner(self) -> str | None:
        if not any(p.alive for p in self.demons()):
            return "善良"
        if len(self.alive()) <= 2:
            return "邪恶"
        return None

    def ending(self) -> dict:
        winner = self.winner()
        return {
            "winner": winner,
            "alive": [p.name for p in self.alive()],
            "dead": [p.name for p in self.players if not p.alive],
            "days": self.day,
        }
