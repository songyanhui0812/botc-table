"""中文 BM25 检索（无第三方依赖）。

中文没有空格，用 jieba 又要多一个依赖，所以这里用**字符二元组**当 token：
「占卜师」-> 占卜、卜师。这在领域小语料上效果接近分词，且对生僻角色名很稳。
英文/数字另按词切，保证 ``Imp``、``No Dashii`` 这类能命中。
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict

HAN_RUN = re.compile(r"[\u4e00-\u9fff]+")
LATIN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9'\-]*")

K1 = 1.5
B = 0.75


def tokenize(text: str) -> list[str]:
    text = text or ""
    tokens: list[str] = [w.lower() for w in LATIN.findall(text)]
    for run in HAN_RUN.findall(text):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    return tokens


class BM25:
    """倒排索引 + BM25 打分。"""

    def __init__(self, docs: list[list[str]], k1: float = K1, b: float = B) -> None:
        self.k1, self.b = k1, b
        self.n = len(docs)
        self.dl = [len(doc) for doc in docs]
        self.avgdl = (sum(self.dl) / self.n) if self.n else 0.0
        self.postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for doc_id, doc in enumerate(docs):
            for token, freq in Counter(doc).items():
                self.postings[token].append((doc_id, freq))
        self.df = {token: len(posting) for token, posting in self.postings.items()}

    # ------------------------------------------------------------- 持久化
    def to_dict(self) -> dict:
        return {
            "k1": self.k1,
            "b": self.b,
            "n": self.n,
            "dl": self.dl,
            "avgdl": self.avgdl,
            # token -> [[doc_id, tf], ...]
            "postings": {token: [[i, f] for i, f in posting] for token, posting in self.postings.items()},
        }

    @classmethod
    def from_dict(cls, payload: dict) -> "BM25":
        index = cls.__new__(cls)
        index.k1 = payload["k1"]
        index.b = payload["b"]
        index.n = payload["n"]
        index.dl = payload["dl"]
        index.avgdl = payload["avgdl"]
        index.postings = defaultdict(list)
        for token, posting in payload["postings"].items():
            index.postings[token] = [(doc_id, freq) for doc_id, freq in posting]
        index.df = {token: len(posting) for token, posting in index.postings.items()}
        return index

    # --------------------------------------------------------------- 检索
    def idf(self, token: str) -> float:
        df = self.df.get(token, 0)
        if not df:
            return 0.0
        return math.log(1 + (self.n - df + 0.5) / (df + 0.5))

    def search(self, query: str, top_k: int = 10, allowed: set[int] | None = None) -> list[tuple[int, float]]:
        """返回 ``[(doc_id, score)]``；``allowed`` 是元数据过滤后的候选集合。"""
        q_terms = Counter(tokenize(query))
        if not q_terms:
            return []
        scores: dict[int, float] = defaultdict(float)
        for token, qtf in q_terms.items():
            idf = self.idf(token)
            if not idf:
                continue
            for doc_id, freq in self.postings.get(token, ()):
                if allowed is not None and doc_id not in allowed:
                    continue
                denom = freq + self.k1 * (1 - self.b + self.b * self.dl[doc_id] / (self.avgdl or 1))
                scores[doc_id] += idf * (freq * (self.k1 + 1) / denom) * min(qtf, 3)
        return sorted(scores.items(), key=lambda kv: kv[1], reverse=True)[:top_k]
