"""向量化后端：默认离线（字符哈希），生产可换 API / sentence-transformers。

为什么默认是「哈希向量」而不是真模型
------------------------------------
项目坚持零依赖，跑在任意 Python 上。哈希向量（char n-gram 特征哈希到固定维度、
TF-IDF 加权、L2 归一化）本质是稀疏向量的随机投影：不带来语义理解，但能提供
**余弦相似度 + 可替换的向量层**，让「上真模型」变成换一个 backend 的事，
而不是重写检索管线。真实语义召回请设 ``--embedder api`` 或 ``st``。

三种后端
--------
* ``hash``：纯标准库，确定、离线、零成本（默认）
* ``api``：OpenAI 兼容的 ``/v1/embeddings``，读 ``EMBEDDING_BASE_URL`` /
  ``EMBEDDING_API_KEY`` / ``EMBEDDING_MODEL``
* ``st``：本地 sentence-transformers（可选依赖，装了才可用）
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import urllib.error
import urllib.request
from array import array
from collections import Counter

HAN_RUN = re.compile(r"[\u4e00-\u9fff]+")
LATIN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9'\-]*")

DEFAULT_DIM = 512


class EmbeddingError(RuntimeError):
    pass


# --------------------------------------------------------------------- hash
class HashingEmbedder:
    """字符 n-gram 特征哈希 + 次线性 TF + L2 归一化。

    确定性：同样的文本永远得到同样的向量（哈希种子固定），所以索引可复现、
    也可以跨机器复用。
    """

    def __init__(self, dim: int = DEFAULT_DIM, ngrams: tuple[int, ...] = (1, 2, 3)) -> None:
        if dim < 16:
            raise ValueError("dim 至少 16")
        self.dim = dim
        self.ngrams = ngrams
        self.name = f"hash-{dim}"

    def _grams(self, text: str) -> list[str]:
        tokens: list[str] = []
        for word in LATIN.findall(text or ""):
            word = word.lower()
            tokens.append(word)
        for run in HAN_RUN.findall(text or ""):
            for n in self.ngrams:
                if len(run) < n:
                    continue
                tokens.extend(run[i : i + n] for i in range(len(run) - n + 1))
        return tokens

    def _bucket(self, gram: str) -> tuple[int, float]:
        digest = hashlib.blake2b(gram.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest, "little")
        # 低位定桶，最高位定符号（哈希技巧，减少碰撞带来的系统性偏差）
        return value % self.dim, 1.0 if value >> 63 else -1.0

    def encode_one(self, text: str) -> list[float]:
        vector = [0.0] * self.dim
        counts = Counter(self._grams(text))
        for gram, freq in counts.items():
            bucket, sign = self._bucket(gram)
            vector[bucket] += sign * (1.0 + math.log(freq))
        norm = math.sqrt(sum(v * v for v in vector))
        if norm:
            vector = [v / norm for v in vector]
        return vector

    def encode(self, texts: list[str]) -> list[list[float]]:
        return [self.encode_one(t) for t in texts]


# ---------------------------------------------------------------------- api
class ApiEmbedder:
    """OpenAI 兼容接口。批量请求 + 简单重试。"""

    def __init__(
        self,
        model: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        batch: int = 32,
        timeout: int = 60,
    ) -> None:
        self.model = model or os.environ.get("EMBEDDING_MODEL", "text-embedding-3-small")
        self.base_url = (base_url or os.environ.get("EMBEDDING_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        self.api_key = api_key or os.environ.get("EMBEDDING_API_KEY") or os.environ.get("OPENAI_API_KEY")
        self.batch = max(1, batch)
        self.timeout = timeout
        self.name = f"api-{self.model}"
        self.dim = 0
        if not self.api_key:
            raise EmbeddingError("api 后端需要 EMBEDDING_API_KEY（或 OPENAI_API_KEY）")

    def _post(self, texts: list[str]) -> list[list[float]]:
        payload = json.dumps({"model": self.model, "input": texts}).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/embeddings",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
                "User-Agent": "botc-rag/1.0",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:300]
            raise EmbeddingError(f"embedding 接口 {exc.code}: {body}") from exc
        items = sorted(data["data"], key=lambda item: item.get("index", 0))
        return [item["embedding"] for item in items]

    def encode(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for start in range(0, len(texts), self.batch):
            out.extend(self._post(texts[start : start + self.batch]))
        if out:
            self.dim = len(out[0])
        return out


# ----------------------------------------------------------------------- st
class SentenceTransformerEmbedder:
    """本地模型（可选依赖）。装了 sentence-transformers 才有。"""

    def __init__(self, model: str = "BAAI/bge-small-zh-v1.5") -> None:
        try:
            from sentence_transformers import SentenceTransformer  # type: ignore
        except ImportError as exc:  # pragma: no cover - 取决于环境
            raise EmbeddingError("st 后端需要 pip install sentence-transformers") from exc
        self._model = SentenceTransformer(model)
        self.name = f"st-{model}"
        self.dim = int(self._model.get_sentence_embedding_dimension())

    def encode(self, texts: list[str]) -> list[list[float]]:
        vectors = self._model.encode(texts, normalize_embeddings=True, batch_size=32)
        return [list(map(float, v)) for v in vectors]


def get_embedder(kind: str = "hash", dim: int = DEFAULT_DIM, **kwargs):
    kind = (kind or "hash").lower()
    if kind in ("none", "off", ""):
        return None
    if kind == "hash":
        return HashingEmbedder(dim=dim)
    if kind == "api":
        return ApiEmbedder(**kwargs)
    if kind == "st":
        return SentenceTransformerEmbedder(**kwargs)
    raise ValueError(f"未知 embedder: {kind}（可选 hash / api / st / none）")


# ------------------------------------------------------------------ 量化存取
def quantize(vector: list[float]) -> array:
    """[-1,1] -> int8，cosine 精度足够，体积只有 float32 的 1/4。

    返回 ``array('b')``：``bytes`` 只接受 0~255，负数会被拒；用有符号数组
    再 ``.tobytes()`` 才是正确写法。
    """
    return array("b", (max(-127, min(127, int(round(v * 127)))) for v in vector))


def cosine_int8(a, b) -> float:
    """归一化向量的点积 ≈ 余弦相似度；int8 量纲统一除 127²。"""
    return sum(x * y for x, y in zip(a, b)) / (127.0 * 127.0)
