"""Prompt templates (Markdown with {placeholders}).

Templates can be overridden without a release: put a file with the same name into
KBE_PROMPT_DIR. That is the main knob for continuous optimisation (A/B against eval/).
"""

from __future__ import annotations

import os
from pathlib import Path

_DIR = Path(__file__).resolve().parent


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def load(name: str) -> str:
    override = os.environ.get("KBE_PROMPT_DIR")
    if override and (Path(override) / f"{name}.md").exists():
        return (Path(override) / f"{name}.md").read_text(encoding="utf-8")
    return (_DIR / f"{name}.md").read_text(encoding="utf-8")


def render(name: str, **values: object) -> str:
    return load(name).format_map(_SafeDict({k: str(v) for k, v in values.items()}))
