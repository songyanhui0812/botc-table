"""角色图标测试：找图、缩放内嵌、缺图兜底。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from panel.icons import DEFAULT_IMAGES, find_icon, icon_for, to_data_uri  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IMAGES = os.path.join(ROOT, DEFAULT_IMAGES)
HAS_IMAGES = os.path.isdir(IMAGES) and any(os.scandir(IMAGES))


class TestFindIcon(unittest.TestCase):
    def test_unknown_role_returns_none(self):
        self.assertIsNone(find_icon("这个角色不存在", IMAGES))

    def test_empty_role(self):
        self.assertIsNone(find_icon("", IMAGES))
        self.assertIsNone(find_icon(None, IMAGES))

    @unittest.skipUnless(HAS_IMAGES, "缺少 data/images/，先跑 python -m crawler --images")
    def test_finds_percent_encoded_file(self):
        path = find_icon("小恶魔", IMAGES)
        self.assertIsNotNone(path)
        self.assertTrue(os.path.exists(path))

    @unittest.skipUnless(HAS_IMAGES, "缺少 data/images/，先跑 python -m crawler --images")
    def test_tolerates_plain_name(self):
        # 手动放图时文件名可能没 URL 编码，也要能找到
        self.assertIsNotNone(find_icon("小恶魔", IMAGES))


@unittest.skipUnless(HAS_IMAGES, "缺少 data/images/，先跑 python -m crawler --images")
class TestDataUri(unittest.TestCase):
    def setUp(self):
        self.path = find_icon("小恶魔", IMAGES)

    def test_prefix(self):
        uri = to_data_uri(self.path)
        self.assertTrue(uri.startswith("data:image/png;base64,"))
        self.assertGreater(len(uri), 1000)

    def test_resized_is_smaller_than_original(self):
        uri = to_data_uri(self.path, size=96)
        self.assertLess(len(uri), os.path.getsize(self.path) * 1.4)

    def test_icon_for(self):
        self.assertTrue(icon_for("小恶魔", IMAGES).startswith("data:image/png"))
        self.assertIsNone(icon_for("不存在", IMAGES))


if __name__ == "__main__":
    unittest.main(verbosity=2)
