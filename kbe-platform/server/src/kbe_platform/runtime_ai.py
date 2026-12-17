"""AI inside a running KBE program: ``Kbe.Ask`` (reasoning), ``Kbe.Look`` (vision on a CATIA capture) and
``Kbe.Agent`` (the model uses catia-mcp on the same CATIA, every model change confirmed by the user).

When the platform starts a program (test run, manual run, tool library run) it issues a run token and passes it with
the server's address to the program as environment variables (``catia_run_program`` ``env``). The program calls
``/api/runtime/*`` with the token; the token belongs to the user at that CATIA and ends with the run. The program
never sees a model address or key. Answers are plain text (first line: status) so a C# 5 program needs no JSON parser.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

TOKEN_TTL_S = 3 * 3600.0  # a run lasts at most an hour; the token ends with the run anyway
ENV_TOKEN = "KBE_RUN_TOKEN"
ENV_SERVER = "KBE_SERVER"


@dataclass
class Grant:
    user_id: int
    node_id: int
    task_id: int | None
    label: str
    expires: float
    messages: list[dict[str, Any]] = field(default_factory=list)  # Kbe.Agent conversation
    pending: dict[str, Any] | None = None  # model change waiting for the user's confirmation


class RunTokens:
    def __init__(self) -> None:
        self._grants: dict[str, Grant] = {}

    def issue(self, user_id: int, node_id: int, task_id: int | None, label: str) -> str:
        now = time.monotonic()
        self._grants = {t: g for t, g in self._grants.items() if g.expires > now}
        token = secrets.token_urlsafe(24)
        self._grants[token] = Grant(user_id, node_id, task_id, label, now + TOKEN_TTL_S)
        return token

    def get(self, token: str) -> Grant | None:
        g = self._grants.get(token or "")
        return g if g and g.expires > time.monotonic() else None

    def revoke(self, token: str) -> None:
        self._grants.pop(token, None)


TOKENS = RunTokens()


def server_url(scheme: str, netloc: str) -> str:
    """The server address as the bridge reached it (its WebSocket URL), for programs on the same PC."""
    return ("https" if scheme in ("wss", "https") else "http") + "://" + netloc


@asynccontextmanager
async def program_env(conn: Any, tool: dict[str, Any] | None, task_id: int | None, label: str) -> AsyncIterator[dict]:
    """Extra ``catia_run_program`` arguments that let the program use the AI during this run (none when the node's
    catia-mcp is older and has no ``env`` parameter)."""
    props = ((tool or {}).get("inputSchema") or {}).get("properties") or {}
    url = getattr(conn, "server_url", "")
    if "env" not in props or not url:
        yield {}
        return
    token = TOKENS.issue(conn.user_id, conn.node_id, task_id, label)
    try:
        yield {"env": {ENV_TOKEN: token, ENV_SERVER: url}}
    finally:
        TOKENS.revoke(token)
