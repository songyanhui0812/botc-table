"""设置调整解析：只认作者写在括号里的配比备注，别把能力描述误判成配比。"""

import unittest

from panel.build import _parse_setup_modifier


class SetupModifierParseTest(unittest.TestCase):
    def test_ignores_plain_ability_text(self):
        self.assertIsNone(_parse_setup_modifier("你会得知一名外来者。"))
        self.assertIsNone(_parse_setup_modifier("每个夜晚，你要选择一名玩家：他死亡。"))

    def test_parses_bracketed_outsider(self):
        self.assertEqual(_parse_setup_modifier("每局限一次，你变成恶魔。[+1外来者]"), [1, 0, 0])
        self.assertEqual(_parse_setup_modifier("……[-1外来者]"), [-1, 0, 0])
        self.assertEqual(_parse_setup_modifier("……（-1 外来者）"), [-1, 0, 0])

    def test_parses_multiple_deltas(self):
        # 外来者 -1、爪牙 +1
        self.assertEqual(_parse_setup_modifier("……[-1外来者，+1爪牙]"), [-1, 1, 0])
        # 「镇民 +1」等价于「外来者 -1」（总人数固定）
        self.assertEqual(_parse_setup_modifier("……[+1镇民]"), [-1, 0, 0])
        self.assertEqual(_parse_setup_modifier("……[-1镇民]"), [1, 0, 0])

    def test_parses_chinese_amounts(self):
        self.assertEqual(_parse_setup_modifier("……[增加一名外来者]"), [1, 0, 0])
        self.assertEqual(_parse_setup_modifier("……[减少两名外来者]"), [-2, 0, 0])


if __name__ == "__main__":
    unittest.main()
