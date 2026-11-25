"""规则引擎：合法角色池、相克检测、夜晚顺序、对局状态机。

    from engine import ScriptIndex, build_setup, find_jinx, first_night

    index = ScriptIndex.load()
    setup = build_setup(("暗流涌动",), 8, index=index, seed=42)
    find_jinx([r for roles in setup["roles"].values() for r in roles])
"""

from .game import Game, Player
from .jinx import by_role, find_jinx, load_rules
from .night import first_night, other_nights, sequence, who_acts
from .setup import BASE_DISTRIBUTION, ScriptIndex, base_distribution, build_setup

__all__ = [
    "Game",
    "Player",
    "ScriptIndex",
    "build_setup",
    "base_distribution",
    "BASE_DISTRIBUTION",
    "find_jinx",
    "by_role",
    "load_rules",
    "first_night",
    "other_nights",
    "sequence",
    "who_acts",
]
