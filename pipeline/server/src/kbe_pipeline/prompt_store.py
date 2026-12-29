"""Prompt templates edited and published on the web (admin only).

The built-in templates are the files in prompts/ (and KBE_PROMPT_DIR, if set). An admin edits a copy (draft) and
publishes it as a new version; published versions take precedence over the files for every new model call. A
published version with no content means "back to the file". Every version is kept, so any earlier one can be
published again. Publishing increments the release epoch, so a second server process picks it up as well.
"""

from __future__ import annotations

import os
import re
import string
from pathlib import Path
from typing import Any

from kbe_shared.models import PromptVersion
from sqlalchemy import func, select

from . import prompts

NAME = re.compile(r"^(?:[a-z0-9_]+/)?[a-z0-9_]+\.md$")


def builtin_names() -> list[str]:
    base = prompts.builtin_dir()
    return sorted(str(p.relative_to(base)).replace("\\", "/") for p in base.rglob("*.md"))


def file_content(name: str) -> tuple[str | None, str]:
    """(content, source) of the file a template falls back to: KBE_PROMPT_DIR first, then the package."""
    override = os.environ.get("KBE_PROMPT_DIR")
    for base, source in ([(Path(override), "override")] if override else []) + [(prompts.builtin_dir(), "builtin")]:
        f = base / name
        if f.is_file():
            return f.read_text(encoding="utf-8"), source
    return None, "none"


def placeholders(text: str) -> set[str]:
    return {field.split(".")[0].split("[")[0] for _, field, _, _ in string.Formatter().parse(text) if field}


def problems(text: str) -> str | None:
    """Format errors that would break rendering (literal braces must be doubled: {{ }})."""
    try:
        list(string.Formatter().parse(text))
    except ValueError as exc:
        return f"花括号不配对：{exc}。正文中的 {{ 和 }} 要写成 {{{{ 和 }}}}"
    return None


async def published(s: Any) -> dict[str, PromptVersion]:
    """Latest published version per template."""
    latest = (
        select(PromptVersion.name, func.max(PromptVersion.version).label("v"))
        .where(PromptVersion.status == "published")
        .group_by(PromptVersion.name)
        .subquery()
    )
    rows = await s.execute(
        select(PromptVersion)
        .join(latest, (PromptVersion.name == latest.c.name) & (PromptVersion.version == latest.c.v))
        .where(PromptVersion.status == "published")
    )
    return {r.name: r for r in rows.scalars()}


async def reload(s: Any) -> int:
    active = {name: row.content for name, row in (await published(s)).items() if row.content is not None}
    prompts.set_published(active)
    return len(active)
