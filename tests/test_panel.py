"""面板测试：数据装配、模板注入、转义。

真实数据缺失时自动跳过依赖 roles.jsonl 的用例。
"""

import json
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from collections import Counter

from panel.build import build, build_payload, player_names_from, render  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROLES = os.path.join(ROOT, "data", "roles.jsonl")
HAS_DATA = os.path.exists(ROLES)


class TestNames(unittest.TestCase):
    def test_split_names(self):
        self.assertEqual(player_names_from("小明,小红、小刚 小美"), ["小明", "小红", "小刚", "小美"])

    def test_empty(self):
        self.assertEqual(player_names_from(""), [])
        self.assertEqual(player_names_from(None), [])


@unittest.skipUnless(HAS_DATA, "缺少 data/roles.jsonl")
class TestPayload(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = build_payload(script="暗流涌动", players=8, seed=3, names=["甲", "乙"], custom_icons=False)

    def test_players_match_slot(self):
        self.assertEqual(len(self.payload["players"]), 8)
        self.assertEqual(self.payload["players"][0]["name"], "甲")
        self.assertEqual(self.payload["players"][2]["name"], "3号位", "名字不够时回落到座位号")
        self.assertEqual(self.payload["players"][0]["seat"], 1)
        self.assertEqual([p["seat"] for p in self.payload["players"]], list(range(1, 9)))

    def test_every_player_has_role_and_type(self):
        for player in self.payload["players"]:
            self.assertTrue(player["role"])
            self.assertIn(player["roleType"], {"镇民", "外来者", "爪牙", "恶魔", "旅行者"})

    def test_night_book_has_both_phases(self):
        book = self.payload["nightBook"]
        phases = {entry["phase"] for entry in book}
        self.assertEqual(phases, {"首个夜晚", "其他夜晚"})
        self.assertEqual(len(book), 213)

    def test_night_book_sorted_within_phase(self):
        book = self.payload["nightBook"]
        for phase in ("首个夜晚", "其他夜晚"):
            indexes = [e["index"] for e in book if e["phase"] == phase]
            self.assertEqual(indexes, sorted(indexes))

    def test_catalog_tokens_are_wellformed(self):
        for role, entry in self.payload["catalog"].items():
            for token in entry["k"]:
                self.assertTrue(token["names"], role)
                # 自制角色的标记只有名字（来自剧本 JSON 的 reminders），没有时机说明
                if not entry.get("custom"):
                    self.assertTrue(token["place_when"] or token["place_condition"], role)
            self.assertIn(entry["t"], {"镇民", "外来者", "爪牙", "恶魔", "旅行者", "传奇角色", "奇遇角色", "未知"})

    def test_official_roster_counts(self):
        # 板子一览依赖 catalog 里的 scripts 字段：暗流涌动应为 13/4/4/1
        catalog = self.payload["catalog"]
        members = [name for name, entry in catalog.items() if "暗流涌动" in (entry.get("s") or [])]
        counts = Counter(catalog[name]["t"] for name in members)
        self.assertEqual(counts["镇民"], 13)
        self.assertEqual(counts["外来者"], 4)
        self.assertEqual(counts["爪牙"], 4)
        self.assertEqual(counts["恶魔"], 1)

    def test_meta_has_distribution(self):
        self.assertEqual(sum(self.payload["meta"]["distribution"].values()), 8)

    def test_catalog_carries_icons(self):
        icons = [e["i"] for e in self.payload["catalog"].values() if e.get("i")]
        self.assertTrue(icons, "目录没拿到图标")
        self.assertTrue(all(i.startswith("data:image/") for i in icons))
        for player in self.payload["players"]:
            self.assertIn(player["role"], self.payload["catalog"])

    def test_no_icons_flag(self):
        plain = build_payload(script="暗流涌动", players=8, seed=3, with_icons=False, custom_icons=False)
        self.assertTrue(all("i" not in e for e in plain["catalog"].values()))

    def test_library_and_custom_roles(self):
        self.assertIn("library", self.payload)
        library = self.payload["library"]
        if not library:
            self.skipTest("没有导入剧本 JSON")
        sample = library[0]
        self.assertTrue(sample["roles"])
        for _name, team in sample["roles"]:
            self.assertIn(team, {"镇民", "外来者", "爪牙", "恶魔", "旅行者", "传奇角色", "奇遇角色", "未知"})
        custom = [name for name, entry in self.payload["catalog"].items() if entry.get("custom")]
        self.assertTrue(custom, "板子库里的原创角色没进 catalog")
        # 夜晚序号（firstNight/otherNight）要带进 catalog，夜里才排得进自制步骤
        self.assertTrue(any(entry.get("fn") or entry.get("on") for entry in self.payload["catalog"].values() if entry.get("custom")))
        # B 站期号：能对上就带上
        linked = [s for s in library if s.get("issue")]
        if os.path.exists(os.path.join(ROOT, "data", "scripts", "bili_links.json")):
            self.assertTrue(linked, "bili_links 存在却没有剧本对上期号")
            self.assertTrue(all(str(s.get("url", "")).startswith("http") for s in linked))

    def test_payload_supports_redealing(self):
        self.assertIn("暗流涌动", self.payload["scripts"])
        self.assertEqual(len(self.payload["nightBook"]), 213)
        self.assertIn("男爵", self.payload["modifiers"])
        self.assertTrue(self.payload["travelers"])
        self.assertEqual(len(self.payload["distribution"]), 11)

    def test_reproducible_with_seed(self):
        again = build_payload(script="暗流涌动", players=8, seed=3, custom_icons=False)
        self.assertEqual(
            [p["role"] for p in again["players"]],
            [p["role"] for p in self.payload["players"]],
        )


class TestRender(unittest.TestCase):
    def test_payload_is_embedded(self):
        payload = {"meta": {"script": "测试", "players": 5}, "players": [], "steps": {"first": [], "other": []}, "tokens": {}, "jinx": []}
        html = render(payload)
        match = re.search(r'<script id="botc-data" type="application/json">(.*?)</script>', html, re.S)
        self.assertIsNotNone(match, "数据没嵌进页面")
        self.assertEqual(json.loads(match.group(1))["meta"]["script"], "测试")

    def test_closing_script_is_escaped(self):
        payload = {
            "meta": {"script": "</script><b>x</b>"},
            "players": [],
            "steps": {"first": [], "other": []},
            "tokens": {},
            "jinx": [],
        }
        html = render(payload)
        body = html.split('id="botc-data"', 1)[1]
        self.assertNotIn("</script><b>", body.split("</script>", 1)[0])

    def test_template_has_no_placeholder_left(self):
        html = render({"meta": {}, "players": [], "steps": {"first": [], "other": []}, "tokens": {}, "jinx": []})
        self.assertNotIn("/*__DATA__*/null", html)


@unittest.skipUnless(HAS_DATA, "缺少 data/roles.jsonl")
class TestBuildFile(unittest.TestCase):
    def test_build_writes_self_contained_file(self):
        tmp = tempfile.mkdtemp()
        out = os.path.join(tmp, "panel.html")
        path = build(out=out, script="暗流涌动", players=8, seed=1, custom_icons=False)
        self.assertTrue(os.path.exists(path))
        with open(path, encoding="utf-8") as fh:
            html = fh.read()
        self.assertGreater(len(html), 10000)
        self.assertIn("夜晚流程台", html)
        self.assertNotIn("http://", html.split("botc-data")[0], "不应引用外部资源")


if __name__ == "__main__":
    unittest.main(verbosity=2)
