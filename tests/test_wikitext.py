"""解析器的离线测试（不联网，纯字符串断言）。

    python -m unittest discover -s tests -v
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from crawler.wikitext import (  # noqa: E402
    extract_links,
    parse_galleries,
    parse_jinx,
    parse_night_order,
    parse_role,
    parse_role_info,
    split_sections,
    strip_markup,
)

ROLE_FIXTURE = """[[File:Imp.png|link=小恶魔|200px]]

== 背景故事 ==

''“我是恶魔，我要杀人。”''

== 角色能力 ==

'''每个夜晚*，你要选择一名玩家：他死亡。如果你以这种方式自杀，一名爪牙会变成[[小恶魔]]。'''

== 角色简介 ==

小恶魔是最基础的恶魔。

* 它是[[暗流涌动]]的默认恶魔。

== 提示与技巧 ==

多杀[[镇民]]。

== 对抗小恶魔 ==

别让他活到最后。

== 角色信息 ==

* 英文名：Imp

* 所属剧本：[[暗流涌动]]

* 角色类型：[[恶魔]]

* 角色能力类型：[[角色变化]]、[[死亡触发能力]]
"""


class TestSections(unittest.TestCase):
    def test_split_sections_keeps_order_and_bodies(self):
        lead, sections = split_sections(ROLE_FIXTURE)
        self.assertIn("File:Imp.png", lead)  # 导语是第一个标题之前的内容
        titles = [s["title"] for s in sections]
        self.assertEqual(titles[0], "背景故事")
        self.assertIn("角色能力", titles)
        self.assertIn("角色信息", titles)
        ability = next(s for s in sections if s["title"] == "角色能力")
        self.assertIn("每个夜晚*", ability["body"])

    def test_nested_headings_record_parent(self):
        text = "== A ==\n\n=== B ===\n\n正文\n"
        _, sections = split_sections(text)
        self.assertEqual(sections[1]["parent"], "A")


class TestMarkup(unittest.TestCase):
    def test_strip_markup_removes_links_and_bold(self):
        self.assertEqual(strip_markup("'''粗体'''和[[链接|显示]]"), "粗体和显示")
        self.assertEqual(strip_markup("[[小恶魔]]"), "小恶魔")

    def test_strip_markup_drops_files_and_templates(self):
        out = strip_markup("[[File:Imp.png|link=小恶魔|200px]]\n正文{{模板}}")
        self.assertNotIn("File", out)
        self.assertNotIn("模板", out)
        self.assertIn("正文", out)

    def test_strip_markup_unwraps_external_links(self):
        self.assertEqual(strip_markup("[https://example.com 外链]"), "外链")

    def test_extract_links_skips_namespaces(self):
        links = extract_links("[[小恶魔]][[File:Imp.png]][[分类:恶魔]][[占卜师|占卜]]")
        self.assertIn("小恶魔", links)
        self.assertIn("占卜师", links)
        self.assertNotIn("分类:恶魔", links)
        self.assertEqual(len([x for x in links if x.startswith("File")]), 0)


class TestRoleInfo(unittest.TestCase):
    def test_parse_role_info_multivalue(self):
        info = parse_role_info("* 角色能力类型：[[角色变化]]、[[死亡触发能力]]")
        self.assertEqual(info["角色能力类型"], ["角色变化", "死亡触发能力"])

    def test_parse_role_info_ignores_noise(self):
        info = parse_role_info("随便一行\n* 英文名：Imp")
        self.assertEqual(list(info), ["英文名"])


class TestParseRole(unittest.TestCase):
    def setUp(self):
        self.role = parse_role("小恶魔", ROLE_FIXTURE, image_url="https://x/Imp.png")

    def test_core_fields(self):
        self.assertEqual(self.role["english_name"], "Imp")
        self.assertEqual(self.role["role_type"], "恶魔")
        self.assertEqual(self.role["scripts"], ["暗流涌动"])
        self.assertEqual(self.role["ability_types"], ["角色变化", "死亡触发能力"])

    def test_ability_is_plain_text(self):
        self.assertIn("每个夜晚*", self.role["ability"])
        self.assertNotIn("'''", self.role["ability"])
        self.assertTrue(self.role["ability_raw"])  # 原文另存

    def test_counters_and_tips_split(self):
        self.assertIn("对抗:小恶魔", self.role["counters"])
        self.assertIn("general", self.role["tips"])

    def test_role_info_not_in_extra_sections(self):
        self.assertNotIn("角色信息", self.role["extra_sections"])

    def test_english_fallback_from_icon(self):
        text = "[[File:Washerwoman.png|link=洗衣妇|200px]]\n\n== 角色能力 ==\n\n'''看两个人。'''\n"
        self.assertEqual(parse_role("洗衣妇", text)["english_name"], "Washerwoman")


class TestGalleries(unittest.TestCase):
    def test_group_by_section(self):
        text = (
            "== 镇民 ==\n<gallery mode=\"nolines\">\n"
            "  File:Washerwoman.png|link=洗衣妇|[[洗衣妇]]\n"
            "  File:Chef.png|link=厨师|[[厨师]]\n</gallery>\n"
            "== 爪牙 ==\n<gallery>\n  File:Baron.png|link=男爵|[[男爵]]\n</gallery>\n"
        )
        groups = parse_galleries(text)
        self.assertEqual([g["section"] for g in groups], ["镇民", "爪牙"])
        self.assertEqual([e["link"] for e in groups[0]["entries"]], ["洗衣妇", "厨师"])
        self.assertEqual(groups[0]["entries"][0]["file"], "Washerwoman.png")


class TestJinx(unittest.TestCase):
    def test_parse_pair(self):
        text = (
            "== 相克规则列表 ==\n\n"
            "[[炼金术士]]与[[间谍]]：如果炼金术士本应获得间谍的能力，他不会拥有该能力。\n"
        )
        rules = parse_jinx(text)
        self.assertEqual(rules[0]["role_a"], "炼金术士")
        self.assertEqual(rules[0]["role_b"], "间谍")
        self.assertTrue(rules[0]["text"].startswith("如果"))

    def test_parses_extra_sections(self):
        text = (
            "== 相克规则列表 ==\n\n"
            "[[异端分子]]与[[男爵]]：互为克星的角色在同一时间里只能有其中一个角色在场。\n\n"
            "== 与华灯初上系列角色相关的相克规则 ==\n\n"
            "[[戏子]]与[[间谍]]：互为克星的角色在同一时间里只能有其中一个角色在场。\n"
        )
        rules = parse_jinx(text)
        pairs = [(r["role_a"], r["role_b"]) for r in rules if r.get("role_a")]
        self.assertIn(("戏子", "间谍"), pairs)
        self.assertEqual(len(pairs), 2)

    def test_skips_explanation_section(self):
        text = "== 相关说明 ==\n\n* 这不是角色组合。\n"
        self.assertEqual(parse_jinx(text), [])

    def test_unparsed_line_kept_with_raw(self):
        rules = parse_jinx("== 相克规则列表 ==\n\n一句没法配对的话。\n")
        self.assertIsNone(rules[0]["role_a"])
        self.assertIn("raw", rules[0])


class TestNightOrder(unittest.TestCase):
    def test_parse_entries_with_note(self):
        text = (
            "== 首个夜晚 ==\n\n"
            "[[File:Dusk.png|link=夜晚行动顺序一览|50px]]\t'''黄昏'''：检查所有玩家。\n\n"
            "[[File:Imp.png|link=小恶魔|50px]] \t'''小恶魔'''：选择一名玩家。（调整理由：测试用。）\n"
        )
        entries = parse_night_order(text)
        self.assertEqual([e["name"] for e in entries], ["黄昏", "小恶魔"])
        self.assertEqual(entries[0]["phase"], "首个夜晚")
        self.assertEqual(entries[1]["page"], "小恶魔")
        self.assertEqual(entries[1]["note"], "测试用。")
        self.assertNotIn("调整理由", entries[1]["action"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
