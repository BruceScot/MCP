"""In-memory BM25 index over knowledge chunks (tokens: kbe_shared.textterms).

The index lives in the server process. It is updated incrementally when documents are added, removed,
enabled / disabled or reviewed, and rebuilt from the stored tokens (``knowledge_chunks.terms``) after a
bulk change. Works the same on SQLite and PostgreSQL; at very large scale move to PostgreSQL full-text
(see docs/RAG.md). ``SparseIndex`` holds BGE-M3 lexical weights the same way (third recall path).
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from kbe_shared.textterms import identifiers, query_terms


@dataclass
class ChunkInfo:
    kind: str
    lang: str | None = None
    prior: float = 1.0  # authority x usage feedback, applied to the fused score
    length: int = 0
    terms: tuple[str, ...] = ()
    stack: str = "catia"


@dataclass
class TextIndex:
    """BM25 over chunk tokens with incremental add / remove."""

    k1: float = 1.2
    b: float = 0.75
    postings: dict[str, dict[int, int]] = field(default_factory=dict)  # term -> {chunk_id: tf}
    chunks: dict[int, ChunkInfo] = field(default_factory=dict)
    total_len: int = 0
    built_version: int = -1

    def build(self, rows: Iterable[tuple], version: int) -> None:
        """rows: (chunk_id, kind, space-separated terms[, language, prior]) of retrievable chunks."""
        self.postings, self.chunks, self.total_len = {}, {}, 0
        for row in rows:
            self.add(*row)
        self.built_version = version

    def add(
        self, cid: int, kind: str, terms: str | None, lang: str | None = None, prior: float = 1.0, stack: str | None = None
    ) -> None:
        if cid in self.chunks:
            self.remove(cid)
        toks = (terms or "").split()
        counts = Counter(toks)
        self.chunks[cid] = ChunkInfo(kind, lang, prior, len(toks), tuple(counts), stack or "catia")
        self.total_len += len(toks)
        for t, tf in counts.items():
            self.postings.setdefault(t, {})[cid] = tf

    def remove(self, cid: int) -> None:
        info = self.chunks.pop(cid, None)
        if info is None:
            return
        self.total_len -= info.length
        for t in info.terms:
            plist = self.postings.get(t)
            if plist is not None:
                plist.pop(cid, None)
                if not plist:
                    del self.postings[t]

    @property
    def size(self) -> int:
        return len(self.chunks)

    @property
    def avgdl(self) -> float:
        return (self.total_len / len(self.chunks)) if self.chunks else 1.0

    def search(self, query: str, kinds: list[str] | None, limit: int) -> tuple[list[tuple[int, float]], set[int]]:
        """BM25 ranking + ids of chunks containing an exact API identifier of the query."""
        n = len(self.chunks)
        if not n:
            return [], set()
        wanted = set(kinds) if kinds else None

        def ok(cid: int) -> bool:
            info = self.chunks.get(cid)
            return info is not None and (wanted is None or info.kind in wanted)

        avgdl = self.avgdl
        scores: dict[int, float] = {}
        for t, weight in query_terms(query).items():
            plist = self.postings.get(t)
            if not plist:
                continue
            idf = weight * math.log(1 + (n - len(plist) + 0.5) / (len(plist) + 0.5))
            for cid, tf in plist.items():
                if not ok(cid):
                    continue
                dl = self.chunks[cid].length
                scores[cid] = scores.get(cid, 0.0) + idf * tf * (self.k1 + 1) / (
                    tf + self.k1 * (1 - self.b + self.b * dl / avgdl)
                )
        exact: set[int] = set()
        for ident in identifiers(query):
            exact.update(cid for cid in self.postings.get(ident, {}) if ok(cid))
        ranked = sorted(scores.items(), key=lambda x: -x[1])[:limit]
        return ranked, exact


@dataclass
class SparseIndex:
    """Inverted index over BGE-M3 lexical weights; score = sum of query weight x chunk weight."""

    postings: dict[str, dict[int, float]] = field(default_factory=dict)
    chunk_terms: dict[int, tuple[str, ...]] = field(default_factory=dict)

    def add(self, cid: int, weights: dict[str, float] | None) -> None:
        self.remove(cid)
        if not weights:
            return
        self.chunk_terms[cid] = tuple(weights)
        for t, w in weights.items():
            self.postings.setdefault(t, {})[cid] = float(w)

    def remove(self, cid: int) -> None:
        for t in self.chunk_terms.pop(cid, ()):
            plist = self.postings.get(t)
            if plist is not None:
                plist.pop(cid, None)
                if not plist:
                    del self.postings[t]

    def clear(self) -> None:
        self.postings, self.chunk_terms = {}, {}

    @property
    def size(self) -> int:
        return len(self.chunk_terms)

    def search(self, query: dict[str, float], allow: Callable[[int], bool], limit: int) -> list[tuple[int, float]]:
        scores: dict[int, float] = {}
        for t, qw in query.items():
            for cid, w in self.postings.get(t, {}).items():
                if allow(cid):
                    scores[cid] = scores.get(cid, 0.0) + qw * w
        return sorted(scores.items(), key=lambda x: -x[1])[:limit]
