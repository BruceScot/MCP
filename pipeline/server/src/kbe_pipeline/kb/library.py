"""The knowledge-base folder: the files in it are the knowledge base.

People work with documents (copy a file into the folder or a subfolder, overwrite it with a new version,
delete it - in Explorer or on the Knowledge page); the platform keeps the knowledge in line:

* new file          -> ingested; type and stack follow from the folder names on its path (``FOLDER_KINDS`` /
                       ``FOLDER_STACKS``, the innermost one wins: ``Teamcenter/规范/x.md`` = Teamcenter rule);
                       otherwise type "doc" (code files "code"), stack CATIA
* changed file      -> re-ingested; the type, stack, language, authority and switch it had stay
* deleted file      -> its knowledge is removed (moving a file to another folder = delete + new file)
* type / stack changed on the page -> the file moves to the matching folder (``placed_path``)

The folder is ``<data dir>/uploads`` (page uploads land there too). It is scanned at start-up, every
``SYNC_INTERVAL_S`` and on demand; unchanged files are recognised by size and modification time.
Files ingested from elsewhere (``kbe-admin ingest <path>``) are not touched by the scan.
"""

from __future__ import annotations

import asyncio
import logging
import re
import subprocess
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from kbe_shared.models import KnowledgeDoc
from sqlalchemy import select

from . import repo
from .files import upload_dir
from .ingest import SUPPORTED, ingest_paths

log = logging.getLogger("kbe.library")
SYNC_INTERVAL_S = 60
# Office lock files, editor / browser temporaries: not documents
_TEMP = re.compile(r"^(~\$|\.~|~)|\.(tmp|part|crdownload|bak)$", re.I)


# Folder name -> type / stack (case-insensitive). Page uploads are stored in these folders too.
FOLDER_KINDS = {
    "规范": "rule",
    "rule": "rule",
    "rules": "rule",
    "案例": "case",
    "case": "case",
    "cases": "case",
    "文档": "doc",
    "doc": "doc",
    "docs": "doc",
    "代码": "code",
    "code": "code",
    "函数库": "funclib",
    "funclib": "funclib",
    "修复经验": "errorfix",
    "errorfix": "errorfix",
    "配方": "recipe",
    "recipe": "recipe",
}
FOLDER_STACKS = {"catia": "catia", "teamcenter": "teamcenter", "tc": "teamcenter", "通用": "common", "common": "common"}
KIND_FOLDER = {
    "rule": "规范",
    "case": "案例",
    "doc": "文档",
    "code": "代码",
    "funclib": "函数库",
    "errorfix": "修复经验",
    "recipe": "配方",
}
STACK_FOLDER = {"teamcenter": "Teamcenter", "common": "通用"}  # CATIA (the default) needs no folder


def classify(path: Path, folder: Path) -> tuple[str | None, str | None]:
    """(type, stack) given by the folder names between the knowledge-base folder and the file."""
    kind = stack = None
    try:
        parts = path.resolve().relative_to(folder).parts[:-1]
    except ValueError:
        return None, None
    for part in parts:
        low = part.strip().lower()
        kind = FOLDER_KINDS.get(low, kind)
        stack = FOLDER_STACKS.get(low, stack)
    return kind, stack


def upload_folder(svc, kind: str, stack: str | None) -> Path:
    """Where a page upload of this type / stack is stored, so that the folder says what the page chose."""
    folder = root(svc)
    if stack in STACK_FOLDER:
        folder = folder / STACK_FOLDER[stack]
    return folder / KIND_FOLDER[kind] if kind in KIND_FOLDER else folder


def placed_path(svc, path: Path, kind: str, stack: str | None) -> Path:
    """Where a file of the folder belongs after its type / stack changed on the page: the convention folders are
    replaced, the person's own subfolders kept (``文档/项目A/x.md`` as a rule -> ``规范/项目A/x.md``)."""
    folder = root(svc)
    own = [p for p in path.resolve().relative_to(folder).parts[:-1] if p.strip().lower() not in FOLDER_KINDS]
    own = [p for p in own if p.strip().lower() not in FOLDER_STACKS]
    return upload_folder(svc, kind, stack).joinpath(*own, path.name)


def root(svc) -> Path:
    return upload_dir(svc.settings.data_dir)


def lock(svc) -> asyncio.Lock:
    """Serialises everything that writes knowledge from files (scan, upload, replace, delete)."""
    return svc.extras.setdefault("library_lock", asyncio.Lock())


LOCK_WAIT = 10  # seconds; an ordinary scan is done long before


@asynccontextmanager
async def exclusive(svc):
    """The lock for a request: an import of the CHM help holds it for minutes, so say so instead of hanging."""
    held = lock(svc)
    try:
        await asyncio.wait_for(held.acquire(), LOCK_WAIT)
    except TimeoutError as exc:
        p = status(svc).get("progress")
        at = f"，CHM 帮助已导入 {p['done']} / {p['total']} 页" if p else ""
        raise HTTPException(409, f"知识库文件夹正在同步{at}，请等同步完成后再操作") from exc
    try:
        yield
    finally:
        held.release()


def inside(path: str | Path, folder: Path) -> bool:
    try:
        return Path(path).resolve().is_relative_to(folder)
    except (OSError, ValueError):
        return False


def documents(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(
        f
        for f in folder.rglob("*")
        if f.is_file()
        and f.suffix.lower() in SUPPORTED
        and not _TEMP.search(f.name)
        and not any(part.startswith(".") for part in f.relative_to(folder).parts)
    )


def status(svc) -> dict[str, Any]:
    return svc.extras.setdefault("library_sync", {"running": False, "at": None, "result": None, "error": None})


async def sync(svc) -> dict[str, Any]:
    """One scan of the folder. Returns {files, added, updated, skipped, removed, errors}."""
    folder = root(svc)
    if not folder.is_dir() or not any(folder.iterdir()):  # a new folder shows its convention in Explorer
        for name in ("规范", "案例", "文档", "代码"):
            (folder / name).mkdir(parents=True, exist_ok=True)
    st = status(svc)
    async with lock(svc):
        st["running"] = True

        async def progress(done: int, total: int) -> None:  # the CHM help takes many minutes: show it moving
            st["progress"] = {"done": done, "total": total}

        try:
            async with svc.sm() as s:
                repo_result = await repo.sync(svc, s)
                if repo_result["added"] or repo_result["updated"] or repo_result["removed"] or repo_result["errors"]:
                    log.info("knowledge from the code repository synced: %s", repo_result)
                result = await ingest_paths(
                    svc, s, documents(folder), keep=True, classify=lambda f: classify(f, folder), chm_progress=progress
                )
                removed = 0
                rows = (await s.execute(select(KnowledgeDoc).where(KnowledgeDoc.origin == "import"))).scalars().all()
                for d in rows:
                    src = (d.meta or {}).get("path") if (d.source or "").startswith("chm:") else d.source
                    if src and inside(src, folder) and not Path(src).is_file():
                        await svc.kb.delete_document(s, d.id)
                        removed += 1
                await s.commit()
            result["removed"] = removed
            result["repo"] = repo_result
            st.update(at=datetime.now(UTC).isoformat(), result=result, error=None)
            if result["added"] or result["updated"] or removed or result["errors"]:
                log.info("knowledge folder synced: %s", result)
            return result
        except Exception as exc:
            st.update(at=datetime.now(UTC).isoformat(), error=str(exc))
            raise
        finally:
            st["running"] = False
            st["progress"] = None


async def run_forever(svc) -> None:
    while True:
        try:
            await sync(svc)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - keep scanning; the error is shown on the page
            log.exception("knowledge folder sync failed")
        await asyncio.sleep(SYNC_INTERVAL_S)


def can_open(svc, client_host: str | None) -> bool:
    """Explorer can be opened only for someone sitting at the server: the local edition, browser on the same PC."""
    return sys.platform == "win32" and svc.settings.local_mode and client_host in ("127.0.0.1", "::1", "localhost")


def open_in_explorer(path: Path) -> None:  # pragma: no cover - Windows only
    """Show the file selected in its folder (or open the folder)."""
    if path.is_dir():
        subprocess.Popen(["explorer.exe", str(path)])
    else:
        subprocess.Popen(f'explorer.exe /select,"{path}"')
