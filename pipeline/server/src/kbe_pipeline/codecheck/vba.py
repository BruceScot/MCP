"""A small VBA / CATScript lexer: physical lines -> logical statements -> tokens.

It is not a full parser; it understands enough of the language for block matching,
call-chain analysis and safety rules, and it never executes anything.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_TOKEN = re.compile(
    r"""
    (?P<str>"(?:[^"]|"")*")
  | (?P<num>&[Hh][0-9A-Fa-f]+&?|&[Oo][0-7]+&?|\d+\.?\d*(?:[eE][+-]?\d+)?[#!@%&]?|\.\d+(?:[eE][+-]?\d+)?)
  | (?P<date>\#[^#\n]+\#)
  | (?P<id>[A-Za-z_一-鿿][A-Za-z0-9_一-鿿]*[$%&!#@]?|\[[^\]]+\])
  | (?P<op><=|>=|<>|:=|[-+*/\\^&=<>(),.:;!])
  | (?P<ws>[ \t]+)
  | (?P<bad>.)
    """,
    re.X,
)


@dataclass
class Token:
    kind: str  # str | num | id | op | date | bad
    value: str

    @property
    def low(self) -> str:
        return self.value.lower()

    def is_(self, *words: str) -> bool:
        return self.kind == "id" and self.low in words

    def op(self, *ops: str) -> bool:
        return self.kind == "op" and self.value in ops


@dataclass
class Statement:
    line: int  # 1-based physical line where the statement starts
    text: str
    tokens: list[Token] = field(default_factory=list)


@dataclass
class LexIssue:
    line: int
    message: str


def _strip_comment(line: str) -> tuple[str, bool]:
    """Remove a trailing ' comment. Returns (code, string_terminated)."""
    in_str = False
    i = 0
    while i < len(line):
        c = line[i]
        if c == '"':
            if in_str and i + 1 < len(line) and line[i + 1] == '"':
                i += 2
                continue
            in_str = not in_str
        elif c == "'" and not in_str:
            return line[:i], True
        i += 1
    return line, not in_str


def _split_statements(code: str) -> list[str]:
    """Split on ':' statement separators outside strings (but not ':=')."""
    parts, cur, in_str, i = [], [], False, 0
    while i < len(code):
        c = code[i]
        if c == '"':
            in_str = not in_str
        if c == ":" and not in_str and not (i + 1 < len(code) and code[i + 1] == "="):
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    parts.append("".join(cur))
    return parts


def tokenize(text: str) -> list[Token]:
    out = []
    for m in _TOKEN.finditer(text):
        kind = m.lastgroup or "bad"
        if kind == "ws":
            continue
        out.append(Token(kind, m.group()))
    return out


def lex(source: str) -> tuple[list[Statement], list[LexIssue]]:
    statements: list[Statement] = []
    issues: list[LexIssue] = []
    lines = source.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    buf: list[str] = []
    start = 0
    for idx, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        if not buf and re.match(r"(?i)^rem(\s|$)", stripped):
            continue
        code, ok = _strip_comment(raw)
        if not ok:
            issues.append(LexIssue(idx, "字符串缺少结束引号"))
        code = code.rstrip()
        if not buf:
            start = idx
        if re.search(r"(^|\s)_$", code):
            buf.append(code[:-1])
            continue
        buf.append(code)
        logical = " ".join(b.strip() for b in buf).strip()
        buf = []
        if not logical:
            continue
        for part in _split_statements(logical):
            part = part.strip()
            if part:
                statements.append(Statement(start, part, tokenize(part)))
    if buf:
        issues.append(LexIssue(start, "续行符 _ 后没有下一行"))
    return statements, issues
