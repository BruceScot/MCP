"""File operations requested by the server, confined to the bridge workdir."""

from __future__ import annotations

import base64
import locale
from pathlib import Path
from typing import Any


class FileOpError(ValueError):
    pass


def safe_path(workdir: Path, rel: str) -> Path:
    if not rel or Path(rel).is_absolute() or rel.startswith(("\\", "/")) or ":" in rel:
        raise FileOpError(f"path must be relative to the workdir: {rel!r}")
    p = (workdir / rel).resolve()
    if workdir != p and workdir not in p.parents:
        raise FileOpError(f"path escapes the workdir: {rel!r}")
    return p


def resolve_encoding(name: str) -> str:
    if name.lower() == "ansi":
        return locale.getpreferredencoding(False) or "utf-8"
    return name


def file_put(workdir: Path, args: dict[str, Any]) -> dict[str, Any]:
    p = safe_path(workdir, args.get("path", ""))
    if "text" in args:
        enc = resolve_encoding(args.get("text_encoding", "utf-8"))
        data = str(args["text"]).replace("\r\n", "\n").replace("\n", "\r\n").encode(enc, errors="replace")
    else:
        data = base64.b64decode(args.get("content_b64", ""))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return {"path": str(p), "bytes": len(data)}


def file_get(workdir: Path, args: dict[str, Any]) -> dict[str, Any]:
    p = safe_path(workdir, args.get("path", ""))
    if not p.is_file():
        return {"exists": False}
    data = p.read_bytes()[: int(args.get("max_bytes", 5_000_000))]
    return {"exists": True, "content_b64": base64.b64encode(data).decode(), "size": p.stat().st_size}
