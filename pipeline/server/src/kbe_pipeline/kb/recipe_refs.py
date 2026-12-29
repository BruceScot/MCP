"""Reference programs of operation recipes (designer 12-23).

A recipe is run through the pipeline once (a requirement drafted from it, marked ``recipe_ref`` in its task); the
version that passed its CATIA test and was published is kept as the recipe's reference program. Later tasks that
retrieve the recipe get it next to the recipe: the whole program when code is generated or repaired, its library
calls in order when the approach and the plan are made.

Kept in a folder on the server, not in the database or the repository, while the scheme may still change:
``<data_dir>/recipe_refs/<recipe>/<language>.<ext>`` with ``<language>.json`` beside it (the recipe's and the
library's fingerprints at the time, the task, the release). A reference is "stale" when the recipe or the library
has changed since; it is still given, with that said.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kbe_shared.models import KnowledgeDoc

EXT = {"csharp": "cs", "vbnet": "vb", "pyauto": "py", "catscript": "CATScript", "vba": "bas", "java": "java"}
LIB_ASSETS = {"csharp": ("dotnet/KbeLib.cs", "dotnet/KbeRuntime.cs"), "vbnet": ("dotnet/KbeLib.cs", "dotnet/KbeRuntime.cs")}
FULL_STAGES = ("generate", "repair")
MAX_FULL = 2  # whole programs in one prompt; the rest as call lists
_CALL = re.compile(r"\bKbe\.(\w+)\s*\(")


def root(settings: Any) -> Path:
    return Path(settings.data_dir) / "recipe_refs"


def key(doc: KnowledgeDoc) -> str:
    """Folder name: the repository path of a recipe kept in git (stable across re-syncs), else the document id."""
    src = (doc.source or "").removeprefix("repo:")
    base = Path(src).stem if doc.origin == "repo" and src else f"doc{doc.id}"
    return re.sub(r"[^\w.-]+", "_", base)[:80] or f"doc{doc.id}"


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def library_fingerprint(language: str) -> str | None:
    names = LIB_ASSETS.get(language)
    if not names:
        return None
    from kbe_shared import stacks

    paths = [stacks.asset(n) for n in names]
    return fingerprint("".join(p.read_text(encoding="utf-8-sig") for p in paths if p.exists()))


def save(settings: Any, doc: KnowledgeDoc, recipe_text: str, language: str, code: str, meta: dict[str, Any]) -> Path:
    folder = root(settings) / key(doc)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{language}.{EXT.get(language, 'txt')}"
    path.write_text(code, encoding="utf-8")
    info = {
        "recipe_id": doc.id,
        "recipe_title": doc.title,
        "recipe_fingerprint": fingerprint(recipe_text),
        "library_fingerprint": library_fingerprint(language),
        "language": language,
        "saved_at": datetime.now(UTC).isoformat(timespec="seconds"),
        **meta,
    }
    (folder / f"{language}.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def load(settings: Any, doc: KnowledgeDoc, recipe_text: str, language: str) -> dict[str, Any] | None:
    """{code, info, stale: [reasons]} or None when the recipe has no reference program in this language."""
    folder = root(settings) / key(doc)
    path = folder / f"{language}.{EXT.get(language, 'txt')}"
    if not path.exists():
        return None
    try:
        info = json.loads((folder / f"{language}.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        info = {}
    stale = []
    if info.get("recipe_fingerprint") != fingerprint(recipe_text):
        stale.append("配方在参考程序生成后改过")
    lib = library_fingerprint(language)
    if lib and info.get("library_fingerprint") != lib:
        stale.append("函数库在参考程序生成后改过")
    return {"code": path.read_text(encoding="utf-8-sig"), "info": info, "stale": stale}


def listing(settings: Any, doc: KnowledgeDoc, recipe_text: str) -> list[dict[str, Any]]:
    """The recipe's reference programs for the knowledge page (without the code)."""
    out = []
    for lang in EXT:
        ref = load(settings, doc, recipe_text, lang)
        if ref is not None:
            out.append({"language": lang, **{k: ref["info"].get(k) for k in ("task_id", "release", "saved_at")},
                        "stale": ref["stale"], "lines": ref["code"].count("\n") + 1})  # fmt: skip
    return out


def calls(code: str) -> list[str]:
    """The Kbe library calls of a program, in order, each once."""
    return list(dict.fromkeys(_CALL.findall(code)))


def tool_section(name: str, version: int, language: str, code: str, full: bool) -> str:
    """A published tool the requirement asked to reuse (designer 12-23), given like a recipe's reference program."""
    head = f"### 【参考已发布工具｜CATIA 中测试通过】{name} v{version}（{language}）"
    if full:
        return f"{head}\n```\n{code.strip()}\n```"
    names = calls(code)
    return f"{head}\n调用的库函数（按顺序）：{'、'.join('Kbe.' + n for n in names) if names else '（没有 Kbe 调用）'}"


def section(title: str, ref: dict[str, Any], full: bool) -> str:
    """The reference program as a prompt section under its recipe (how to use it: the stage prompts)."""
    note = f"（{'；'.join(ref['stale'])}，以配方和当前函数库为准）" if ref["stale"] else ""
    head = f"### 【配方参考程序｜CATIA 中测试通过】{title}{note}\n"
    if not full:
        return head + "调用的库函数（按顺序）：" + "、".join(f"Kbe.{c}" for c in calls(ref["code"]))
    return head + f"```\n{ref['code']}\n```"
