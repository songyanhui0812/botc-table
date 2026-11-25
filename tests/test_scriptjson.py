"""剧本 JSON 导入器测试：阵营映射、id 回填、相克卡分离、合集识别、去重。"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scriptjson.importer import (  # noqa: E402
    collect_defs,
    import_dir,
    iter_raw,
    normalize_team,
    parse_script,
)

FULL = [
    {"id": "_meta", "name": "测试剧本", "author": "某人"},
    {"id": "washerwoman", "name": "洗衣妇", "team": "townsfolk", "ability": "看两个人", "name_eng": "Washerwoman"},
    {"id": "imp", "name": "小恶魔", "team": "demon", "ability": "杀人", "name_eng": "Imp"},
    {"id": "bishop", "name": "主教", "team": "traveller", "ability": "提名"},
    {"id": "jinx_a&b", "name": "炼金术士&间谍", "ability": "相克说明"},
]

ID_ONLY = [
    {"id": "_meta", "name": "只有 id 的剧本"},
    {"id": "washerwoman"},
    {"id": "imp"},
]

BIG = [{"id": "_meta", "name": "角色合集"}] + [
    {"id": f"role{i}", "name": f"角色{i}", "team": "townsfolk"} for i in range(45)
]


def write(root: str, name: str, data) -> str:
    path = os.path.join(root, name)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    return path


class TestTeam(unittest.TestCase):
    def test_mapping(self):
        self.assertEqual(normalize_team("townsfolk"), "镇民")
        self.assertEqual(normalize_team("Demon"), "恶魔")
        self.assertEqual(normalize_team("traveller"), "旅行者")
        self.assertEqual(normalize_team("nonsense"), "未知")


class TestParseScript(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = write(self.tmp, "full.json", FULL)
        self.script = parse_script(self.path, FULL)

    def test_meta(self):
        self.assertEqual(self.script["name"], "测试剧本")
        self.assertEqual(self.script["author"], "某人")

    def test_counts_and_kind(self):
        self.assertEqual(self.script["counts"]["镇民"], 1)
        self.assertEqual(self.script["counts"]["恶魔"], 1)
        self.assertEqual(self.script["game_size"], 2)
        self.assertEqual(self.script["kind"], "script")

    def test_jinx_separated(self):
        self.assertEqual(self.script["jinxes"][0]["pair"], "炼金术士&间谍")
        self.assertNotIn("炼金术士&间谍", [r["name"] for r in self.script["roles"]])

    def test_collection(self):
        script = parse_script(write(self.tmp, "big.json", BIG), BIG)
        self.assertEqual(script["kind"], "collection")


class TestBackfill(unittest.TestCase):
    def test_id_only_resolved_from_dict(self):
        tmp = tempfile.mkdtemp()
        write(tmp, "a_full.json", FULL)
        write(tmp, "b_ids.json", ID_ONLY)
        raws = iter_raw(tmp)
        defs = collect_defs(raws)
        ids_raw = dict(raws) and [d for p, d in raws if p.endswith("b_ids.json")][0]
        script = parse_script("b_ids.json", ids_raw, defs)
        self.assertEqual({r["name"] for r in script["roles"]}, {"洗衣妇", "小恶魔"})
        self.assertEqual(script["filled_from_dict"], 2)

    def test_import_dir_dedupes(self):
        tmp = tempfile.mkdtemp()
        write(tmp, "a.json", FULL)
        write(tmp, "a_copy.json", FULL)
        result = import_dir(tmp, roles_path=os.path.join(tmp, "no-wiki.jsonl"))
        self.assertEqual(result["stats"]["scripts_total"], 1)
        self.assertEqual(result["stats"]["duplicates"], 1)
        self.assertEqual(result["stats"]["jinx_cards"], 1)


class TestWikiMatching(unittest.TestCase):
    def test_extra_roles_split(self):
        tmp = tempfile.mkdtemp()
        write(tmp, "s.json", FULL)
        wiki = os.path.join(tmp, "roles.jsonl")
        with open(wiki, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"name": "洗衣妇", "english_name": "Washerwoman"}, ensure_ascii=False) + "\n")
        result = import_dir(tmp, roles_path=wiki)
        names = {r["name"] for r in result["extra_roles"]}
        self.assertIn("小恶魔", names)
        self.assertNotIn("洗衣妇", names)


if __name__ == "__main__":
    unittest.main(verbosity=2)
