"""Import the CATIA V5 Automation help (CHM) into the knowledge base.

1. Decompile: Windows ``hh.exe -decompile <out> <file.chm>`` (or give an already extracted folder).
2. Each HTML page -> text. Pages describing an object list their members, either as HTML entries
       <dt class='dtmethod'>Func <span class='objname'>AddNewPad</span>(...) As ...</dt><dd>...</dd>
   (V5Automation.chm, types written by activateLink('Pad','Pad') scripts) or, in older help, as text
       o Func AddNewPad( Sketch iSketch, double iHeight) As Pad
       Creates and returns a new pad ...
   Every member becomes one 'api' chunk "CATIA 文档 Interface.Member" (signature + description +
   parameters + example), and the description fills ``api_members.doc`` where it was empty, so the
   signatures shown to the model carry the official explanation.
3. Pages without that structure are imported as ordinary 'doc' chunks.
Re-importing replaces the previous CHM import (source prefix 'chm:').
"""

from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kbe_shared.models import ApiMember, KnowledgeDoc
from sqlalchemy import select

from .chunking import html_to_text

_MEMBER = re.compile(r"^\s*o\s+(Func|Sub|Property|Function)\s+([A-Za-z_]\w*)\b(.*)$", re.M)
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_CHARSET = re.compile(rb"charset=[\"']?([\w-]+)", re.I)
# V5Automation.chm: one <dt class='dtmethod'> per member; type names are written by scripts
_DT = re.compile(r"<dt\s+class=['\"]dtmethod['\"][^>]*>", re.I)
_LINK_SCRIPT = re.compile(r"<script[^>]*>\s*activateLink(?:Anchor)?\(\s*'([^']*)'.*?</script>", re.I | re.S)
_OBJNAME = re.compile(r"class=['\"]objname['\"][^>]*>\s*([A-Za-z_]\w*)", re.I)
_OBJECT = re.compile(r"getCurrentObjectName\(\)\s*\{\s*return\s*\"(\w+)\"")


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


def _seven_zip() -> str | None:
    found = shutil.which("7z") or shutil.which("7z.exe")
    if not found and sys.platform == "win32":  # pragma: no cover - Windows only
        default = Path(r"C:\Program Files\7-Zip\7z.exe")
        found = str(default) if default.is_file() else None
    return found


def decompile(chm: Path, out: Path) -> Path:
    """Extract a CHM with hh.exe (Windows), falling back to 7-Zip; returns the folder with the HTML files."""
    out.mkdir(parents=True, exist_ok=True)
    if any(out.rglob("*.htm*")):  # extracted before (the folder name carries the file's hash)
        return out
    if sys.platform == "win32":  # pragma: no cover - Windows only
        subprocess.run(["hh.exe", "-decompile", str(out), str(chm)], check=False, timeout=600)
    seven = _seven_zip()
    if not any(out.rglob("*.htm*")) and seven:
        subprocess.run([seven, "x", "-y", f"-o{out}", str(chm)], check=False, capture_output=True, timeout=600)
    if not any(out.rglob("*.htm*")):
        if sys.platform != "win32" and not seven:
            raise RuntimeError("这里无法解开 CHM：需要 Windows（hh.exe）或 7-Zip，或者给出已解开的文件夹")
        raise RuntimeError(f"没能从 {chm.name} 中解出 HTML 页面（hh.exe / 7-Zip 都失败，文件可能损坏或被系统锁定）")
    return out


def is_api_help(folder: Path, min_pages: int = 20) -> bool:
    """The CATIA V5 Automation help: many pages list object members (dtmethod entries or "o Func ...")."""
    pages = 0
    for path in folder.rglob("*.htm*"):
        html = _decode(path.read_bytes())
        if _DT.search(html) or _MEMBER.search(html_to_text(html)):
            pages += 1
            if pages >= min_pages:
                return True
    return False


def chm_text(folder: Path) -> str:
    """An ordinary help file as one Markdown-like text: every page becomes a '# title' section."""
    parts = []
    for path in sorted(folder.rglob("*.htm*")):
        html = _decode(path.read_bytes())
        m = _TITLE.search(html)
        title = re.sub(r"\s+", " ", m.group(1)).strip() if m else path.stem
        text = html_to_text(html).strip()
        if len(text) >= 10:  # skip empty / navigation-only pages
            parts.append(f"# {title or path.stem}\n\n{text}")
    return "\n\n".join(parts)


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
    words = t.split()
    for cand in (t, words[0] if words else "", words[-1] if words else ""):  # "CATGSMIDLItf HybridShapeBlend"
        if cand.lower() in known:
            return cand
    return None


def _html_members(html: str) -> list[MemberDoc]:
    """<dt class='dtmethod'>Kind <span class='objname'>Name</span>(...) As T</dt><dd>description</dd> entries."""
    html = _LINK_SCRIPT.sub(lambda m: m.group(1), html)
    starts = [m.start() for m in _DT.finditer(html)]
    out = []
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else len(html)
        block = html[start:end]
        closed = re.search(r"</article>", block, re.I)  # the last property / method of a section
        block = block[: closed.start()] if closed else block
        name = _OBJNAME.search(block)
        head, *rest = re.split(r"</dt>", block, maxsplit=1, flags=re.I)
        body = rest[0] if rest else ""
        words = re.sub(r"\s+", " ", html_to_text(head)).strip().split(" ", 1)
        if not name or len(words) < 2:
            continue
        sig = re.sub(rf"^{name.group(1)}\s*\(", f"{name.group(1)}(", words[1])
        sig = re.sub(r"\s*,\s*", ", ", re.sub(r"\(\s+", "(", re.sub(r"\s+\)", ")", sig)))
        out.append(MemberDoc(name.group(1), words[0], sig, html_to_text(body).strip()))
    return out


def parse_page(path: Path, known: set[str]) -> Page:
    html = _decode(path.read_bytes())
    m = _TITLE.search(html)
    title = re.sub(r"\s+", " ", m.group(1)).strip() if m else path.stem
    text = html_to_text(html)
    iface = _interface_from_title(title, known) or (path.stem if path.stem.lower() in known else None)
    page = Page(str(path), title, iface, text)
    if _DT.search(html):
        page.members = _html_members(html)
        obj = _OBJECT.search(html)
        if not page.interface and page.members and obj:  # not in the type library (yet): the page names it
            page.interface = obj.group(1)
        return page
    hits = list(_MEMBER.finditer(text))
    for i, h in enumerate(hits):
        end = hits[i + 1].start() if i + 1 < len(hits) else len(text)
        block = text[h.start() : end].strip()
        first, _, rest = block.partition("\n")
        page.members.append(MemberDoc(h.group(2), h.group(1), first.strip()[2:].strip(), rest.strip()))
    return page


def _sha256(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def first_sentence(body: str, limit: int = 240) -> str:
    body = re.sub(r"\s+", " ", body).strip()
    m = re.search(r"^(.+?[.。])(\s|$)", body)
    return (m.group(1) if m else body)[:limit]


async def import_chm(
    svc, s, source: Path, *, work_dir: Path, progress=None, folder: Path | None = None, sha256: str | None = None
) -> dict[str, Any]:
    """source: the .chm file (or an extracted folder); folder: already extracted pages of that file."""
    sha256 = None if source.is_dir() else sha256 or _sha256(source)
    origin = {} if source.is_dir() else {"path": str(source.resolve())}
    if folder is None:
        folder = (
            source
            if source.is_dir()
            else await asyncio.to_thread(decompile, source, work_dir / f"chm_{source.stem}_{sha256[:8]}")
        )
    model = await svc.kb.api_model(s)
    known = {name.lower() for name in model.interfaces}
    old = (await s.execute(select(KnowledgeDoc.id).where(KnowledgeDoc.source.like("chm:%")))).scalars().all()
    for did in old:
        await svc.kb.delete_document(s, did)
    pages = sorted(folder.rglob("*.htm*"))
    members = docs = filled = 0
    for i, path in enumerate(pages, 1):
        page = await asyncio.to_thread(parse_page, path, known)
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
                meta={"interface": iface, "page": page.title, "file": source.name, **origin},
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
                meta={"file": source.name, **origin},
            )
            docs += 1
        if i % 50 == 0:
            await s.commit()
        if progress:
            await progress(i, len(pages))
    if sha256:  # only a finished import counts as known: an interrupted one is started again by the next scan
        for d in (await s.execute(select(KnowledgeDoc).where(KnowledgeDoc.source.like("chm:%")))).scalars():
            d.meta = (d.meta or {}) | {"imported": sha256}
    await s.commit()
    svc.kb._api_model = None  # member docs changed
    return {"pages": len(pages), "members": members, "doc_pages": docs, "api_docs_filled": filled}
