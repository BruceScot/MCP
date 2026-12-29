"""File ingestion: text/Markdown/HTML, KBE code, Word (.docx, stdlib only), PDF (if pypdf is installed),
compiled help (.chm: every page becomes a section; the CATIA Automation help goes to the API import).

Incremental: a file already imported from the same path with the same size and modification time, or the
same SHA-256, is skipped; a changed file replaces its previous version.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import zipfile
from pathlib import Path
from typing import Any

from kbe_shared.models import KnowledgeDoc
from sqlalchemy import select

from .chunking import html_to_text

log = logging.getLogger("kbe.library")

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
DOC_EXT = {".docx", ".pdf", ".chm"}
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


async def _chm_help_meta(s) -> dict[str, Any]:
    """path / sha256 of the .chm of the current CATIA Automation help import, if any. "imported" is written when an
    import has finished; without it (interrupted, or replaced API tables) there is no sha256 and it starts again."""
    row = (await s.execute(select(KnowledgeDoc.meta).where(KnowledgeDoc.source.like("chm:%")).limit(1))).first()
    meta = (row[0] or {}) if row else {}
    return {"path": meta.get("path"), "sha256": meta.get("imported")} if row else {}


async def ingest_paths(
    svc,
    s,
    paths: list[str | Path],
    kind: str = "doc",
    progress=None,
    stack: str | None = None,
    *,
    keep: bool = False,
    allow_api_help: bool = True,
    classify=None,
    chm_progress=None,
) -> dict[str, Any]:
    """stack: catia | teamcenter | common (None: Java code -> teamcenter, everything else -> catia).
    keep: a changed file keeps the type, stack, language, authority and enabled switch of its previous version
    (the knowledge-base folder: people edit files, the settings made on the page stay).
    allow_api_help: a .chm that turns out to be the CATIA Automation help may replace the API help import.
    classify: file -> (type, stack) or None each, overriding kind / stack for new files (knowledge-base folder names)."""
    from .chm import chm_text, decompile, import_chm, is_api_help

    files: list[Path] = []
    for p in map(Path, paths):
        files += sorted(f for f in p.rglob("*") if f.suffix.lower() in SUPPORTED) if p.is_dir() else [p]
    added = updated = skipped = 0
    errors: list[str] = []
    work = Path(svc.settings.data_dir) / "chm"
    for i, f in enumerate(files, 1):
        source = str(f.resolve())
        st = f.stat()
        old = (await s.execute(select(KnowledgeDoc).where(KnowledgeDoc.source == source))).scalars().all()
        help_meta = await _chm_help_meta(s) if f.suffix.lower() == ".chm" else {}
        stamps = [d.meta or {} for d in old] + ([help_meta] if help_meta.get("path") == source else [])
        if any(m.get("size") == st.st_size and m.get("mtime") == st.st_mtime for m in stamps):
            skipped += 1
            continue
        raw = f.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        if any(m.get("sha256") == sha for m in stamps):
            for d in old:  # same content, touched file: remember the new time so the next scan is quick
                d.meta = (d.meta or {}) | {"mtime": st.st_mtime, "size": len(raw)}
            skipped += 1
            continue
        try:
            if f.suffix.lower() == ".chm":
                folder = await asyncio.to_thread(decompile, f, work / f"{f.stem}_{sha[:8]}")
                if await asyncio.to_thread(is_api_help, folder):
                    if not allow_api_help:
                        raise PermissionError("这是 CATIA 自动化帮助（API 说明），需要管理员导入")
                    for d in old:
                        await svc.kb.delete_document(s, d.id)
                    await import_chm(svc, s, f, work_dir=work, folder=folder, sha256=sha, progress=chm_progress)
                    updated += bool(help_meta)
                    added += not help_meta
                    continue
                text_, is_code = chm_text(folder), False
                if not text_:
                    raise ValueError("CHM 中没有可读的页面")
            else:
                text_, is_code = read_file(f)
        except Exception as exc:  # noqa: BLE001
            log.exception("import of %s failed", f)
            errors.append(f"{f.name}: {exc}")
            await s.rollback()  # a failed flush would otherwise break every following file
            svc.kb.invalidate()  # it may already hold what was rolled back
            continue
        prev = old[0] if old and keep else None
        for d in old:
            await svc.kb.delete_document(s, d.id)
        f_kind, f_stack = classify(f) if classify else (None, None)
        base = f_kind or kind
        k = prev.kind if prev else ("code" if is_code and base == "doc" else base)
        lang = code_language(f.name) if is_code else None
        doc = await svc.kb.add_document(
            s,
            kind=k,
            title=f.name,
            content=text_,
            source=source,
            origin="import",
            meta={"sha256": sha, "size": len(raw), "mtime": st.st_mtime},
            is_code=is_code,
            language=(prev.language if prev else lang),
            stack=(prev.stack if prev else f_stack or stack or ("teamcenter" if is_code and lang == "tcjava" else None)),
        )
        if prev is not None and doc is not None and (doc.enabled, doc.authority) != (prev.enabled, prev.authority):
            doc.enabled, doc.authority = prev.enabled, prev.authority
            await s.flush()
            await svc.kb.sync_docs(s, [doc.id])
        updated += bool(old)
        added += not old
        if i % 20 == 0:
            await s.commit()
        if progress:
            await progress(i, len(files))
    await s.commit()
    return {"files": len(files), "added": added, "updated": updated, "skipped": skipped, "errors": errors[:50]}
