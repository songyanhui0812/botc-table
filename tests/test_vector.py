"""向量层测试：哈希嵌入、量化、BM25+向量融合、持久化。"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rag.bm25 import tokenize  # noqa: E402
from rag.embed import HashingEmbedder, cosine_int8, get_embedder, quantize  # noqa: E402
from rag.store import RagStore  # noqa: E402

ROLE_A = {
    "name": "占卜师",
    "role_type": "镇民",
    "ability_types": ["获取信息"],
    "scripts": ["暗流涌动"],
    "ability": "每个夜晚，你要选择两名玩家：你会得知其中是否有恶魔。",
    "overview": "占卜师能每晚检查两名玩家，但会有一个干扰项。",
    "url": "https://example.invalid/a",
}
ROLE_B = {
    "name": "间谍",
    "role_type": "爪牙",
    "ability_types": ["获取信息"],
    "scripts": ["暗流涌动"],
    "ability": "每个夜晚，你可以查看魔典。",
    "overview": "间谍知道所有人的角色。",
    "url": "https://example.invalid/b",
}


class TestHashingEmbedder(unittest.TestCase):
    def setUp(self):
        self.emb = HashingEmbedder(dim=64)

    def test_dim_and_norm(self):
        vector = self.emb.encode_one("占卜师会查看两名玩家")
        self.assertEqual(len(vector), 64)
        norm = sum(v * v for v in vector) ** 0.5
        self.assertAlmostEqual(norm, 1.0, places=6)

    def test_deterministic(self):
        self.assertEqual(self.emb.encode_one("间谍"), self.emb.encode_one("间谍"))

    def test_similar_texts_are_closer(self):
        a = self.emb.encode_one("查看魔典，间谍能看到所有角色")
        b = self.emb.encode_one("间谍每个夜晚查看魔典")
        c = self.emb.encode_one("士兵不会在夜晚被恶魔杀死")
        self.assertGreater(cosine_int8(quantize(a), quantize(b)), cosine_int8(quantize(a), quantize(c)))

    def test_bad_dim_rejected(self):
        with self.assertRaises(ValueError):
            HashingEmbedder(dim=4)


class TestQuantize(unittest.TestCase):
    def test_range(self):
        raw = quantize([1.0, -1.0, 0.0, 0.5])
        self.assertEqual(list(raw), [127, -127, 0, 64])

    def test_cosine_identity(self):
        vector = HashingEmbedder(dim=32).encode_one("测试文本")
        q = quantize(vector)
        self.assertGreater(cosine_int8(q, q), 0.99)


class TestGetEmbedder(unittest.TestCase):
    def test_none(self):
        self.assertIsNone(get_embedder("none"))

    def test_hash(self):
        self.assertEqual(get_embedder("hash", dim=32).dim, 32)

    def test_unknown(self):
        with self.assertRaises(ValueError):
            get_embedder("xxxx")


class TestVectorStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.roles = os.path.join(self.tmp, "roles.jsonl")
        with open(self.roles, "w", encoding="utf-8") as fh:
            for role in (ROLE_A, ROLE_B):
                fh.write(json.dumps(role, ensure_ascii=False) + "\n")
        self.dir = os.path.join(self.tmp, "rag")
        self.store = RagStore.build(
            out_dir=self.dir,
            roles_path=self.roles,
            pages_path=os.path.join(self.tmp, "missing.jsonl"),
            embedder="hash",
            dim=64,
        )

    def test_vectors_written(self):
        self.assertTrue(os.path.exists(os.path.join(self.dir, "vectors.bin")))
        self.assertTrue(os.path.exists(os.path.join(self.dir, "vectors.meta.json")))
        self.assertEqual(len(self.store.vectors), len(self.store.chunks))

    def test_default_mode_is_hybrid(self):
        self.assertEqual(self.store.default_mode, "hybrid")

    def test_vector_search(self):
        hits = self.store.search("间谍查看魔典", top_k=2, mode="vector")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["meta"]["name"], "间谍")

    def test_hybrid_search(self):
        hits = self.store.search("占卜师的干扰项", top_k=2, mode="hybrid")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["meta"]["name"], "占卜师")

    def test_filter_applies_to_vector_mode(self):
        hits = self.store.search("查看魔典", top_k=3, mode="vector", role_type="爪牙")
        self.assertTrue(hits)
        self.assertTrue(all(h["meta"]["role_type"] == "爪牙" for h in hits))

    def test_reload_keeps_vectors(self):
        again = RagStore.load(self.dir)
        self.assertIsNotNone(again.vectors)
        self.assertEqual(len(again.vectors), len(self.store.vectors))
        self.assertEqual(again.search("魔典", mode="vector")[0]["meta"]["name"], "间谍")

    def test_no_embedder_build(self):
        plain = RagStore.build(
            out_dir=os.path.join(self.tmp, "plain"),
            roles_path=self.roles,
            pages_path=os.path.join(self.tmp, "missing.jsonl"),
            embedder="none",
        )
        self.assertIsNone(plain.vectors)
        self.assertEqual(plain.default_mode, "bm25")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "plain", "vectors.bin")))

    def test_stats_expose_embedder(self):
        stats = self.store.stats()
        self.assertEqual(stats["vectors"], len(self.store.chunks))
        self.assertEqual(stats["dim"], 64)
        self.assertTrue(stats["embedder"].startswith("hash"))


class TestTokenizeForVectors(unittest.TestCase):
    def test_unigram_run_kept(self):
        self.assertIn("魔", tokenize("魔"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
