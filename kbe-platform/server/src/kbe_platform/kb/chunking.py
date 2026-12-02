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


def split_code(code: str, max_chars: int = MAX_CHARS * 2) -> list[str]:
    """Split VBA/CATScript code by procedure."""
    parts = re.split(r"(?im)^(?=\s*(?:public\s+|private\s+)?(?:sub|function)\s)", code)
    out, cur = [], ""
    for p in parts:
        if len(cur) + len(p) > max_chars and cur:
            out.append(cur)
            cur = p
        else:
            cur += p
    if cur.strip():
        out.append(cur)
    return [c.strip() for c in out if c.strip()]
