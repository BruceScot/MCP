"""Document management: new / open / activate / save / close / list."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Optional

from pydantic import Field

from ..core.errors import DocumentError, SafetyError
from ..core.session import Session, iter_collection, safe_get
from ..registry import tool
from ._types import DocName


def _new(s: Session, kind: str, part_number: str | None) -> dict:
    doc = s.app.Documents.Add(kind)
    out: dict[str, Any] = {"ok": True, "kind": kind.lower()}
    if part_number:
        prod = safe_get(doc, "Product")
        if prod is not None:
            # task 50: the test model of an earlier run was still open and CATIA refuses a part number twice
            # ("The method PartNumber failed"); the next free one with a suffix instead
            for i in range(1, 21):
                wanted = part_number if i == 1 else f"{part_number}_{i}"
                try:
                    prod.PartNumber = wanted
                    break
                except Exception as exc:  # noqa: BLE001 - taken: the next suffix
                    if i == 20:
                        raise DocumentError(f"Part number {part_number!r} cannot be set: {exc}") from exc
            if wanted != part_number:
                out["warnings"] = [f"{part_number!r} is open already; the new document's part number is {wanted!r}."]
            out["part_number"] = wanted
    out["document"] = str(doc.Name)
    return out


@tool("documents", tier="write")
def catia_new_part(
    s: Session, part_number: Annotated[Optional[str], Field(description="Part number (file name on save).")] = None
) -> dict:
    """Create a new CATPart and make it active."""
    return _new(s, "Part", part_number)


@tool("documents", tier="write")
def catia_new_product(
    s: Session, part_number: Annotated[Optional[str], Field(description="Product part number.")] = None
) -> dict:
    """Create a new CATProduct (assembly) and make it active."""
    return _new(s, "Product", part_number)


@tool("documents", tier="read")
def catia_open_document(
    s: Session, path: Annotated[str, Field(description="Absolute path of a CATPart/CATProduct/CATDrawing/STEP...")]
) -> dict:
    """Open a file in CATIA (it becomes the active document)."""
    p = s.check_path(path, for_write=False)
    doc = s.app.Documents.Open(str(p))
    return {"ok": True, "document": str(doc.Name), "kind": s.doc_kind(doc)}


@tool("documents", tier="read")
def catia_list_documents(s: Session) -> dict:
    """List open documents with kind, path and saved state."""
    docs = []
    for d in iter_collection(s.app.Documents):
        docs.append(
            {
                "name": str(d.Name),
                "kind": s.doc_kind(d),
                "path": str(safe_get(d, "FullName", "")),
                "saved": bool(safe_get(d, "Saved", True)),
            }
        )
    active = str(s.app.ActiveDocument.Name) if docs else None
    return {"documents": docs, "active": active}


@tool("documents", tier="read")
def catia_activate_document(s: Session, document: Annotated[str, Field(description="Document name.")]) -> dict:
    """Make an open document the active one (its window comes to the front)."""
    doc = s.find_document(document)
    doc.Activate()
    return {"ok": True, "active": str(doc.Name)}


@tool("documents", tier="write")
def catia_save(s: Session, document: DocName = None) -> dict:
    """Save a document that already has a file. New documents need catia_save_as."""
    doc = s.find_document(document) if document else s.active_document()
    path = str(safe_get(doc, "FullName", ""))
    if not path or ("\\" not in path and "/" not in path):
        raise DocumentError(f"{doc.Name} has never been saved.", hint="Use catia_save_as with a path.")
    s.check_path(path, for_write=False)  # enforces CATIA_MCP_WORKDIR
    doc.Save()
    return {"ok": True, "path": path}


@tool("documents", tier="write")
def catia_save_as(
    s: Session,
    path: Annotated[str, Field(description="Absolute path; the extension must match the document type.")],
    document: DocName = None,
    overwrite: Annotated[bool, Field(description="Replace an existing file (needs 'dangerous' tier).")] = False,
) -> dict:
    """Save a document under a new path."""
    doc = s.find_document(document) if document else s.active_document()
    expected = {"part": ".catpart", "product": ".catproduct", "drawing": ".catdrawing"}.get(s.doc_kind(doc))
    p = s.check_path(path, for_write=True, overwrite=overwrite)
    if expected and p.suffix.lower() != expected:
        raise SafetyError(f"{doc.Name} must be saved with extension {expected}, got {p.suffix!r}.")
    if not p.exists():
        doc.SaveAs(str(p))
        return {"ok": True, "path": str(p), "document": str(doc.Name)}
    if str(safe_get(doc, "FullName", "")).lower() == str(p).lower():  # its own file: a plain save
        doc.Save()
        return {"ok": True, "path": str(p), "document": str(doc.Name)}
    # CATIA's SaveAs refuses to replace an existing file. Move the old one aside instead of deleting it,
    # so a failed save does not lose it.
    backup = p.with_name(p.name + ".bak")
    try:
        p.replace(backup)
    except OSError as exc:
        raise DocumentError(
            f"Cannot replace {p}: {exc}",
            hint="The file may be open in another application; close it and retry.",
        ) from exc
    try:
        doc.SaveAs(str(p))
    except Exception:
        if not p.exists():
            backup.replace(p)
        raise
    backup.unlink(missing_ok=True)
    return {"ok": True, "path": str(p), "document": str(doc.Name), "replaced": True}


def _documents_of(s: Session, doc: Any, seen: dict[str, Any]) -> None:
    """``doc`` and every part / sub-assembly document it uses, children first (a product is saved after its parts)."""
    if s.doc_kind(doc) == "product":
        for comp in iter_collection(doc.Product.Products):
            child = safe_get(safe_get(comp, "ReferenceProduct"), "Parent")
            if child is not None and s.doc_kind(child) in ("part", "product") and str(child.Name) not in seen:
                _documents_of(s, child, seen)
    seen.setdefault(str(doc.Name), doc)


@tool("documents", tier="write")
def catia_save_to_folder(
    s: Session,
    folder: Annotated[
        str,
        Field(
            description="Absolute folder on this PC chosen by the user, e.g. D:\\Projects\\Bracket; created if needed."
        ),
    ],
    document: DocName = None,
) -> dict:
    """Save a document into a folder the user chose (Save As): a part as <name>.CATPart; an assembly together with
    every part and sub-assembly it uses, so the folder holds a complete copy. Afterwards CATIA works on the saved files.

    The folder may be outside the work folder. Existing files are never replaced: the call fails and lists them."""
    root = Path(folder)
    if not root.is_absolute():
        raise SafetyError(
            f"Folder {folder!r} is not absolute.", hint="Ask the user for a full path, e.g. D:\\Projects\\X."
        )
    root = root.resolve()
    start = s.find_document(document) if document else s.active_document()
    docs: dict[str, Any] = {}
    _documents_of(s, start, docs)
    targets = [(d, root / name) for name, d in docs.items()]
    taken = [str(p) for d, p in targets if p.exists() and str(safe_get(d, "FullName", "")).lower() != str(p).lower()]
    if taken:
        raise SafetyError(
            f"{len(taken)} file(s) already exist in {root}: " + ", ".join(taken[:10]),
            hint="Choose another (empty) folder; existing files are not replaced.",
        )
    root.mkdir(parents=True, exist_ok=True)
    saved = []
    for d, p in targets:
        if str(safe_get(d, "FullName", "")).lower() == str(p).lower():
            d.Save()
        else:
            d.SaveAs(str(p))
        saved.append(str(p))
    return {"ok": True, "folder": str(root), "document": str(start.Name), "saved": saved}


@tool("documents", tier="write", destructive=True)
def catia_close_document(
    s: Session,
    document: DocName = None,
    discard_changes: Annotated[
        bool, Field(description="Close even if there are unsaved changes (needs 'dangerous' tier).")
    ] = False,
) -> dict:
    """Close a document. Refuses to drop unsaved changes unless discard_changes=true."""
    doc = s.find_document(document) if document else s.active_document()
    name = str(doc.Name)
    if not bool(safe_get(doc, "Saved", True)):
        if not discard_changes:
            raise DocumentError(
                f"{name} has unsaved changes.",
                hint="Save it first, or pass discard_changes=true (needs CATIA_MCP_SAFETY=dangerous).",
            )
        if not s.cfg.tier_allows("dangerous"):
            raise SafetyError("Discarding unsaved changes needs CATIA_MCP_SAFETY=dangerous.")
    doc.Close()
    return {"ok": True, "closed": name}
