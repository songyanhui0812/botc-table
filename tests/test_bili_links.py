"""B 站链接对齐测试：剧名归一化、取最早期、挂到剧本上。"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scriptjson.bili_links import attach, build_links, normalize_name  # noqa: E402


class TestNormalize(unittest.TestCase):
    def test_strips_book_marks_and_spaces(self):
        self.assertEqual(normalize_name("《幼儿园》"), "幼儿园")
        self.assertEqual(normalize_name("  九转千层 "), "九转千层")

    def test_strips_version_suffix(self):
        self.assertEqual(normalize_name("嗷呜风暴 v4.3.0"), normalize_name("嗷呜风暴"))
        self.assertEqual(normalize_name("昆山走阴7.5.1"), normalize_name("昆山走阴"))

    def test_keeps_meaningful_chars(self):
        self.assertNotEqual(normalize_name("红苹果派"), normalize_name("青苹果派"))


class TestBuildLinks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "catalog.jsonl")
        rows = [
            {"cv": 1, "issue": 100, "script_name": "幼儿园", "url": "https://www.bilibili.com/read/cv1/"},
            {"cv": 2, "issue": 120, "script_name": "幼儿园", "url": "https://www.bilibili.com/read/cv2/"},
            {"cv": 3, "issue": 7, "script_name": "无期", "url": "https://www.bilibili.com/read/cv3/"},
            {"cv": 4, "issue": None, "script_name": "没期号的", "url": "x"},
        ]
        with open(self.path, "w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    def test_keeps_earliest_issue(self):
        links = build_links(self.path)
        self.assertEqual(links[normalize_name("幼儿园")]["issue"], 100)

    def test_skips_rows_without_issue(self):
        links = build_links(self.path)
        self.assertNotIn(normalize_name("没期号的"), links)

    def test_attach(self):
        links = build_links(self.path)
        scripts = [{"name": "《幼儿园》"}, {"name": "对不上的"}]
        hits = attach(scripts, links)
        self.assertEqual(hits, 1)
        self.assertEqual(scripts[0]["issue"], 100)
        self.assertIn("bilibili.com", scripts[0]["url"])
        self.assertNotIn("issue", scripts[1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
