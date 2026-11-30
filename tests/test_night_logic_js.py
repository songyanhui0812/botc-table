"""运行 panel/night_logic.js 的 Node 断言套件。

面板逻辑是浏览器里的 JS，但夜晚顺序 / 玩家配板这两块可以做成纯函数。
Node 存在时跑 tests/night_logic.test.js，确保「首夜不行动不高亮」「配板只按原始人数」
这些前端行为不会回归。
"""

import os
import shutil
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUITE = os.path.join(ROOT, "tests", "night_logic.test.js")


class TestNightLogicJs(unittest.TestCase):
    def test_node_suite(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("没有 node，跳过前端纯逻辑测试")
        result = subprocess.run(
            [node, SUITE],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(
            result.returncode,
            0,
            f"night_logic.test.js 失败\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}",
        )
        self.assertIn("all assertions passed", result.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
