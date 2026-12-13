"""Prompt templates (Markdown with {placeholders}).

Templates can be overridden without a release: put a file with the same name into
KBE_PROMPT_DIR. That is the main knob for continuous optimisation (A/B against eval/).
Stacks other than CATIA can replace a template with <stack>/<name>.md, and a language with <language>/<name>.md
(e.g. mcppy/generate.md for catia-mcp tools), in KBE_PROMPT_DIR or here. The language wins over the stack.

Versions an admin publishes on the web (prompt_store.py) come first: ``set_published`` puts them here, keyed by
the same relative names (generate.md, csharp/generate.md ...).
"""

from __future__ import annotations

import os
from pathlib import Path

_DIR = Path(__file__).resolve().parent
_published: dict[str, str] = {}  # relative name -> content published on the web


def set_published(templates: dict[str, str]) -> None:
    global _published
    _published = dict(templates)


def builtin_dir() -> Path:
    return _DIR


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def load(name: str, stack: str | None = None, lang: str | None = None) -> str:
    override = os.environ.get("KBE_PROMPT_DIR")
    names = [f"{lang}/{name}.md"] if lang else []
    names += ([f"{stack}/{name}.md"] if stack and stack != "catia" else []) + [f"{name}.md"]
    for rel in names:
        if rel in _published:
            return _published[rel]
        for base in ([Path(override)] if override else []) + [_DIR]:
            if (base / rel).exists():
                return (base / rel).read_text(encoding="utf-8")
    raise FileNotFoundError(f"prompt template {name}.md")


def render(name: str, *, stack: str | None = None, lang: str | None = None, **values: object) -> str:
    return load(name, stack, lang).format_map(_SafeDict({k: str(v) for k, v in values.items()}))
