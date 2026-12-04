"""Chinese + code aware tokenisation and an in-memory BM25 index over knowledge chunks.

Tokens: jieba search-mode words for Chinese (CATIA vocabulary added), whole identifiers and their
CamelCase / snake parts for code and API names (AddNewPointCoord -> addnewpointcoord, add, new, point,
coord). Without jieba, Chinese falls back to characters + bigrams.

The index lives in the server process. It is updated incrementally when documents are added, removed,
enabled / disabled or reviewed, and rebuilt from the stored tokens (``knowledge_chunks.terms``) after a
bulk change. Works the same on SQLite and PostgreSQL; at very large scale move to PostgreSQL full-text
(see docs/RAG.md). ``SparseIndex`` holds BGE-M3 lexical weights the same way (third recall path).
"""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

log = logging.getLogger("kbe.kb")

CATIA_WORDS = [
    "几何集",
    "几何图形集",
    "坐标点",
    "坐标系",
    "轴系",
    "零件",
    "零件几何体",
    "实体",
    "装配",
    "产品",
    "组件",
    "草图",
    "凸台",
    "凹槽",
    "旋转体",
    "旋转槽",
    "孔",
    "安装孔",
    "倒角",
    "倒圆角",
    "圆角",
    "抽壳",
    "加强筋",
    "翻边",
    "肋",
    "拉伸",
    "旋转",
    "扫掠",
    "多截面",
    "填充",
    "接合",
    "修剪",
    "分割",
    "偏移",
    "外推",
    "投影",
    "相交",
    "法线",
    "曲面",
    "曲线",
    "样条",
    "直线",
    "平面",
    "参考平面",
    "参数",
    "公式",
    "规则",
    "检查",
    "设计表",
    "知识工程",
    "发布",
    "测量",
    "质心",
    "体积",
    "包围盒",
    "约束",
    "自由度",
    "宏",
    "工程图",
    "视图",
    "选择集",
    "更新",
    "钣金",
    "焊点",
    "车身",
    "白车身",
    "整车坐标系",
    "安装点",
    "螺栓",
    "冲压",
    "公差",
]
STOP = set("的 了 在 和 是 与 及 或 中 对 将 把 被 为 以 一个 这个 那个 进行 使用 通过 需要 可以 如果 然后 并 并且".split())

_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)?|[一-鿿]+")
_CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")

_jieba = None
_jieba_tried = False


def _get_jieba():
    global _jieba, _jieba_tried
    if not _jieba_tried:
        _jieba_tried = True
        try:
            import jieba

            jieba.setLogLevel(logging.WARNING)
            for w in CATIA_WORDS:
                jieba.add_word(w, freq=20000)
            _jieba = jieba
        except ImportError:  # pragma: no cover - jieba is a dependency, but stay usable without it
            log.warning("jieba not installed: Chinese text is indexed as characters + bigrams")
    return _jieba


def engine() -> str:
    return "jieba" if _get_jieba() else "bigram"


def tokenize(text: str) -> list[str]:
    out: list[str] = []
    jb = _get_jieba()
    for m in _TOKEN.finditer(text or ""):
        w = m.group()
        if "一" <= w[0] <= "鿿":
            if jb:
                out += [t for t in jb.lcut_for_search(w) if t not in STOP]
            else:
                out += list(w) + [w[i : i + 2] for i in range(len(w) - 1)]
            continue
        low = w.lower()
        out.append(low)
        parts = re.split(r"_+", w) if "_" in w else [w]
        subs = [p.lower() for part in parts for p in _CAMEL.findall(part)]
        if len(subs) > 1:
            out += [s for s in subs if len(s) > 1]
    return out


_builtin_glossary: dict[str, list[str]] | None = None
_custom_glossary: dict[str, list[str]] = {}
_removed_glossary: set[str] = set()


def builtin_glossary() -> dict[str, list[str]]:
    global _builtin_glossary
    if _builtin_glossary is None:
        import json

        from ..config import ASSETS_DIR

        _builtin_glossary = {
            k: [w.lower() for w in v]
            for k, v in json.loads((ASSETS_DIR / "glossary.json").read_text(encoding="utf-8"))["terms"].items()
        }
        _learn_words(_builtin_glossary)
    return _builtin_glossary


def _learn_words(terms: Iterable[str]) -> None:
    jb = _get_jieba()
    if jb:
        for w in terms:
            if len(w) > 1:
                jb.add_word(w, freq=20000)


def set_custom_glossary(terms: dict[str, list[str]], removed: Iterable[str] = ()) -> None:
    """Terms edited on the Knowledge page (stored in SystemMeta 'glossary'), layered over assets/glossary.json."""
    global _custom_glossary, _removed_glossary
    _custom_glossary = {k: [w.lower() for w in v if w] for k, v in terms.items() if k}
    _removed_glossary = set(removed)
    _learn_words(_custom_glossary)


def glossary() -> dict[str, list[str]]:
    """Chinese CATIA term -> English search tokens; jieba learns the Chinese words."""
    out = {k: v for k, v in builtin_glossary().items() if k not in _removed_glossary}
    out.update(_custom_glossary)
    return out


_reverse: tuple[int, dict[str, list[str]]] | None = None


def reverse_glossary() -> dict[str, list[str]]:
    """English token -> Chinese terms (cached until the glossary changes)."""
    global _reverse
    gl = glossary()
    key = id(_custom_glossary) ^ len(gl) ^ len(_removed_glossary)
    if _reverse is None or _reverse[0] != key:
        rev: dict[str, list[str]] = {}
        for zh, ens in gl.items():
            for en in ens:
                rev.setdefault(en, []).append(zh)
        _reverse = (key, rev)
    return _reverse[1]


_SIG = re.compile(r"\b([A-Z][A-Za-z0-9]+)\.([A-Z][A-Za-z0-9]+)\b")


def api_hint_terms(text: str) -> list[str]:
    """Chinese search terms for the CATIA API names in an API chunk, from the glossary in reverse
    (AddNewPointCoord -> 新建 创建 点 坐标 ...). Type-library exports carry no Chinese descriptions; without this a
    Chinese question only reaches a member through its interface's description."""
    rev = reverse_glossary()
    out: list[str] = []
    for m in _SIG.finditer(text[:400]):
        for name in m.groups():
            parts = [p.lower() for p in _CAMEL.findall(name)] + [name.lower()]
            for p in parts:
                out += rev.get(p, [])
    return list(dict.fromkeys(out))


def index_terms(kind: str, text: str) -> str:
    """The BM25 tokens of a chunk (text = chunk + enrichment, see KnowledgeService.search_text)."""
    toks = tokenize(text)
    if kind == "api":
        toks += api_hint_terms(text)
    return " ".join(toks)


def query_terms(query: str) -> dict[str, float]:
    """Query tokens with weights: the query's own tokens 1.0, glossary translations 0.7."""
    gl = glossary()
    toks = tokenize(query)
    weights = {t: 1.0 for t in toks}
    for t in toks:
        for en in gl.get(t, []):
            weights.setdefault(en, 0.7)
    return weights


def identifiers(query: str) -> list[str]:
    """API-like words (CamelCase, '_' or digits) of a query, lower-cased: AddNewPointCoord, KBE_Arg."""
    return [w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]{5,}", query) if re.search(r"[a-z][A-Z]|_|\d", w)][:6]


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
