"""What the platform needs from the development pipeline (package kbe_pipeline), and nothing more.

The platform never imports the pipeline: it loads the class registered under the entry point group
``kbe_platform.plugins`` and calls these methods. Without a pipeline installed the platform still starts (logins,
nodes, packages, settings), with the pages and commands of the pipeline missing.
"""

from __future__ import annotations

import argparse
import logging
from importlib.metadata import entry_points
from typing import Any

from fastapi import APIRouter

ENTRY_POINT_GROUP = "kbe_platform.plugins"
log = logging.getLogger("kbe")


class ManualRunError(RuntimeError):
    """A program cannot be run on the user's PC now; the message is shown to the user."""


class Plugin:
    # --- life cycle (Services, main.py)
    def build(self, svc: Any) -> None:
        """Set svc.kb and svc.jobs. Called at the end of Services.build, before any database access."""

    async def start(self, svc: Any, start_engine: bool) -> None:
        """The database is ready and the settings of the System page are applied: seed, start background work."""

    async def stop(self, svc: Any) -> None:
        """Stop the background work of start()."""

    async def close(self, svc: Any) -> None:
        """Release what build() opened."""

    def llm_changed(self, svc: Any) -> None:
        """svc.llm is a new gateway."""

    async def reload(self, s: Any) -> None:
        """Another process released something (nodes/updates.py): read the published prompts again."""

    # --- web and command line
    def routers(self) -> list[tuple[APIRouter, str]]:
        """(router, permission needed for all of it, see permissions.py); "" = each route checks itself."""
        return []

    def add_commands(self, sub: argparse._SubParsersAction) -> None:
        """Add kbe-admin commands. Each parser sets ``run`` (async, called with svc, session, args) or
        ``standalone`` (called with args, needs no database)."""

    async def init_db(self, svc: Any, s: Any) -> Any:
        """First content of a new database (kbe-admin init-db)."""
        return {}

    # --- tool library
    def language(self, key: str) -> tuple[str, bool]:
        """(technology stack, whether a published tool in this language can be started from the web)."""
        return "catia", False

    async def run_release(self, svc: Any, s: Any, release: Any, user: Any) -> dict[str, Any]:
        """Run a published tool on the user's own CATIA; raises ManualRunError."""
        raise ManualRunError("没有安装流水线，不能运行工具")


def load() -> Plugin:
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        return ep.load()()
    log.error("kbe-pipeline is not installed: only the platform functions are available (pip install pipeline/server)")
    return Plugin()
