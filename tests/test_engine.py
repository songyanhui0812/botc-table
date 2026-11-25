"""规则引擎测试：配比守恒、设置调整钳制、相克、夜晚顺序、胜负判定。

有真实数据的用例会在缺少 ``data/roles.jsonl`` 时自动跳过，方便只跑逻辑部分。
"""

import json
import math
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine.game import Game  # noqa: E402
from engine.jinx import find_jinx  # noqa: E402
from engine.night import first_night, who_acts  # noqa: E402
from engine.setup import (  # noqa: E402
    BASE_DISTRIBUTION,
    ScriptIndex,
    base_distribution,
    build_setup,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROLES = os.path.join(ROOT, "data", "roles.jsonl")
JINX = os.path.join(ROOT, "data", "jinx.json")
NIGHT = os.path.join(ROOT, "data", "night_order.json")
HAS_DATA = all(os.path.exists(p) for p in (ROLES, JINX, NIGHT))

FIXTURE_ROLES = [
    {"name": "甲", "role_type": "镇民", "scripts": ["测试剧本"], "ability": "甲能力"},
    {"name": "乙", "role_type": "镇民", "scripts": ["测试剧本"], "ability": "乙能力"},
    {"name": "丙", "role_type": "镇民", "scripts": ["测试剧本"], "ability": "丙能力"},
    {"name": "丁", "role_type": "镇民", "scripts": ["测试剧本"], "ability": "丁能力"},
    {"name": "戊", "role_type": "镇民", "scripts": ["测试剧本"], "ability": "戊能力"},
    {"name": "己", "role_type": "镇民", "scripts": ["测试剧本"], "ability": "己能力"},
    {"name": "外一", "role_type": "外来者", "scripts": ["测试剧本"], "ability": "x"},
    {"name": "外二", "role_type": "外来者", "scripts": ["测试剧本"], "ability": "x"},
    {"name": "牙一", "role_type": "爪牙", "scripts": ["测试剧本"], "ability": "x"},
    {"name": "牙二", "role_type": "爪牙", "scripts": ["测试剧本"], "ability": "x"},
    {"name": "男爵", "role_type": "爪牙", "scripts": ["测试剧本"], "ability": "+2 外来者"},
    {"name": "魔一", "role_type": "恶魔", "scripts": ["测试剧本"], "ability": "x"},
    {"name": "卡扎力", "role_type": "恶魔", "scripts": ["测试剧本"], "ability": "移除所有爪牙"},
]


def fixture_index() -> ScriptIndex:
    return ScriptIndex(roles={r["name"]: r for r in FIXTURE_ROLES})


class TestDistribution(unittest.TestCase):
    def test_known_values(self):
        self.assertEqual(base_distribution(5), (3, 0, 1, 1))
        self.assertEqual(base_distribution(8), (5, 1, 1, 1))
        self.assertEqual(base_distribution(15), (9, 2, 3, 1))

    def test_conservation(self):
        for players in range(5, 16):
            total = sum(base_distribution(players))
            self.assertEqual(total, players, f"{players} 人的配比之和不对")

    def test_edges(self):
        with self.assertRaises(ValueError):
            base_distribution(4)
        self.assertEqual(base_distribution(18), base_distribution(15))


class TestBuildSetup(unittest.TestCase):
    def test_fixture_players_conserved(self):
        setup = build_setup(("测试剧本",), 9, index=fixture_index(), seed=1)
        self.assertEqual(sum(setup["distribution"].values()), 9)
        picked = [r for roles in setup["roles"].values() for r in roles]
        self.assertEqual(len(picked), 9)
        self.assertEqual(len(set(picked)), 9, "不应重复出现同一角色")

    def test_baron_adds_outsiders_and_removes_townsfolk(self):
        # 9 人基础 5/2/1/1；剧本只有 2 个外来者，男爵 +2 会被钳制在 2
        setup = build_setup(("测试剧本",), 9, index=fixture_index(), include=("男爵",), seed=1)
        self.assertEqual(setup["distribution"]["外来者"], 2)
        self.assertEqual(sum(setup["distribution"].values()), 9)

    def test_clamp_reports_reason(self):
        setup = build_setup(("测试剧本",), 9, index=fixture_index(), include=("男爵",), seed=1)
        self.assertTrue(any("钳制" in w for w in setup["warnings"]), setup["warnings"])

    def test_kazali_removes_minions(self):
        setup = build_setup(("测试剧本",), 8, index=fixture_index(), include=("卡扎力",), seed=2)
        self.assertEqual(setup["distribution"]["爪牙"], 0)
        self.assertEqual(sum(setup["distribution"].values()), 8)

    def test_unknown_role_raises(self):
        with self.assertRaises(ValueError):
            build_setup(("测试剧本",), 8, index=fixture_index(), include=("不存在",))

    def test_unavailable_outsiders_warn(self):
        setup = build_setup(("测试剧本",), 10, index=fixture_index(), seed=3)
        self.assertEqual(sum(setup["distribution"].values()), 10)
        self.assertTrue(all(v >= 0 for v in setup["distribution"].values()))


@unittest.skipUnless(HAS_DATA, "缺少 data/，先跑 python -m crawler")
class TestRealData(unittest.TestCase):
    def setUp(self):
        self.index = ScriptIndex.load(ROLES)

    def test_every_script_has_one_demon_at_least(self):
        for script in ("暗流涌动", "黯月初升", "梦殒春宵"):
            comp = self.index.composition(script)
            self.assertGreaterEqual(comp["恶魔"], 1, script)

    def test_trouble_brewing_pool_is_correct(self):
        setup = build_setup(("暗流涌动",), 8, index=self.index, seed=3)
        self.assertEqual(setup["distribution"], {"镇民": 5, "外来者": 1, "爪牙": 1, "恶魔": 1})
        for roles in setup["roles"].values():
            for role in roles:
                self.assertIn("暗流涌动", self.index.roles[role]["scripts"])

    def test_card_version_extras_are_not_script_members(self):
        # 利维坦出现在暗流涌动页的「包含于卡牌版中的实验性角色」清单里，不算该剧本
        self.assertNotIn("暗流涌动", self.index.roles["利维坦"]["scripts"])

    def test_every_setup_modifier_role_exists(self):
        from engine.setup import BASE_MODIFIERS, COGNITIVE_MODIFIERS, EXOTIC_MODIFIERS, INCREASE_SPECIFIC_ROLES

        names = set(BASE_MODIFIERS) | set(COGNITIVE_MODIFIERS) | set(EXOTIC_MODIFIERS) | set(INCREASE_SPECIFIC_ROLES)
        missing = [n for n in names if n not in self.index.roles]
        self.assertEqual(missing, [], "设置调整表里有角色名对不上百科")

    def test_jinx_detection(self):
        hits = find_jinx(["公主", "哈迪寂亚"])
        self.assertEqual(len(hits), 1)
        self.assertIn("公主", hits[0]["text"])
        self.assertEqual(find_jinx(["男爵", "间谍"]), [])

    def test_night_order_filters_to_present_roles(self):
        steps = first_night(["占卜师", "小恶魔"])
        names = [s["name"] for s in steps]
        self.assertIn("占卜师", names)
        self.assertNotIn("士兵", names)  # 不在场就不该出现
        # 小恶魔在「其他夜晚」才行动，首夜表里没有它是对的
        self.assertNotIn("小恶魔", names)
        self.assertEqual(names[-1], "黎明")

    def test_demon_appears_in_other_nights(self):
        from engine.night import other_nights

        names = [s["name"] for s in other_nights(["小恶魔", "占卜师"])]
        self.assertIn("小恶魔", names)

    def test_who_acts_excludes_fixed_steps(self):
        self.assertNotIn("爪牙信息", who_acts(["占卜师"], "首个夜晚"))


@unittest.skipUnless(HAS_DATA, "缺少 data/，先跑 python -m crawler")
class TestGame(unittest.TestCase):
    def setUp(self):
        self.index = ScriptIndex.load(ROLES)
        setup = build_setup(("暗流涌动",), 8, index=self.index, seed=5)
        self.game = Game.deal(setup, self.index)

    def test_deal_covers_everyone(self):
        self.assertEqual(len(self.game.players), 8)
        self.assertEqual(len(self.game.demons()), 1)

    def test_vote_threshold(self):
        self.assertEqual(self.game.required_votes(), math.ceil(8 / 2))
        self.game.kill(self.game.players[0].name)
        self.assertEqual(self.game.required_votes(), math.ceil(7 / 2))

    def test_execution_needs_threshold(self):
        target = [p for p in self.game.players if p.role_type == "爪牙"][0]
        result = self.game.execute(target.name, votes=3)
        self.assertFalse(result["executed"])
        result = self.game.execute(target.name, votes=self.game.required_votes())
        self.assertTrue(result["executed"])

    def test_good_wins_when_demon_dies(self):
        self.game.kill_demon()
        self.assertEqual(self.game.winner(), "善良")

    def test_evil_wins_when_two_alive(self):
        survivors = self.game.players[:2]
        for player in self.game.players[2:]:
            self.game.kill(player.name)
        self.assertTrue(all(p.alive for p in survivors))
        self.assertEqual(self.game.winner(), "邪恶")

    def test_travelers_do_not_count(self):
        from engine.game import Player

        self.game.players.append(Player(name="旅", role="主教", role_type="旅行者"))
        self.assertEqual(len(self.game.alive()), 8, "旅行者不计入胜负人数")
        self.assertEqual(len(self.game.alive(include_travelers=True)), 9)


if __name__ == "__main__":
    unittest.main(verbosity=2)
