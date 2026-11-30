"""更新服务器：只测试计划/版本/日志，不触发真实 SSH、git push 或 GitHub API。"""

import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from deploy import update  # noqa: E402


class TestDeployHelpers(unittest.TestCase):
    def test_next_version_looks_like_semver(self):
        version = update.next_version()
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        self.assertNotEqual(version, "0.0.0")

    def test_write_version_and_changelog_entry(self):
        old_version, old_changelog = update.VERSION_FILE, update.CHANGELOG_FILE
        tmp = tempfile.mkdtemp()
        try:
            update.VERSION_FILE = os.path.join(tmp, "VERSION")
            update.CHANGELOG_FILE = os.path.join(tmp, "CHANGELOG.md")
            update.write_version("9.9.9")
            with open(update.VERSION_FILE, encoding="utf-8") as fh:
                self.assertEqual(fh.read().strip(), "9.9.9")
            with open(update.CHANGELOG_FILE, "w", encoding="utf-8") as fh:
                fh.write("# 更新日志\n\n说明\n\n---\n\n## v9.9.8\n\n旧内容\n")
            update.update_changelog("9.9.9", "测试更新内容")
            with open(update.CHANGELOG_FILE, encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("## v9.9.9", text)
            self.assertIn("测试更新内容", text)
            self.assertLess(text.index("## v9.9.9"), text.index("## v9.9.8"))
        finally:
            update.VERSION_FILE, update.CHANGELOG_FILE = old_version, old_changelog

    def test_plan_does_not_deploy(self):
        info = update.plan()
        self.assertEqual(info["head"], update.current_head())
        self.assertIn(info["mode"], ("增量", "全量（首次）"))
        self.assertRegex(info["version"], r"^\d+\.\d+\.\d+$")
        self.assertIsInstance(info["added"], list)
        self.assertIsInstance(info["removed"], list)


if __name__ == "__main__":
    unittest.main(verbosity=2)
