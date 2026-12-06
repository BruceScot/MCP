"""Import the CATIA V5 Automation help (CHM) into the knowledge base.

1. Decompile: Windows ``hh.exe -decompile <out> <file.chm>`` (or give an already extracted folder).
2. Each HTML page -> text. Pages describing an object list their members as
       o Func AddNewPad( Sketch iSketch, double iHeight) As Pad
       Creates and returns a new pad ...
   Every member becomes one 'api' chunk "CATIA 文档 Interface.Member" (signature + description +
   parameters + example), and the description fills ``api_members.doc`` where it was empty, so the
   signatures shown to the model carry the official explanation.
3. Pages without that structure are imported as ordinary 'doc' chunks.
Re-importing replaces the previous CHM import (source prefix 'chm:').
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import select

from ..models import ApiMember, KnowledgeDoc
from .chunking import html_to_text

_MEMBER = re.compile(r"^\s*o\s+(Func|Sub|Property|Function)\s+([A-Za-z_]\w*)\b(.*)$", re.M)
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_CHARSET = re.compile(rb"charset=[\"']?([\w-]+)", re.I)


@dataclass
class MemberDoc:
    name: str
    kind: str
    signature: str
    body: str


@dataclass
class Page:
    path: str
    title: str
    interface: str | None
    text: str
    members: list[MemberDoc] = field(default_factory=list)


def decompile(chm: Path, out: Path) -> Path:
    """Extract a CHM with hh.exe (Windows) or 7-Zip; returns the folder with the HTML files."""
    out.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":  # pragma: no cover - Windows only
        subprocess.run(["hh.exe", "-decompile", str(out), str(chm)], check=False, timeout=600)
    elif shutil.which("7z"):
        subprocess.run(["7z", "x", "-y", f"-o{out}", str(chm)], check=True, capture_output=True, timeout=600)
    else:
        raise RuntimeError("cannot extract CHM here: run on Windows (hh.exe) or install 7-Zip, or pass the extracted folder")
    if not any(out.rglob("*.htm*")):
        raise RuntimeError(f"no HTML pages extracted from {chm}")
    return out


def _decode(raw: bytes) -> str:
    m = _CHARSET.search(raw[:2000])
    for enc in ([m.group(1).decode()] if m else []) + ["utf-8", "gbk", "latin-1"]:
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("latin-1", "replace")


def _interface_from_title(title: str, known: set[str]) -> str | None:
    t = re.sub(r"\s*\((Object|Collection|Interface|Enumeration)\)\s*$", "", title.strip(), flags=re.I)
    t = re.sub(r"^(Object|Interface|Collection)\s+", "", t, flags=re.I).strip()
    for cand in (t, t.split()[0] if t else ""):
        if cand.lower() in known:
            return cand
    return None


def parse_page(path: Path, known: set[str]) -> Page:
    html = _decode(path.read_bytes())
    m = _TITLE.search(html)
    title = re.sub(r"\s+", " ", m.group(1)).strip() if m else path.stem
    text = html_to_text(html)
    iface = _interface_from_title(title, known) or (path.stem if path.stem.lower() in known else None)
    page = Page(str(path), title, iface, text)
    hits = list(_MEMBER.finditer(text))
    for i, h in enumerate(hits):
        end = hits[i + 1].start() if i + 1 < len(hits) else len(text)
        block = text[h.start() : end].strip()
        first, _, rest = block.partition("\n")
        page.members.append(MemberDoc(h.group(2), h.group(1), first.strip()[2:].strip(), rest.strip()))
    return page


def first_sentence(body: str, limit: int = 240) -> str:
    body = re.sub(r"\s+", " ", body).strip()
    m = re.search(r"^(.+?[.。])(\s|$)", body)
    return (m.group(1) if m else body)[:limit]


async def import_chm(svc, s, source: Path, *, work_dir: Path, progress=None) -> dict[str, Any]:
    folder = source if source.is_dir() else decompile(source, work_dir / f"chm_{source.stem}")
    model = await svc.kb.api_model(s)
    known = {name.lower() for name in model.interfaces}
    old = (await s.execute(select(KnowledgeDoc.id).where(KnowledgeDoc.source.like("chm:%")))).scalars().all()
    for did in old:
        await svc.kb.delete_document(s, did)
    pages = sorted(folder.rglob("*.htm*"))
    members = docs = filled = 0
    for i, path in enumerate(pages, 1):
        page = parse_page(path, known)
        rel = path.relative_to(folder).as_posix()
        if page.interface and page.members:
            iface = model.canonical(page.interface) or page.interface
            chunks = []
            for md in page.members:
                desc = md.body[:2500]
                chunks.append(f"CATIA 文档 {iface}.{md.name}\n{md.kind} {md.signature}\n{desc}".strip())
                row = (
                    await s.execute(select(ApiMember).where(ApiMember.interface == iface, ApiMember.name == md.name))
                ).scalar_one_or_none()
                if row is not None and not row.doc and md.body:
                    row.doc = first_sentence(md.body)
                    filled += 1
            await svc.kb.add_document(
                s,
                kind="api",
                title=f"CATIA 文档 {iface}",
                content="",
                source=f"chm:{rel}",
                origin="import",
                meta={"interface": iface, "page": page.title, "file": source.name},
                chunks=chunks,
            )
            members += len(page.members)
        elif len(page.text) > 80:
            await svc.kb.add_document(
                s,
                kind="doc",
                title=f"CATIA 文档：{page.title}",
                content=page.text,
                source=f"chm:{rel}",
                origin="import",
                meta={"file": source.name},
            )
            docs += 1
        if i % 50 == 0:
            await s.commit()
        if progress:
            await progress(i, len(pages))
    await s.commit()
    svc.kb._api_model = None  # member docs changed
    return {"pages": len(pages), "members": members, "doc_pages": docs, "api_docs_filled": filled}
