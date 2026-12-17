"""
Hybrid search helpers: BM25 keyword ranking + Reciprocal Rank Fusion (RRF).

Why hybrid for past fixes:
  - Vector (semantic) search finds a past fix described in different words
    ("tax not deducted" vs "TDS amount zero").
  - BM25 (keyword) search finds exact tokens that embeddings blur: PeopleSoft object names such as
    GPIN_TDS_RULE or GPCAT4XM, error codes, and record names.
  - RRF merges the two rankings by position, so their different score scales never need tuning:
        rrf(doc) = sum over rankings of 1 / (k + rank)      (rank starts at 1, k = 60 by default)

Pure Python, no extra dependency.
"""

import math
import re
from collections import Counter

# Keep underscores and digits so object names stay one token: gpin_tds_rule, gpcat4xm
TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_]+")


def tokenize(text: str) -> list[str]:
    return TOKEN_RE.findall((text or "").lower())


class BM25:
    """Okapi BM25 over a small in-memory corpus."""

    def __init__(self, docs: list[str], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.docs = [tokenize(d) for d in docs]
        self.freqs = [Counter(d) for d in self.docs]
        self.avgdl = (sum(len(d) for d in self.docs) / len(self.docs)) if self.docs else 0.0
        df = Counter(term for d in self.docs for term in set(d))
        n = len(self.docs)
        # BM25+ style idf: always positive, so a term in every document adds a little, never subtracts
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: str) -> list[float]:
        terms = set(tokenize(query))
        out = []
        for freq, doc in zip(self.freqs, self.docs):
            dl = len(doc) or 1
            s = 0.0
            for t in terms:
                tf = freq.get(t, 0)
                if tf:
                    s += self.idf[t] * tf * (self.k1 + 1) / (tf + self.k1 * (1 - self.b + self.b * dl / self.avgdl))
            out.append(s)
        return out


def rrf(rankings: list[list[str]], k: int = 60) -> dict[str, float]:
    """Reciprocal Rank Fusion: each ranking is a list of ids, best first."""
    fused: dict[str, float] = {}
    for ranking in rankings:
        for rank, doc_id in enumerate(ranking, start=1):
            fused[doc_id] = fused.get(doc_id, 0.0) + 1.0 / (k + rank)
    return fused
