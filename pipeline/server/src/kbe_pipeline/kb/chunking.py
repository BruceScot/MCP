"""Split documents into retrieval chunks."""

from __future__ import annotations

import html
import re

MAX_CHARS = 1200


def html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</h\d>|</li>|</dt>|</dd>|</pre>|</table>", "\n", raw)
    raw = re.sub(r"(?i)<(dt|dd|li|tr|p|h\d)[\s>]", lambda m: "\n" + m.group(0), raw)
    raw = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(raw)
    text = re.sub(r"[ \t ]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def split_text(text: str, max_chars: int = MAX_CHARS) -> list[str]:
    """Paragraph-aware split; markdown headings start new chunks and are carried as context."""
    chunks: list[str] = []
    heading = ""
    cur = ""
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        if para.startswith("#"):
            if cur:
                chunks.append(cur)
                cur = ""
            heading = para.splitlines()[0]
            rest = "\n".join(para.splitlines()[1:]).strip()
            para = rest
            if not para:
                continue
        while len(para) > max_chars:
            cut = para.rfind("\n", 0, max_chars)
            cut = cut if cut > max_chars // 2 else max_chars
            piece, para = para[:cut], para[cut:].lstrip()
            chunks.append(f"{heading}\n{piece}".strip() if not cur else cur + "\n\n" + piece)
            cur = ""
        candidate = (cur + "\n\n" + para) if cur else (f"{heading}\n{para}".strip() if heading else para)
        if len(candidate) > max_chars and cur:
            chunks.append(cur)
            cur = f"{heading}\n{para}".strip() if heading else para
        else:
            cur = candidate
    if cur:
        chunks.append(cur)
    return chunks


_PROC_VB = re.compile(
    r"(?im)^(?=[ \t]*(?:(?:public|private|friend|protected|shared|static|overrides|overloads)\s+)*(?:sub|function)\s+\w)"
)
_PROC_CS = re.compile(
    r"(?m)^(?=[ \t]*(?:(?:public|private|internal|protected|static|override|virtual|async|sealed)\s+)+"
    r"(?!class\b|struct\b|interface\b|enum\b)[\w<>\[\],.]+\s+\w+\s*\()"
)
_NAME_VB = re.compile(r"(?i)\b(?:sub|function)\s+(\w+)")
_NAME_CS = re.compile(r"\b(\w+)\s*\(")
_DECL_SKIP = re.compile(r"(?i)^\s*('|//|rem\s|$)")


def split_code(code: str, max_chars: int = MAX_CHARS * 2, language: str | None = None, title: str = "") -> list[str]:
    """Split code by procedure (VBA / CATScript / VB.NET Sub|Function, C# methods). Each piece carries its
    context: the file, the module-level declarations (Option / Dim / Const / using / class ...) and which
    procedures of the same file it calls and is called by, so a single procedure still makes sense."""
    cs = language in ("csharp", "tcjava")  # brace languages
    pattern = _PROC_CS if cs else _PROC_VB
    parts = pattern.split(code)
    preamble = ""
    if parts and not pattern.match(parts[0]) and len(parts) > 1:
        preamble, parts = parts[0], parts[1:]
    procs = [p for p in parts if p.strip()]
    if not procs:
        return [c for c in [code.strip()] if c]

    def name_of(p: str) -> str:
        m = (_NAME_CS if cs else _NAME_VB).search(p.split("{", 1)[0] if cs else p)
        return m.group(1) if m else ""

    names = [name_of(p) for p in procs]
    calls: dict[int, list[str]] = {}
    for i, p in enumerate(procs):
        body = p.split("\n", 1)[1] if "\n" in p else ""
        calls[i] = [n for j, n in enumerate(names) if n and j != i and re.search(rf"\b{re.escape(n)}\b", body)]
    callers = {n: [names[i] for i, cs_ in calls.items() if n in cs_] for n in names if n}
    decl = [ln.strip() for ln in preamble.splitlines() if not _DECL_SKIP.match(ln)]
    decl_text = "；".join(decl)[:400]

    def header(idx: list[int]) -> str:
        lines = []
        if title:
            lines.append(f"所在文件：{title}")
        if decl_text:
            lines.append(f"模块声明：{decl_text}")
        called = sorted({c for i in idx for c in calls[i]} - {names[i] for i in idx})
        if called:
            lines.append("调用：" + "、".join(called))
        by = sorted({c for i in idx for c in callers.get(names[i], [])} - {names[i] for i in idx})
        if by:
            lines.append("被调用于：" + "、".join(by))
        return ("\n".join(lines) + "\n") if lines else ""

    out: list[str] = []
    cur: list[int] = []
    size = 0
    for i, p in enumerate(procs):
        if cur and size + len(p) > max_chars:
            out.append(header(cur) + "".join(procs[j] for j in cur).strip())
            cur, size = [], 0
        cur.append(i)
        size += len(p)
    if cur:
        out.append(header(cur) + "".join(procs[j] for j in cur).strip())
    return out
