"""RAG 索引的构建、持久化与查询（BM25 / 向量 / 混合）。

产物（默认 ``data/rag/``）：

* ``chunks.jsonl``    —— 每行 ``{id, text, meta}``，就是最终塞进上下文的块
* ``index.json``      —— BM25 倒排索引 + 文档长度
* ``vectors.bin``     —— int8 量化向量（可选，``--embedder none`` 时不生成）
* ``vectors.meta.json``—— 维度 / 数量 / 用了哪个向量后端
* ``manifest.json``   —— 块数、来源、构建参数，方便回溯是哪一版数据建的索引

检索三种模式
------------
* ``bm25``：词面匹配，精确、快
* ``vector``：余弦相似度，能容忍措辞变化（取决于后端质量）
* ``hybrid``：两路召回用 RRF 融合，默认（有向量时）
"""

from __future__ import annotations

import json
import os
import time
from array import array
from collections import Counter

from .bm25 import BM25, tokenize
from .chunker import build_chunks
from .embed import (
    DEFAULT_DIM,
    HashingEmbedder,
    cosine_int8,
    get_embedder,
    quantize,
)

DEFAULT_DIR = "data/rag"
RRF_K = 60


class RagStore:
    def __init__(self, chunks: list[dict], index: BM25, vectors=None, embedder=None) -> None:
        self.chunks = chunks
        self.index = index
        self.vectors = vectors  # list[array('b')] 或 None
        self.embedder = embedder
        self.default_mode = "hybrid" if vectors else "bm25"
        self._by_kind = Counter(chunk["meta"].get("kind") for chunk in chunks)
        self._by_type = Counter(chunk["meta"].get("role_type") for chunk in chunks)

    # ------------------------------------------------------------- 构建
    @classmethod
    def build(
        cls,
        out_dir: str = DEFAULT_DIR,
        roles_path: str = "data/roles.jsonl",
        pages_path: str = "data/pages.jsonl",
        max_chars: int = 700,
        overlap: int = 80,
        include_pages: bool = True,
        embedder: str = "hash",
        dim: int = DEFAULT_DIM,
        **embedder_kwargs,
    ) -> "RagStore":
        chunks = build_chunks(roles_path, pages_path, max_chars, overlap, include_pages)
        if not chunks:
            raise RuntimeError("没有切出任何块，检查 data/roles.jsonl 是否存在")
        index = BM25([tokenize(chunk["text"]) for chunk in chunks])

        emb = get_embedder(embedder, dim=dim, **embedder_kwargs)
        vectors = None
        if emb is not None:
            raw_vectors = emb.encode([chunk["text"] for chunk in chunks])
            dim = len(raw_vectors[0])
            vectors = [quantize(vector) for vector in raw_vectors]

        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, "chunks.jsonl"), "w", encoding="utf-8") as fh:
            for chunk in chunks:
                fh.write(json.dumps(chunk, ensure_ascii=False) + "\n")
        with open(os.path.join(out_dir, "index.json"), "w", encoding="utf-8") as fh:
            json.dump(index.to_dict(), fh, ensure_ascii=False)

        if vectors is not None:
            with open(os.path.join(out_dir, "vectors.bin"), "wb") as fh:
                for vector in vectors:
                    fh.write(vector.tobytes())
            with open(os.path.join(out_dir, "vectors.meta.json"), "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "dim": dim,
                        "count": len(vectors),
                        "embedder": getattr(emb, "name", embedder),
                        "backend": embedder,
                        "dtype": "int8",
                    },
                    fh,
                    ensure_ascii=False,
                    indent=2,
                )

        manifest = {
            "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "chunks": len(chunks),
            "roles": len({c["meta"].get("name") for c in chunks if c["meta"].get("source") == "roles"}),
            "pages": len({c["meta"].get("title") for c in chunks if c["meta"].get("source") == "pages"}),
            "kinds": dict(Counter(c["meta"].get("kind") for c in chunks)),
            "role_types": dict(Counter(c["meta"].get("role_type") for c in chunks if c["meta"].get("role_type"))),
            "max_chars": max_chars,
            "overlap": overlap,
            "avg_len": round(sum(len(c["text"]) for c in chunks) / len(chunks), 1),
            "embedder": getattr(emb, "name", "none" if emb is None else embedder),
            "vectors": 0 if vectors is None else len(vectors),
            "dim": 0 if vectors is None else dim,
            "sources": {"roles": roles_path, "pages": pages_path},
        }
        with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, ensure_ascii=False, indent=2)

        return cls(chunks, index, vectors, emb)

    @classmethod
    def load(cls, out_dir: str = DEFAULT_DIR) -> "RagStore":
        chunks_path = os.path.join(out_dir, "chunks.jsonl")
        index_path = os.path.join(out_dir, "index.json")
        if not (os.path.exists(chunks_path) and os.path.exists(index_path)):
            raise FileNotFoundError(f"{out_dir} 里没有索引，先跑：python -m rag build")
        with open(chunks_path, "r", encoding="utf-8") as fh:
            chunks = [json.loads(line) for line in fh if line.strip()]
        with open(index_path, "r", encoding="utf-8") as fh:
            index = BM25.from_dict(json.load(fh))

        vectors = None
        embedder = None
        meta_path = os.path.join(out_dir, "vectors.meta.json")
        bin_path = os.path.join(out_dir, "vectors.bin")
        if os.path.exists(meta_path) and os.path.exists(bin_path):
            with open(meta_path, "r", encoding="utf-8") as fh:
                meta = json.load(fh)
            dim = int(meta["dim"])
            count = int(meta["count"])
            with open(bin_path, "rb") as fh:
                blob = fh.read()
            if len(blob) != dim * count:
                raise RuntimeError("vectors.bin 与 meta 不一致，重建索引：python -m rag build")
            vectors = [array("b", blob[i * dim : (i + 1) * dim]) for i in range(count)]
            backend = meta.get("backend", "hash")
            try:
                embedder = get_embedder(backend, dim=dim)
            except Exception:
                # 后端不可用（比如没配 API key）时退化为纯 BM25，而不是整个索引打不开
                vectors, embedder = None, None
        return cls(chunks, index, vectors, embedder)

    # ------------------------------------------------------------- 过滤
    def _allowed(
        self,
        role_type: str | None = None,
        ability_type: str | None = None,
        script: str | None = None,
        kind: str | None = None,
        name: str | None = None,
        source: str | None = None,
        roles_only: bool = False,
    ) -> set[int] | None:
        if not any([role_type, ability_type, script, kind, name, source, roles_only]):
            return None
        allowed: set[int] = set()
        for i, chunk in enumerate(self.chunks):
            meta = chunk["meta"]
            if roles_only and meta.get("source") != "roles":
                continue
            if source and meta.get("source") != source:
                continue
            if role_type and meta.get("role_type") != role_type:
                continue
            if ability_type and ability_type not in (meta.get("ability_types") or []):
                continue
            if script and script not in (meta.get("scripts") or []):
                continue
            if kind and meta.get("kind") != kind:
                continue
            if name and meta.get("name") != name:
                continue
            allowed.add(i)
        return allowed

    # ------------------------------------------------------------- 召回
    def _vector_search(self, query: str, top_k: int, allowed: set[int] | None) -> list[tuple[int, float]]:
        if not self.vectors or self.embedder is None:
            return []
        q = quantize(self.embedder.encode_one(query))
        scored = []
        for doc_id, vector in enumerate(self.vectors):
            if allowed is not None and doc_id not in allowed:
                continue
            scored.append((doc_id, cosine_int8(q, vector)))
        scored.sort(key=lambda kv: kv[1], reverse=True)
        return scored[:top_k]

    @staticmethod
    def _rrf(rank_lists: list[list[tuple[int, float]]]) -> dict[int, float]:
        """Reciprocal Rank Fusion：只看名次，不用操心两路分数量纲不同。"""
        fused: dict[int, float] = {}
        for ranking in rank_lists:
            for rank, (doc_id, _) in enumerate(ranking, start=1):
                fused[doc_id] = fused.get(doc_id, 0.0) + 1.0 / (RRF_K + rank)
        return fused

    # ------------------------------------------------------------- 查询
    def search(self, query: str, top_k: int = 5, mode: str | None = None, **filters) -> list[dict]:
        """检索并返回带分数的块。

        filters 支持：``role_type`` / ``ability_type`` / ``script`` / ``kind`` /
        ``name`` / ``source`` / ``roles_only``；``dedupe`` 控制同一角色最多留几块
        （默认 1，``False`` 表示不去重）。
        """
        dedupe = filters.pop("dedupe", 1)
        allowed = self._allowed(**filters)
        mode = mode or self.default_mode
        pool = max(top_k * 4, 20)

        rankings: list[list[tuple[int, float]]] = []
        if mode in ("bm25", "hybrid", "fusion"):
            rankings.append(self.index.search(query, pool, allowed))
        if mode in ("vector", "hybrid", "fusion"):
            rankings.append(self._vector_search(query, pool, allowed))
        if not rankings:
            raise ValueError(f"未知检索模式: {mode}（可选 bm25 / vector / hybrid）")

        if len(rankings) == 1:
            fused = dict(rankings[0])
        else:
            fused = self._rrf(rankings)

        results = []
        for doc_id, score in fused.items():
            chunk = self.chunks[doc_id]
            meta = chunk["meta"]
            # 问题里直接点名了角色/页面时，命中该角色自己的块更可信，
            # 否则「间谍的相克规则」会被一堆谈论间谍的规则页挤掉。
            key = meta.get("name") or meta.get("title")
            boosted = score * 1.6 if key and key in query else score
            results.append(
                {
                    "score": round(boosted, 4),
                    "text": chunk["text"],
                    "meta": meta,
                    "id": chunk["id"],
                }
            )
        results.sort(key=lambda item: item["score"], reverse=True)

        if dedupe:
            limit = int(dedupe) if not isinstance(dedupe, bool) else 1
            seen: Counter = Counter()
            deduped = []
            for item in results:
                key = (item["meta"].get("name"), item["meta"].get("title"))
                if seen[key] >= limit:
                    continue
                seen[key] += 1
                deduped.append(item)
            results = deduped
        return results[:top_k]

    # ------------------------------------------------------------- 统计
    def stats(self) -> dict:
        return {
            "chunks": len(self.chunks),
            "tokens": len(self.index.postings),
            "kinds": dict(self._by_kind),
            "role_types": dict(self._by_type),
            "avg_dl": round(self.index.avgdl, 1),
            "mode": self.default_mode,
            "vectors": 0 if not self.vectors else len(self.vectors),
            "dim": 0 if not self.vectors else len(self.vectors[0]),
            "embedder": getattr(self.embedder, "name", None),
        }


__all__ = ["RagStore", "DEFAULT_DIR", "HashingEmbedder"]
