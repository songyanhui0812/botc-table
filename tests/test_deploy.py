"""服务器「更新服务器」：只测试本地计划与平台保护，不触发 git fetch/重启。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from deploy import update  # noqa: E402


class TestServerUpdate(unittest.TestCase):
    def test_version_shape(self):
        self.assertRegex(update.read_version(), r"^\d+\.\d+\.\d+$")

    def test_is_git_repo(self):
        self.assertTrue(update.is_git_repo())

    def test_plan(self):
        info = update.plan()
        self.assertTrue(info["head"])
        self.assertIn("changed", info)
        self.assertIsInstance(info["changed"], bool)
        self.assertRegex(info["version"], r"^\d+\.\d+\.\d+$")

    @unittest.skipUnless(os.name == "nt", "Windows 上验证平台保护")
    def test_windows_refuses_server_update(self):
        with self.assertRaises(update.DeployError):
            update.server_update()


if __name__ == "__main__":
    unittest.main(verbosity=2)
