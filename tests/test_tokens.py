"""提示标记解析测试：真实数据里的几种写法都要能处理。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine.tokens import collect, parse_tokens  # noqa: E402

IMP = """死亡

放置时机：在小恶魔夜晚行动并选择了玩家后放置。

放置条件：选择的玩家当前存活，且未醉酒中毒。

移除时机：在黎明时宣布死亡玩家后。"""

BISHOP = """提名善良方&提名邪恶方

放置时机：在黎明时。

放置条件：根据主教的阵营，放置对应的标记。

移除时机：提名阶段。"""

TWO_TOKENS = """镇民

放置时机：在为首个夜晚做准备时放置。

放置条件：放在一个镇民角色标记旁。

（这里是一段建议：不要提前移除，留到最后一天。）

错误

放置时机：在为首个夜晚做准备时放置。

放置条件：放在任意一个其他角色标记旁。"""


class TestParseTokens(unittest.TestCase):
    def test_single_token(self):
        tokens = parse_tokens(IMP)
        self.assertEqual(len(tokens), 1)
        self.assertEqual(tokens[0]["names"], ["死亡"])
        self.assertIn("选择了玩家", tokens[0]["place_when"])
        self.assertTrue(tokens[0]["remove_when"])

    def test_multiple_names_in_one_token(self):
        tokens = parse_tokens(BISHOP)
        self.assertEqual(tokens[0]["names"], ["提名善良方", "提名邪恶方"])

    def test_multiple_token_groups(self):
        tokens = parse_tokens(TWO_TOKENS)
        self.assertEqual([t["names"][0] for t in tokens], ["镇民", "错误"])

    def test_prose_is_not_a_token_name(self):
        tokens = parse_tokens(TWO_TOKENS)
        for token in tokens:
            self.assertTrue(all(len(name) <= 16 for name in token["names"]), token["names"])
            self.assertFalse(any("建议" in name for name in token["names"]))

    def test_placeholder_dropped(self):
        self.assertEqual(parse_tokens("无"), [])
        self.assertEqual(parse_tokens(""), [])
        self.assertEqual(parse_tokens(None), [])

    def test_names_without_timing_dropped(self):
        self.assertEqual(parse_tokens("随便一段话\n\n没有时机的碎片"), [])

    def test_bullet_prefix(self):
        tokens = parse_tokens("* 死亡\n\n放置时机：黎明。")
        self.assertEqual(tokens[0]["names"], ["死亡"])


class TestCollect(unittest.TestCase):
    def test_collect_from_records(self):
        roles = [
            {"name": "甲", "tokens": IMP},
            {"name": "乙", "tokens": "无"},
            {"name": "丙", "tokens": ""},
        ]
        data = collect(roles)
        self.assertIn("甲", data)
        self.assertNotIn("乙", data)
        self.assertNotIn("丙", data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
