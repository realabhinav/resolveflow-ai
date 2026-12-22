"""Small-corpus sparse retrieval. Each policy section is a citable chunk."""

import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

KB = Path(__file__).resolve().parents[2] / "knowledge_base"
STOP = set(
    "a an are as at be by can do for from how i if in is it me my of on or please the to what when where why with you".split()
)


def tokens(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP]


def normalize(vector: dict[str, float]) -> dict[str, float]:
    norm = math.sqrt(sum(v * v for v in vector.values())) or 1
    return {k: v / norm for k, v in vector.items()}


def rrf(rankings: list[list[int]], k: int = 60) -> Counter:
    scores = Counter()
    for ranking in rankings:
        for rank, idx in enumerate(ranking, 1):
            scores[idx] += 1 / (k + rank)
    return scores


@dataclass(frozen=True)
class Chunk:
    source: str
    title: str
    text: str


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float
    bm25: float
    cosine: float


class HybridRetriever:
    def __init__(self, directory: Path = KB):
        self.chunks = []
        for file in sorted(directory.glob("*.md")):
            for block in re.split(r"(?m)^##? ", file.read_text(encoding="utf-8")):
                if block.strip():
                    title, body = block.strip().split("\n", 1)
                    anchor = "-".join(re.findall("[a-z0-9]+", title.lower()))
                    self.chunks.append(Chunk(f"{file.name}#{anchor}", title, body.strip()))
        if not self.chunks:
            raise ValueError("No policy chunks")
        self.docs = [Counter(tokens(f"{c.title} {c.text}")) for c in self.chunks]
        self.n = len(self.docs)
        self.df = Counter(word for doc in self.docs for word in doc)
        self.avg = sum(d.total() for d in self.docs) / self.n
        self.vectors = [self.vector(doc) for doc in self.docs]

    def vector(self, terms: Counter) -> dict[str, float]:
        return normalize(
            {
                w: (1 + math.log(f)) * (1 + math.log((self.n + 1) / (self.df[w] + 1)))
                for w, f in terms.items()
                if w in self.df
            }
        )

    def search(self, query: str, top_k: int = 3) -> list[Hit]:
        terms = Counter(tokens(query))
        q = self.vector(terms)
        bm, cosine = [], []
        for doc, vec in zip(self.docs, self.vectors, strict=True):
            length = 1.5 * (0.25 + 0.75 * doc.total() / self.avg)
            bm.append(
                sum(
                    math.log(1 + (self.n - self.df[w] + 0.5) / (self.df[w] + 0.5))
                    * doc[w]
                    * 2.5
                    / (doc[w] + length)
                    for w in q
                    if w in doc
                )
            )
            cosine.append(sum(v * vec.get(w, 0) for w, v in q.items()))

        def rank(scores: list[float]) -> list[int]:
            return sorted((i for i, s in enumerate(scores) if s > 0), key=lambda i: -scores[i])

        fused = rrf([rank(bm), rank(cosine)])
        return [
            Hit(self.chunks[i], score, bm[i], cosine[i]) for i, score in fused.most_common(top_k)
        ]


@lru_cache
def retriever() -> HybridRetriever:
    return HybridRetriever()
