"""Knowledge grouped by the file it came from, so people see which files the knowledge base holds and can replace
or delete a file as a whole.

* upload  - a file uploaded on the page or ingested by ``kbe-admin ingest`` (one document; key = its path)
* chm     - the CATIA Automation help: every page of the last CHM import (key ``chm:``)
* typelib - the CATIA API type library (key ``typelib``; replaced by importing a new export, never deleted)
* builtin - knowledge the platform ships (key ``builtin:<doc id>``; can be disabled, not deleted)

Text added by hand and knowledge learned from tasks belong to no file.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import KnowledgeChunk, KnowledgeDoc, SystemMeta

BUILTIN_SOURCES = ("builtin", "kbe_lib.json", "java/kbe_lib.json")
CHM = "chm:"
TYPELIB = "typelib"


def file_key(d: KnowledgeDoc) -> str | None:
    src = d.source or ""
    if src.startswith(CHM):
        return CHM
    if src == TYPELIB:
        return TYPELIB
    if src in BUILTIN_SOURCES:
        return f"builtin:{d.id}"
    if d.origin == "import" and src:
        return src
    return None


def file_type(key: str) -> str:
    if key == CHM:
        return "chm"
    if key == TYPELIB:
        return "typelib"
    return "builtin" if key.startswith("builtin:") else "upload"


def where_file(key: str) -> ColumnElement[bool]:
    t = file_type(key)
    if t == "chm":
        return KnowledgeDoc.source.like(f"{CHM}%")
    if t == "builtin":
        return KnowledgeDoc.id == int(key.split(":", 1)[1])
    if t == "typelib":
        return KnowledgeDoc.source == TYPELIB
    return (KnowledgeDoc.source == key) & (KnowledgeDoc.origin == "import")


def _one(values: set[Any]) -> Any:
    return next(iter(values)) if len(values) == 1 else ("mixed" if values else None)


async def list_files(s: AsyncSession) -> list[dict[str, Any]]:
    counts = dict((await s.execute(select(KnowledgeChunk.doc_id, func.count()).group_by(KnowledgeChunk.doc_id))).all())
    groups: dict[str, list[KnowledgeDoc]] = {}
    for d in (await s.execute(select(KnowledgeDoc).order_by(KnowledgeDoc.id))).scalars():
        key = file_key(d)
        if key:
            groups.setdefault(key, []).append(d)
    api = await s.get(SystemMeta, "api")
    api = (api.value or {}) if api else {}
    out = []
    for key, docs in groups.items():
        t = file_type(key)
        first = docs[0]
        meta = first.meta or {}
        size = meta.get("size")
        exists = t == "upload" and Path(key).is_file()
        if t == "upload":
            name = Path(key).name
            size = size if size is not None else (Path(key).stat().st_size if exists else None)
        elif t == "chm":
            name = next(((d.meta or {}).get("file") for d in docs if (d.meta or {}).get("file")), "") or "CATIA 帮助（CHM）"
        elif t == "typelib":
            name = "CATIA API 类型库" + (f"（{api['release']}）" if api.get("release") else "")
        else:
            name = first.title
        enabled = {d.enabled for d in docs}
        created: list[datetime] = [d.created_at for d in docs if d.created_at]
        out.append(
            {
                "key": key,
                "type": t,
                "name": name,
                "path": key if t == "upload" else "",
                "kinds": sorted({d.kind for d in docs}),
                "stack": _one({d.stack or "catia" for d in docs}),
                "language": _one({d.language for d in docs if d.language}),
                "docs": len(docs),
                "doc_id": first.id if len(docs) == 1 else None,
                "chunks": sum(counts.get(d.id, 0) for d in docs),
                "size": size,
                "enabled": "all" if enabled == {True} else "none" if enabled == {False} else "some",
                "created_at": max(created).isoformat() if created else None,
                "complete": bool(api.get("complete")) if t == "typelib" else None,
                "can_download": exists,
                "can_delete": t in ("upload", "chm"),
            }
        )
    order = {"upload": 0, "chm": 1, "typelib": 2, "builtin": 3}
    return sorted(
        out, key=lambda f: (order[f["type"]], -(datetime.fromisoformat(f["created_at"]).timestamp() if f["created_at"] else 0))
    )


async def file_docs(s: AsyncSession, key: str) -> list[KnowledgeDoc]:
    return list((await s.execute(select(KnowledgeDoc).where(where_file(key)).order_by(KnowledgeDoc.id))).scalars().all())


def upload_dir(data_dir: str | Path) -> Path:
    return (Path(data_dir) / "uploads").resolve()


def remove_upload(data_dir: str | Path, key: str) -> None:
    """Delete the stored copy of an uploaded file (files ingested from elsewhere stay where they are)."""
    p = Path(key)
    if file_type(key) == "upload" and p.is_file() and p.resolve().parent == upload_dir(data_dir):
        p.unlink()
