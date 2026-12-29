"""Recent operations, for debugging from the nodes page: web requests that change something, bridge connections and
what each CATIA was used for. Kept in memory (newest first, lost on restart); the client's computer name comes from
reverse DNS of its IP address where the network has it."""

from __future__ import annotations

import asyncio
import logging
import socket
from collections import deque
from datetime import UTC, datetime
from typing import Any

log = logging.getLogger("kbe.activity")  # the same lines also go to the server log (kbe-local.log)
_LOG: deque[dict[str, Any]] = deque(maxlen=2000)
_NAMES: dict[str, str] = {}  # IP -> computer name ("" while unknown or not resolvable)


def client_ip(headers: Any, client: Any) -> str:
    """The browser's / bridge's address; behind a reverse proxy the first X-Forwarded-For entry."""
    fwd = (headers.get("x-forwarded-for") or "").split(",")[0].strip()
    return fwd or (client.host if client else "")


def record(kind: str, text: str, *, user: str = "", ip: str = "", host: str = "", ok: bool = True) -> None:
    _LOG.appendleft(
        {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "kind": kind,
            "user": user,
            "ip": ip,
            "host": host,
            "text": text[:1000],
            "ok": ok,
        }
    )
    who = f"{user or '-'}@{ip or '-'}" + (f"({host})" if host else "")
    log.log(logging.INFO if ok else logging.WARNING, "%s %s %s", kind, who, text[:1000])
    if ip and ip not in _NAMES:
        _NAMES[ip] = ""
        try:
            asyncio.get_running_loop().run_in_executor(None, _resolve, ip)
        except RuntimeError:  # no event loop (CLI): no name
            pass


def _resolve(ip: str) -> None:
    try:
        _NAMES[ip] = socket.gethostbyaddr(ip)[0].split(".")[0]
    except OSError:
        pass


def entries(limit: int = 300, q: str = "") -> list[dict[str, Any]]:
    out = []
    q = q.strip().lower()
    for e in _LOG:
        row = {**e, "host": e["host"] or _NAMES.get(e["ip"], "")}
        if q and q not in " ".join(str(v) for v in row.values()).lower():
            continue
        out.append(row)
        if len(out) >= limit:
            break
    return out


def clear() -> None:
    _LOG.clear()
