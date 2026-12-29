"""Knowledge kept in git with the stack packages: ``<stack assets>/knowledge/<type folder>/*.md``.

The stack developers edit these files and commit them; after the server pulls the code they are synced into the
knowledge base (at start-up and with every scan of the knowledge-base folder). The type follows from the folder name
(``recipe/`` = 操作配方, same names as the knowledge-base folder), the stack is the package's. Such documents have
origin "repo" and source ``repo:<stack>/<path>`` (independent of where the server is installed); on the page they can
only be read and switched on / off. A file removed from git removes its knowledge.

The code rules of each stack (``rules_*.md``, ``coding_rules.md`` in its assets) are synced the same way as kind
"rule", source ``repo:<stack>/_prompt/<path>``: shown on the page, never retrieved (the prompts carry the whole file
of the language; kb/service.py RETRIEVABLE). They replace the copies seeded once as "KBE 代码约定".
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from kbe_shared.models import KnowledgeDoc
from kbe_shared.stacks import STACKS
from sqlalchemy import select

from .ingest import read_file

PREFIX = "repo:"
ORIGIN = "repo"
READ_ONLY = (
    "这条知识的内容、标题、类型和技术栈来自代码库，请修改代码库中的文件并提交（服务器拉代码后自动生效）；"
    "启用、权威度、语言可以在这里调整"
)
# From the file in git (content, the title line, the folder): read only on the page
GIT_FIELDS = ("title", "kind", "stack")
# Kept in the database only: set by the administrator, carried over when the file changes and is synced again
DB_FIELDS = ("enabled", "authority", "language", "ref_count")
_TITLE = re.compile(r"^\s*(?:#\s+|标题[：:]\s*)(.+?)\s*$", re.M)


def folders() -> list[tuple[str, Path]]:
    """(stack key, knowledge folder) of the installed stack packages that have one."""
    out = []
    for st in STACKS.values():
        if st.assets and (st.assets / "knowledge").is_dir():
            out.append((st.key, (st.assets / "knowledge").resolve()))
    return out


# rule file -> language (not listed: shared by several)
_RULE_LANG = {"rules_csharp.md": "csharp", "rules_vbnet.md": "vbnet", "rules_python.md": "pyauto", "rules_java.md": "tcjava"}


def rule_files(assets: Path) -> list[Path]:
    """The code rule files of a stack's assets (outside its knowledge folder)."""
    return sorted(
        p
        for p in assets.rglob("*.md")
        if (p.name.startswith("rules_") or p.name == "coding_rules.md") and "knowledge" not in p.relative_to(assets).parts
    )


def title_of(text: str, fallback: str) -> str:
    """The '标题：...' line (or the first '# ' heading), else the file name."""
    m = _TITLE.search(text)
    return m.group(1) if m else fallback


def is_repo(d: KnowledgeDoc) -> bool:
    return d.origin == ORIGIN


async def sync(svc, s) -> dict[str, Any]:
    """Bring the knowledge base in line with the files. Returns {files, added, updated, skipped, removed, errors}."""
    from .library import classify, documents  # library imports this module

    have = {
        d.source: d for d in (await s.execute(select(KnowledgeDoc).where(KnowledgeDoc.source.like(f"{PREFIX}%")))).scalars().all()
    }
    seen: set[str] = set()
    files = added = updated = skipped = removed = 0
    errors: list[str] = []
    entries: list[tuple[str, Path, Path, bool]] = []  # (stack, file, folder its path is taken from, code rules)
    for key, folder in folders():
        entries += [(key, f, folder, False) for f in documents(folder)]
    for st in STACKS.values():
        if st.assets and st.assets.is_dir():
            entries += [(st.key, f, st.assets.resolve(), True) for f in rule_files(st.assets.resolve())]
    for key, f, folder, rule in entries:
        files += 1
        source = f"{PREFIX}{key}/{'_prompt/' if rule else ''}{f.relative_to(folder).as_posix()}"
        seen.add(source)
        raw = f.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        old = have.get(source)
        if old is not None and (old.meta or {}).get("sha256") == sha:
            skipped += 1
            continue
        try:
            text, is_code = read_file(f)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{source}: {exc}")
            continue
        kind = "rule" if rule else classify(f, folder)[0] or ("code" if is_code else "doc")
        if old is not None:
            await svc.kb.delete_document(s, old.id)
        doc = await svc.kb.add_document(
            s,
            kind=kind,
            title=title_of(text, f.stem),
            content=text,
            source=source,
            origin=ORIGIN,
            meta={"sha256": sha, "size": len(raw)},
            is_code=is_code,
            stack=key,
            language=_RULE_LANG.get(f.name) if rule else None,
        )
        if old is not None and doc is not None:  # what the administrator set on the page stays
            for field in DB_FIELDS:
                setattr(doc, field, getattr(old, field))
            await s.flush()
            await svc.kb.sync_docs(s, [doc.id])
        updated += old is not None
        added += old is None
    for source, d in have.items():
        if source not in seen:
            await svc.kb.delete_document(s, d.id)
            removed += 1
    # the rule copies seeded once at the first start (stale: edits of the files never reached them)
    old_rules = select(KnowledgeDoc).where(
        KnowledgeDoc.kind == "rule", KnowledgeDoc.source == "builtin", KnowledgeDoc.origin == "import"
    )
    for d in (await s.execute(old_rules)).scalars().all():
        await svc.kb.delete_document(s, d.id)
        removed += 1
    await s.commit()
    return {"files": files, "added": added, "updated": updated, "skipped": skipped, "removed": removed, "errors": errors}
