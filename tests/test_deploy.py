"""服务器「更新服务器」：只测试本地计划与平台保护，不触发 git fetch/重启。"""

import os
import shutil
import sys
import tempfile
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

    def test_docker_mode_writes_trigger(self):
        old_docker = os.environ.get("BOTC_DOCKER")
        old_trigger = os.environ.get("BOTC_TRIGGER")
        tmp = tempfile.mkdtemp()
        trigger = os.path.join(tmp, "update")
        try:
            os.environ["BOTC_DOCKER"] = "1"
            os.environ["BOTC_TRIGGER"] = trigger
            result = update.server_update()
            self.assertTrue(result["docker"])
            self.assertTrue(os.path.exists(trigger))
            self.assertGreater(os.path.getsize(trigger), 0)
        finally:
            if old_docker is None:
                os.environ.pop("BOTC_DOCKER", None)
            else:
                os.environ["BOTC_DOCKER"] = old_docker
            if old_trigger is None:
                os.environ.pop("BOTC_TRIGGER", None)
            else:
                os.environ["BOTC_TRIGGER"] = old_trigger
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
