"""File ingestion: text/Markdown/HTML, KBE code, Word (.docx, stdlib only), PDF (if pypdf is installed).

Incremental: a file already imported from the same path with the same SHA-256 is skipped; a changed
file replaces its previous version.
"""

from __future__ import annotations

import hashlib
import re
import zipfile
from pathlib import Path
from typing import Any

from sqlalchemy import select

from ..models import KnowledgeDoc
from .chunking import html_to_text

CODE_EXT = {".bas", ".catscript", ".catvbs", ".vbs", ".cls", ".cs", ".vb", ".java"}
_LANG_BY_EXT = {
    ".bas": "vba",
    ".cls": "vba",
    ".catscript": "catscript",
    ".catvbs": "catscript",
    ".vbs": "catscript",
    ".cs": "csharp",
    ".vb": "vbnet",
    ".java": "tcjava",
}


def code_language(name: str) -> str | None:
    return _LANG_BY_EXT.get(Path(name).suffix.lower())


TEXT_EXT = {".md", ".txt", ".html", ".htm"} | CODE_EXT
DOC_EXT = {".docx", ".pdf"}
SUPPORTED = TEXT_EXT | DOC_EXT


def decode(raw: bytes) -> str | None:
    for enc in ("utf-8-sig", "gbk", "utf-16"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def docx_to_text(path: Path) -> str:
    """Paragraphs (headings as Markdown '#') and tables ('a | b') of a .docx, without python-docx."""
    import xml.etree.ElementTree as ET

    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    body = root.find(f"{_W}body")
    lines: list[str] = []
    for el in list(body) if body is not None else []:
        if el.tag == f"{_W}p":
            text_ = "".join(t.text or "" for t in el.iter(f"{_W}t")).strip()
            if not text_:
                continue
            style = el.find(f"{_W}pPr/{_W}pStyle")
            val = (style.get(f"{_W}val") or "") if style is not None else ""
            m = re.search(r"(?:heading|标题)\s*(\d)", val, re.I) or (re.fullmatch(r"(\d)", val))
            lines.append(("#" * int(m.group(1)) + " " if m else "") + text_)
            if m:
                lines.append("")
        elif el.tag == f"{_W}tbl":
            for row in el.iter(f"{_W}tr"):
                cells = ["".join(t.text or "" for t in c.iter(f"{_W}t")).strip() for c in row.iter(f"{_W}tc")]
                if any(cells):
                    lines.append(" | ".join(cells))
            lines.append("")
    return "\n\n".join(x for x in "\n".join(lines).split("\n\n"))


def pdf_to_text(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError("PDF 需要 pypdf：pip install pypdf") from exc
    reader = PdfReader(str(path))
    return "\n\n".join((p.extract_text() or "").strip() for p in reader.pages)


def read_file(path: Path) -> tuple[str, bool]:
    """(text, is_code) of a supported file."""
    ext = path.suffix.lower()
    if ext == ".docx":
        return docx_to_text(path), False
    if ext == ".pdf":
        return pdf_to_text(path), False
    text_ = decode(path.read_bytes())
    if text_ is None:
        raise ValueError(f"{path.name}: cannot decode (expected UTF-8 / GBK / UTF-16)")
    if ext in (".html", ".htm"):
        text_ = html_to_text(text_)
    return text_, ext in CODE_EXT


async def ingest_paths(
    svc, s, paths: list[str | Path], kind: str = "doc", progress=None, stack: str | None = None
) -> dict[str, Any]:
    """stack: catia | teamcenter | common (None: Java code -> teamcenter, everything else -> catia)."""
    files: list[Path] = []
    for p in map(Path, paths):
        files += sorted(f for f in p.rglob("*") if f.suffix.lower() in SUPPORTED) if p.is_dir() else [p]
    added = updated = skipped = 0
    errors: list[str] = []
    for i, f in enumerate(files, 1):
        raw = f.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        source = str(f.resolve())
        old = (await s.execute(select(KnowledgeDoc).where(KnowledgeDoc.source == source))).scalars().all()
        if any((d.meta or {}).get("sha256") == sha for d in old):
            skipped += 1
            continue
        try:
            text_, is_code = read_file(f)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{f.name}: {exc}")
            continue
        for d in old:
            await svc.kb.delete_document(s, d.id)
        k = "code" if is_code and kind == "doc" else kind
        await svc.kb.add_document(
            s,
            kind=k,
            title=f.name,
            content=text_,
            source=source,
            origin="import",
            meta={"sha256": sha, "size": len(raw)},
            is_code=is_code,
            language=code_language(f.name) if is_code else None,
            stack=stack or ("teamcenter" if is_code and code_language(f.name) == "tcjava" else None),
        )
        updated += bool(old)
        added += not old
        if i % 20 == 0:
            await s.commit()
        if progress:
            await progress(i, len(files))
    await s.commit()
    return {"files": len(files), "added": added, "updated": updated, "skipped": skipped, "errors": errors[:50]}
