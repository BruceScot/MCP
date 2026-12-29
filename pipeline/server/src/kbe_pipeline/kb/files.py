"""Knowledge grouped by the file it came from, so people see which files the knowledge base holds and can replace
or delete a file as a whole.

* upload  - a file uploaded on the page or ingested by ``kbe-admin ingest`` (one document; key = its path)
* chm     - the CATIA Automation help: every page of the last CHM import (key ``chm:``)
* typelib - the CATIA API type library (key ``typelib``; replaced by importing a new export, never deleted)
* builtin - knowledge the platform ships (key ``builtin:<doc id>``; can be disabled, not deleted)
* repo    - a file kept in git with a stack package (key = its source ``repo:<stack>/<path>``; read-only, see repo.py)

Text added by hand and knowledge learned from tasks belong to no file.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from kbe_shared.models import KnowledgeChunk, KnowledgeDoc, SystemMeta
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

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
    if d.origin in ("import", "repo") and src:
        return src
    return None


def file_type(key: str) -> str:
    if key == CHM:
        return "chm"
    if key == TYPELIB:
        return "typelib"
    if key.startswith("repo:"):
        return "repo"
    return "builtin" if key.startswith("builtin:") else "upload"


def where_file(key: str) -> ColumnElement[bool]:
    t = file_type(key)
    if t == "chm":
        return KnowledgeDoc.source.like(f"{CHM}%")
    if t == "builtin":
        return KnowledgeDoc.id == int(key.split(":", 1)[1])
    if t == "typelib":
        return KnowledgeDoc.source == TYPELIB
    if t == "repo":
        return KnowledgeDoc.source == key
    return (KnowledgeDoc.source == key) & (KnowledgeDoc.origin == "import")


def _one(values: set[Any]) -> Any:
    return next(iter(values)) if len(values) == 1 else ("mixed" if values else None)


def file_path(key: str, docs: list[KnowledgeDoc]) -> str:
    """The file on disk a knowledge file came from ("" when there is none: type library, built-in)."""
    t = file_type(key)
    if t == "upload":
        return key
    if t == "chm":
        return next(((d.meta or {}).get("path") for d in docs if (d.meta or {}).get("path")), "") or ""
    return ""


def _relative(path: str, folder: Path) -> str | None:
    try:
        return Path(path).resolve().relative_to(folder).as_posix()
    except (OSError, ValueError):
        return None


async def list_files(s: AsyncSession, folder: Path | None = None) -> list[dict[str, Any]]:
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
        path = file_path(key, docs)
        exists = bool(path) and Path(path).is_file()
        if t == "upload":
            name = Path(key).name
            size = size if size is not None else (Path(key).stat().st_size if exists else None)
        elif t == "chm":
            name = next(((d.meta or {}).get("file") for d in docs if (d.meta or {}).get("file")), "") or "CATIA 帮助（CHM）"
        elif t == "repo":
            name = key.removeprefix("repo:")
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
                "path": path,  # where the file is (shown on the page; click opens the folder)
                "folder_path": _relative(path, folder) if path and folder else None,  # inside the knowledge folder
                "exists": exists,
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
    order = {"upload": 0, "repo": 1, "chm": 2, "typelib": 3, "builtin": 4}
    return sorted(
        out, key=lambda f: (order[f["type"]], -(datetime.fromisoformat(f["created_at"]).timestamp() if f["created_at"] else 0))
    )


async def file_docs(s: AsyncSession, key: str) -> list[KnowledgeDoc]:
    return list((await s.execute(select(KnowledgeDoc).where(where_file(key)).order_by(KnowledgeDoc.id))).scalars().all())


def upload_dir(data_dir: str | Path) -> Path:
    return (Path(data_dir) / "uploads").resolve()


def remove_upload(data_dir: str | Path, path: str) -> None:
    """Delete a file of the knowledge-base folder (files ingested from elsewhere stay where they are);
    otherwise the next scan of the folder would bring its knowledge back."""
    p = Path(path) if path else None
    if p is not None and p.is_file() and p.resolve().is_relative_to(upload_dir(data_dir)):
        p.unlink()
