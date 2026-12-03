"""Document management: new / open / activate / save / close / list."""

from __future__ import annotations

from typing import Annotated, Optional

from pydantic import Field

from ..core.errors import DocumentError, SafetyError
from ..core.session import Session, iter_collection, safe_get
from ..registry import tool
from ._types import DocName


def _new(s: Session, kind: str, part_number: str | None) -> dict:
    doc = s.app.Documents.Add(kind)
    if part_number:
        prod = safe_get(doc, "Product")
        if prod is not None:
            prod.PartNumber = part_number
    return {"ok": True, "document": str(doc.Name), "kind": kind.lower()}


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
