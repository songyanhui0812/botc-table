"""RAG 切块 / BM25 / 过滤检索的测试。

不依赖真实数据：用几行 fixture 造一个小索引，验证切块规则和过滤语义。
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rag.bm25 import BM25, tokenize  # noqa: E402
from rag.chunker import chunks_from_role, split_text  # noqa: E402
from rag.store import RagStore  # noqa: E402

ROLE = {
    "name": "占卜师",
    "english_name": "Fortune Teller",
    "role_type": "镇民",
    "ability_types": ["获取信息", "持续检测型能力"],
    "scripts": ["暗流涌动"],
    "ability": "每个夜晚，你要选择两名玩家：你会得知其中是否有恶魔。",
    "overview": "占卜师能每晚检查两名玩家，但说书人会放置一个“干扰项”。",
    "examples": "占卜师检查了士兵和间谍，说书人点头。",
    "how_to_run": "为占卜师放置干扰项标记。",
    "tokens": "干扰项",
    "tips": {"good": "尽早确认干扰项是谁。", "evil": "伪装成占卜师很安全。"},
    "counters": {"对抗:占卜师": "别把恶魔和干扰项放在一起。"},
    "background": "“我能看穿你的灵魂。”",
    "jinx": [{"with": "间谍", "text": "间谍在占卜师眼中永远是善良的。"}],
    "url": "https://example.invalid/占卜师",
}

DUP_ROLE = {
    **ROLE,
    "name": "间谍",
    "english_name": "Spy",
    "role_type": "爪牙",
    "ability_types": ["获取信息"],
    "ability": "每个夜晚，你可以查看魔典。",
    "overview": "间谍每晚都能看到魔典，因此知道所有人的角色。",
    "tokens": "",
}


class TestSplit(unittest.TestCase):
    def test_short_text_is_single_chunk(self):
        self.assertEqual(split_text("短文本"), ["短文本"])

    def test_long_text_respects_budget(self):
        text = "\n\n".join("这是一段用于测试的中文内容。" * 10 for _ in range(5))
        pieces = split_text(text, max_chars=200, overlap=20)
        self.assertGreater(len(pieces), 1)
        self.assertTrue(all(len(p) <= 200 for p in pieces))

    def test_empty_returns_nothing(self):
        self.assertEqual(split_text("   "), [])


class TestChunker(unittest.TestCase):
    def test_role_chunks_have_expected_kinds(self):
        chunks = chunks_from_role(ROLE, max_chars=400)
        kinds = {c["meta"]["kind"] for c in chunks}
        for expected in ("card", "overview", "tips_good", "tips_evil", "counters", "jinx", "ability"):
            self.assertIn(expected, kinds)

    def test_metadata_supports_filtering(self):
        chunks = chunks_from_role(ROLE, max_chars=400)
        meta = chunks[0]["meta"]
        self.assertEqual(meta["role_type"], "镇民")
        self.assertIn("获取信息", meta["ability_types"])
        self.assertIn("暗流涌动", meta["scripts"])
        self.assertEqual(meta["name"], "占卜师")

    def test_card_chunk_mentions_name_type_and_ability(self):
        card = next(c for c in chunks_from_role(ROLE) if c["meta"]["kind"] == "card")
        self.assertIn("占卜师", card["text"])
        self.assertIn("镇民", card["text"])
        self.assertIn("两名玩家", card["text"])

    def test_ids_are_stable(self):
        first = [c["id"] for c in chunks_from_role(ROLE)]
        second = [c["id"] for c in chunks_from_role(ROLE)]
        self.assertEqual(first, second)


class TestTokenize(unittest.TestCase):
    def test_chinese_bigrams(self):
        self.assertEqual(tokenize("占卜师"), ["占卜", "卜师"])

    def test_latin_words(self):
        self.assertIn("fortune", tokenize("Fortune Teller"))

    def test_mixed(self):
        tokens = tokenize("Imp 小恶魔")
        self.assertIn("imp", tokens)
        self.assertIn("小恶", tokens)


class TestBM25(unittest.TestCase):
    def setUp(self):
        self.docs = ["占卜师检查恶魔", "士兵不会死", "恶魔在夜晚杀人"]
        self.index = BM25([tokenize(d) for d in self.docs])

    def test_ranks_relevant_doc_first(self):
        hits = self.index.search("恶魔", top_k=3)
        self.assertIn(0, [d for d, _ in hits])
        self.assertNotIn(1, [d for d, _ in hits])

    def test_allowed_filter(self):
        hits = self.index.search("恶魔", top_k=3, allowed={1})
        self.assertEqual(hits, [])

    def test_roundtrip_serialisation(self):
        restored = BM25.from_dict(json.loads(json.dumps(self.index.to_dict())))
        self.assertEqual(
            [d for d, _ in restored.search("夜晚", 3)],
            [d for d, _ in self.index.search("夜晚", 3)],
        )


class TestRagStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.roles_path = os.path.join(self.tmp, "roles.jsonl")
        with open(self.roles_path, "w", encoding="utf-8") as fh:
            for role in (ROLE, DUP_ROLE):
                fh.write(json.dumps(role, ensure_ascii=False) + "\n")
        self.store = RagStore.build(
            out_dir=os.path.join(self.tmp, "rag"),
            roles_path=self.roles_path,
            pages_path=os.path.join(self.tmp, "missing.jsonl"),
            max_chars=400,
            embedder="none",  # 这个文件测 BM25 语义；向量在 test_vector.py
        )

    def test_search_finds_role(self):
        hits = self.store.search("每个夜晚检查两名玩家")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["meta"]["name"], "占卜师")

    def test_filter_by_role_type(self):
        hits = self.store.search("夜里能看东西", role_type="爪牙")
        self.assertTrue(hits)
        self.assertTrue(all(h["meta"]["role_type"] == "爪牙" for h in hits))

    def test_filter_by_ability_type(self):
        hits = self.store.search("干扰项", ability_type="持续检测型能力")
        self.assertTrue(hits)
        self.assertTrue(all("持续检测型能力" in h["meta"]["ability_types"] for h in hits))

    def test_filter_by_kind(self):
        hits = self.store.search("伪装", kind="tips_evil")
        self.assertTrue(hits)
        self.assertTrue(all(h["meta"]["kind"] == "tips_evil" for h in hits))

    def test_empty_filter_result(self):
        self.assertEqual(self.store.search("占卜师", name="不存在的角色"), [])

    def test_dedupe_limits_same_role(self):
        hits = self.store.search("占卜师 恶魔 干扰项", top_k=10, dedupe=True)
        counts = {}
        for hit in hits:
            counts[hit["meta"]["name"]] = counts.get(hit["meta"]["name"], 0) + 1
        self.assertTrue(all(v == 1 for v in counts.values()))

    def test_persisted_and_reloadable(self):
        again = RagStore.load(os.path.join(self.tmp, "rag"))
        self.assertEqual(again.stats()["chunks"], self.store.stats()["chunks"])
        self.assertTrue(again.search("占卜师"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
