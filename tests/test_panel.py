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

from panel.build import _num, build, build_library, build_payload, player_names_from, render  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROLES = os.path.join(ROOT, "data", "roles.jsonl")
SCRIPTS = os.path.join(ROOT, "data", "scripts", "scripts.jsonl")
HAS_DATA = os.path.exists(ROLES)
HAS_SCRIPTS = os.path.exists(SCRIPTS)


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


FIXED = "夜晚行动顺序一览"


def night_book_fixture():
    """最小百科顺序表：只放测试用到的固定步骤和角色。"""
    rows = [
        ("首个夜晚", 1, "黄昏", FIXED),
        ("首个夜晚", 12, "爪牙信息", FIXED),
        ("首个夜晚", 18, "恶魔信息", FIXED),
        ("首个夜晚", 54, "洗衣妇", "洗衣妇"),
        ("首个夜晚", 59, "占卜师", "占卜师"),
        ("首个夜晚", 87, "黎明", FIXED),
        ("其他夜晚", 1, "黄昏", FIXED),
        ("其他夜晚", 47, "小恶魔", "小恶魔"),
        ("其他夜晚", 124, "黎明", FIXED),
    ]
    return [{"phase": p, "index": i, "name": n, "page": page, "action": "", "note": ""} for p, i, n, page in rows]


def write_scripts(path, records):
    with open(path, "w", encoding="utf-8") as fh:
        for record in records:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def script_record(name, roles):
    return {"kind": "script", "name": name, "author": "", "roles": roles, "jinxes": []}


class TestNightOrderData(unittest.TestCase):
    def test_num_keeps_decimal_positions(self):
        # 剧本 JSON 用 1.01 / 1.03 / 1.2 这种小数插在整数顺序之间，不能截断成 1
        self.assertEqual(_num(1.01), 1.01)
        self.assertEqual(_num("1.03"), 1.03)
        self.assertEqual(_num(1.2), 1.2)
        self.assertEqual(_num(None), 0)
        self.assertEqual(_num(""), 0)

    def test_library_night_order_uses_this_boards_json(self):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "scripts.jsonl")
        write_scripts(path, [script_record("测试板", [
            {"name": "洗衣妇", "team": "镇民", "first_night": 10, "other_night": 0},
            {"name": "占卜师", "team": "镇民", "first_night": 30, "other_night": 0},
            {"name": "自定义甲", "team": "镇民", "first_night": 20, "other_night": 0},
            {"name": "自定义乙", "team": "镇民", "first_night": 5, "other_night": 0},
            {"name": "不行动", "team": "镇民", "first_night": 0, "other_night": 0},
            {"name": "小恶魔", "team": "恶魔", "first_night": 0, "other_night": 47},
        ])])
        library = build_library(path, catalog={}, night_book=night_book_fixture())
        self.assertEqual(len(library), 1)
        night = library[0]["night"]
        first = night["first"]
        self.assertEqual([row[0] for row in first], ["自定义乙", "洗衣妇", "自定义甲", "占卜师"])
        self.assertEqual(first[0][1], 5)          # 首个自制：按原表 5
        self.assertEqual(first[1][1], 54)         # 官方锚点：百科顺序
        self.assertEqual(first[2][1], 56.5)       # 两个锚点之间按剧本原表插值
        self.assertEqual(first[3][1], 59)
        self.assertNotIn("不行动", [row[0] for row in first])
        self.assertEqual(night["other"], [["小恶魔", 47]])

    def test_library_keeps_decimal_order(self):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "scripts.jsonl")
        write_scripts(path, [script_record("小数板", [
            {"name": "甲", "team": "镇民", "first_night": 1.01, "other_night": 0},
            {"name": "乙", "team": "镇民", "first_night": 1.03, "other_night": 0},
            {"name": "丙", "team": "镇民", "first_night": 1.2, "other_night": 0},
            {"name": "洗衣妇", "team": "镇民", "first_night": 10, "other_night": 0},
            {"name": "小恶魔", "team": "恶魔", "first_night": 0, "other_night": 0},
        ])])
        library = build_library(path, catalog={}, night_book=night_book_fixture())
        first = library[0]["night"]["first"]
        self.assertEqual([row[0] for row in first], ["甲", "乙", "丙", "洗衣妇"])
        self.assertEqual([row[1] for row in first[:3]], [1.01, 1.03, 1.2])

    def test_same_custom_role_keeps_each_boards_own_order(self):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "scripts.jsonl")
        write_scripts(path, [
            script_record("白天板", [
                {"name": "自定义丙", "team": "镇民", "first_night": 5, "other_night": 0},
                {"name": "洗衣妇", "team": "镇民", "first_night": 10, "other_night": 0},
                {"name": "厨师", "team": "镇民", "first_night": 0, "other_night": 0},
                {"name": "士兵", "team": "镇民", "first_night": 0, "other_night": 0},
                {"name": "小恶魔", "team": "恶魔", "first_night": 0, "other_night": 0},
            ]),
            script_record("夜晚板", [
                {"name": "洗衣妇", "team": "镇民", "first_night": 10, "other_night": 0},
                {"name": "自定义丙", "team": "镇民", "first_night": 40, "other_night": 0},
                {"name": "占卜师", "team": "镇民", "first_night": 50, "other_night": 0},
                {"name": "厨师", "team": "镇民", "first_night": 0, "other_night": 0},
                {"name": "小恶魔", "team": "恶魔", "first_night": 0, "other_night": 0},
            ]),
        ])
        library = build_library(path, catalog={}, night_book=night_book_fixture())
        by_name = {entry["name"]: entry for entry in library}
        day = [row[0] for row in by_name["白天板"]["night"]["first"]]
        night = [row[0] for row in by_name["夜晚板"]["night"]["first"]]
        self.assertEqual(day, ["自定义丙", "洗衣妇"])
        self.assertEqual(night, ["洗衣妇", "自定义丙", "占卜师"])

    @unittest.skipUnless(HAS_SCRIPTS, "缺少 data/scripts/scripts.jsonl")
    def test_real_board_keeps_its_own_custom_night_numbers(self):
        with open(os.path.join(ROOT, "data", "night_order.json"), encoding="utf-8") as fh:
            book = json.load(fh)
        library = build_library(SCRIPTS, catalog={}, night_book=book)
        entry = next(
            s for s in library
            if s["name"] == "言出法随" and any(row[0] == "巡林客" for row in s["roles"])
        )
        first = entry["night"]["first"]
        coords = {row[0]: row[1] for row in first}
        names = [row[0] for row in first]
        # 这个板子的 JSON 把巡林客放在 75、刀客 94、植物学家 95；
        # 聚合的 extra_roles 里巡林客是 4000，旧代码会把它排到最后。
        self.assertEqual(coords["巡林客"], 75)
        self.assertLess(names.index("巡林客"), names.index("刀客"))
        self.assertLess(names.index("刀客"), names.index("植物学家"))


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

    def test_night_logic_is_inlined(self):
        html = render({"meta": {}, "players": [], "steps": {"first": [], "other": []}, "tokens": {}, "jinx": []})
        self.assertNotIn("/*__NIGHT_LOGIC__*/", html)
        self.assertIn("BOTC_NIGHT", html)

    def test_player_board_uses_base_distribution_and_ability(self):
        with open(os.path.join(ROOT, "panel", "template.html"), encoding="utf-8") as fh:
            template = fh.read()
        # 玩家端配板只走「当前人数的基础配比」，不再直接发 actualDistribution()
        self.assertIn("BOTC_NIGHT.playerBoardDist(DATA.distribution", template)
        # 玩家端不提示哨兵
        self.assertIn("BOTC_NIGHT.playerBoardLegendary(state.legendary)", template)
        # 玩家与标记卡片展示角色能力
        self.assertIn('class="pability"', template)
        self.assertIn("abilityOf(p.role)", template)

    def test_dormant_roles_are_listed_but_not_highlighted(self):
        with open(os.path.join(ROOT, "panel", "template.html"), encoding="utf-8") as fh:
            template = fh.read()
        # 场上存在但本夜不行动：显示角色 + 座位号，但用 dormant/muted，不给 inplay
        self.assertIn("step.dormant ? 'dormant muted'", template)
        self.assertIn("本夜不行动", template)

    def test_day_vote_panel(self):
        with open(os.path.join(ROOT, "panel", "template.html"), encoding="utf-8") as fh:
            template = fh.read()
        for marker in (
            'id="nightMode"', 'id="dayMode"', 'id="voteCard"', 'id="voteNominateGrid"',
            'id="voteVoterGrid"', 'function renderVotePanel()', 'function voteSeatUsed(',
            'function setMode(', 'function recordVote(', 'function voteLine(',
            'function seatLabel(', 'state.day = blankDay();',
            'class="vote-seat', 'background: #3fa9f5', 'background: #8e8e8e',
        ):
            self.assertTrue(marker in template, f"缺少投票面板标记：{marker}")
        seat_css = re.search(r"\.vote-seat \{(.*?)\}", template, re.S)
        self.assertIsNotNone(seat_css, "找不到 .vote-seat 样式")
        self.assertIn("border: 0", seat_css.group(1), "投票号码不应有黑色圈")
        self.assertNotIn("#111", seat_css.group(1), "投票号码不应有黑色圈")
        # 白天投票也要进导出记录
        with open(os.path.join(ROOT, "panel", "night_logic.js"), encoding="utf-8") as fh:
            logic = fh.read()
        self.assertIn("lines.push('投票')", logic)

    def test_export_record_starts_on_game_start(self):
        with open(os.path.join(ROOT, "panel", "template.html"), encoding="utf-8") as fh:
            template = fh.read()
        with open(os.path.join(ROOT, "panel", "night_logic.js"), encoding="utf-8") as fh:
            logic = fh.read()
        checks = [
            ("function startRecord()", template),
            ("startRecord();", template),
            ("if (!state.record || !text) return;", template),
            ("BOTC_NIGHT.buildRecordText", template),
            ("'开始时间：'", logic),
            ("'-'.repeat(60)", logic),
            ("${label || '标记'}」标签", template),
            ("获得了「${text}」临时标签", template),
            ("投了死人票", template),
            ("markPlayerDead", template),
            ("处决", template),
            ("async function copyRecordText()", template),
            ("document.getElementById('export').addEventListener('click', copyRecordText);", template),
        ]
        for marker, haystack in checks:
            self.assertTrue(marker in haystack, f"缺少导出记录标记：{marker}")

    def test_pad_chips_focus_textarea_on_mobile(self):
        with open(os.path.join(ROOT, "panel", "template.html"), encoding="utf-8") as fh:
            template = fh.read()
        # 提示词不是 button，避免移动端点按后被抢焦点
        self.assertNotIn('<button class="pad-chip"', template)
        self.assertIn('class="pad-chip" role="button"', template)
        # touchend 里聚焦/插入，键盘才会在用户手势中弹出
        self.assertIn("function bindPadChip", template)
        self.assertIn("function focusPad", template)
        self.assertIn("const el = focusPad();", template)

    def test_start_sends_current_lobby_setup(self):
        with open(os.path.join(ROOT, "panel", "template.html"), encoding="utf-8") as fh:
            template = fh.read()
        self.assertIn("lobbyApi('/api/start', { ...buildLobbyPayload()", template)

    def test_storyteller_lobby_has_no_host_link_or_qr(self):
        with open(os.path.join(ROOT, "panel", "template.html"), encoding="utf-8") as fh:
            template = fh.read()
        # 说书人端不再显示自己的入口链接和玩家房间二维码
        for marker in ("lobbyHostLink", "复制我的说书人链接", "join-qr", "玩家扫码落座", "refreshJoinUrl", "copyHostLink", "joinUrl"):
            self.assertNotIn(marker, template)

    def test_script_upload_and_deploy_ui(self):
        with open(os.path.join(ROOT, "panel", "template.html"), encoding="utf-8") as fh:
            template = fh.read()
        for marker in (
            'id="uploadScriptBtn"', 'id="scriptFile"', 'id="deployBtn"',
            "function mergeUploadedScript", "function loadUploadedScripts",
            "function uploadScriptFile", "function openDeployModal", "function startDeploy",
            "/api/scripts/upload", "/api/deploy", "deploy-done", "从 GitHub 拉取最新",
        ):
            self.assertTrue(marker in template, f"缺少上传/更新按钮标记：{marker}")

    def test_docker_deployment_files(self):
        paths = [
            "Dockerfile",
            "docker-compose.yml",
            "deploy/docker/botc-update.sh",
            "deploy/docker/botc-update.service",
            "deploy/docker/botc-update.timer",
            "deploy/docker/install.sh",
        ]
        for rel in paths:
            self.assertTrue(os.path.exists(os.path.join(ROOT, rel)), f"缺少 Docker 部署文件：{rel}")
        with open(os.path.join(ROOT, "Dockerfile"), encoding="utf-8") as fh:
            dockerfile = fh.read()
        self.assertIn("EXPOSE 3008", dockerfile)
        self.assertIn("PORT=3008", dockerfile)
        with open(os.path.join(ROOT, "docker-compose.yml"), encoding="utf-8") as fh:
            compose = fh.read()
        for marker in ("127.0.0.1:3008:3008", "BOTC_DOCKER", "BOTC_TRIGGER", "update-trigger"):
            self.assertIn(marker, compose)
        with open(os.path.join(ROOT, "deploy", "docker", "botc-update.sh"), encoding="utf-8") as fh:
            script = fh.read()
        self.assertIn("docker compose up -d --build", script)
        self.assertNotIn("/opt/botc", script)
        with open(os.path.join(ROOT, "deploy", "docker", "botc-update.service"), encoding="utf-8") as fh:
            service = fh.read()
        self.assertIn("__APP_DIR__", service)
        with open(os.path.join(ROOT, "deploy", "docker", "install.sh"), encoding="utf-8") as fh:
            installer = fh.read()
        self.assertIn("sed", installer)
        self.assertIn("APP_DIR", installer)
        with open(os.path.join(ROOT, "panel", "template.html"), encoding="utf-8") as fh:
            template = fh.read()
        self.assertIn("data.docker", template)

    def test_phase_record_vote_log_and_death_choice(self):
        with open(os.path.join(ROOT, "panel", "template.html"), encoding="utf-8") as fh:
            template = fh.read()
        for marker in (
            "function recordPhase", "function chineseNumber", "function openVoteLog",
            'id="voteLogBtn"', "function openDeathChoice", "deathKindDeath", "deathKindExecuted",
            "state.deathCauses", "sections: [{ title: '第一天晚'",
        ):
            self.assertTrue(marker in template, f"缺少阶段/投票记录/死亡选项标记：{marker}")

    def test_dead_roles_are_marked_in_action_order(self):
        with open(os.path.join(ROOT, "panel", "template.html"), encoding="utf-8") as fh:
            template = fh.read()
        self.assertIn("BOTC_NIGHT.roleDead", template)
        self.assertIn('<span class="tag dead">${esc(deadCause)}</span>', template)
        self.assertIn("已死亡，无需唤醒", template)
        self.assertIn("function openDeathChoice", template)
        self.assertIn("deathKindDeath", template)
        self.assertIn("deathKindExecuted", template)
        self.assertIn("state.deathCauses", template)
        self.assertIn("被处决", template)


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
