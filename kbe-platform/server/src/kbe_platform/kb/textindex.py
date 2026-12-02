"""Chinese + code aware tokenisation and an in-memory BM25 index over knowledge chunks.

Tokens: jieba search-mode words for Chinese (CATIA vocabulary added), whole identifiers and their
CamelCase / snake parts for code and API names (AddNewPointCoord -> addnewpointcoord, add, new, point,
coord). Without jieba, Chinese falls back to characters + bigrams.

The index lives in the server process and is rebuilt lazily after the knowledge base changes; the
tokens are stored per chunk (``knowledge_chunks.terms``) so a rebuild is cheap. Works the same on
SQLite and PostgreSQL; at very large scale move to PostgreSQL full-text (see docs/RAG.md).
"""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from collections.abc import Iterable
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


_glossary: dict[str, list[str]] | None = None


def glossary() -> dict[str, list[str]]:
    """Chinese CATIA term -> English search tokens (assets/glossary.json); jieba learns the Chinese words."""
    global _glossary
    if _glossary is None:
        import json

        from ..config import ASSETS_DIR

        _glossary = {
            k: [w.lower() for w in v]
            for k, v in json.loads((ASSETS_DIR / "glossary.json").read_text(encoding="utf-8"))["terms"].items()
        }
        jb = _get_jieba()
        if jb:
            for w in _glossary:
                if len(w) > 1:
                    jb.add_word(w, freq=20000)
    return _glossary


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
class TextIndex:
    k1: float = 1.2
    b: float = 0.75
    postings: dict[str, list[tuple[int, int]]] = field(default_factory=dict)
    lengths: dict[int, int] = field(default_factory=dict)
    kinds: dict[int, str] = field(default_factory=dict)
    avgdl: float = 1.0
    built_version: int = -1

    def build(self, rows: Iterable[tuple[int, str, str]], version: int) -> None:
        """rows: (chunk_id, kind, space-separated terms) of enabled chunks."""
        postings: dict[str, list[tuple[int, int]]] = {}
        lengths: dict[int, int] = {}
        kinds: dict[int, str] = {}
        for cid, kind, terms in rows:
            toks = (terms or "").split()
            lengths[cid] = len(toks)
            kinds[cid] = kind
            for t, tf in Counter(toks).items():
                postings.setdefault(t, []).append((cid, tf))
        self.postings, self.lengths, self.kinds = postings, lengths, kinds
        self.avgdl = (sum(lengths.values()) / len(lengths)) if lengths else 1.0
        self.built_version = version

    @property
    def size(self) -> int:
        return len(self.lengths)

    def search(self, query: str, kinds: list[str] | None, limit: int) -> tuple[list[tuple[int, float]], set[int]]:
        """BM25 ranking + ids of chunks containing an exact API identifier of the query."""
        n = len(self.lengths)
        if not n:
            return [], set()
        wanted = set(kinds) if kinds else None
        scores: dict[int, float] = {}
        for t, weight in query_terms(query).items():
            plist = self.postings.get(t)
            if not plist:
                continue
            idf = weight * math.log(1 + (n - len(plist) + 0.5) / (len(plist) + 0.5))
            for cid, tf in plist:
                if wanted is not None and self.kinds.get(cid) not in wanted:
                    continue
                dl = self.lengths[cid]
                scores[cid] = scores.get(cid, 0.0) + idf * tf * (self.k1 + 1) / (
                    tf + self.k1 * (1 - self.b + self.b * dl / self.avgdl)
                )
        exact: set[int] = set()
        for ident in identifiers(query):
            for cid, _ in self.postings.get(ident, []):
                if wanted is None or self.kinds.get(cid) in wanted:
                    exact.add(cid)
        ranked = sorted(scores.items(), key=lambda x: -x[1])[:limit]
        return ranked, exact
