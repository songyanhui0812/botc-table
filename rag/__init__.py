"""RAG 索引：按角色切块 + 能力类型元数据过滤。

    from rag import RagStore

    store = RagStore.load()                      # 或 RagStore.build()
    hits = store.search("占卜师的干扰项", role_type="恶魔", top_k=3)
"""

from .bm25 import BM25, tokenize
from .chunker import build_chunks, chunks_from_role, split_text
from .store import DEFAULT_DIR, RagStore

__all__ = [
    "BM25",
    "tokenize",
    "RagStore",
    "build_chunks",
    "chunks_from_role",
    "split_text",
    "DEFAULT_DIR",
]
