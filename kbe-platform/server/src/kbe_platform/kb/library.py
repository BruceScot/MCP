"""The knowledge-base folder: the files in it are the knowledge base.

People work with documents (copy a file into the folder or a subfolder, overwrite it with a new version,
delete it - in Explorer or on the Knowledge page); the platform keeps the knowledge in line:

* new file          -> ingested (type "doc", code files "code"; change type / stack on the page)
* changed file      -> re-ingested; the type, stack, language, authority and switch set on the page stay
* deleted file      -> its knowledge is removed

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
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from ..models import KnowledgeDoc
from .files import upload_dir
from .ingest import SUPPORTED, ingest_paths

log = logging.getLogger("kbe.library")
SYNC_INTERVAL_S = 60
# Office lock files, editor / browser temporaries: not documents
_TEMP = re.compile(r"^(~\$|\.~|~)|\.(tmp|part|crdownload|bak)$", re.I)


def root(svc) -> Path:
    return upload_dir(svc.settings.data_dir)


def lock(svc) -> asyncio.Lock:
    """Serialises everything that writes knowledge from files (scan, upload, replace, delete)."""
    return svc.extras.setdefault("library_lock", asyncio.Lock())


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
    folder.mkdir(parents=True, exist_ok=True)
    st = status(svc)
    async with lock(svc):
        st["running"] = True
        try:
            async with svc.sm() as s:
                result = await ingest_paths(svc, s, documents(folder), keep=True)
                removed = 0
                rows = (await s.execute(select(KnowledgeDoc).where(KnowledgeDoc.origin == "import"))).scalars().all()
                for d in rows:
                    src = (d.meta or {}).get("path") if (d.source or "").startswith("chm:") else d.source
                    if src and inside(src, folder) and not Path(src).is_file():
                        await svc.kb.delete_document(s, d.id)
                        removed += 1
                await s.commit()
            result["removed"] = removed
            st.update(at=datetime.now(UTC).isoformat(), result=result, error=None)
            if result["added"] or result["updated"] or removed or result["errors"]:
                log.info("knowledge folder synced: %s", result)
            return result
        except Exception as exc:
            st.update(at=datetime.now(UTC).isoformat(), error=str(exc))
            raise
        finally:
            st["running"] = False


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
