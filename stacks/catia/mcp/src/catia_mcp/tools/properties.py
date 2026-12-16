"""Product properties (part number, revision, ...), user properties and material."""

from __future__ import annotations

import os
from typing import Annotated, Any, Literal, Optional

from pydantic import Field

from ..core import enums
from ..core.errors import DocumentError, ValidationError_
from ..core.session import Session, iter_collection, safe_get
from ..registry import tool

Instance = Annotated[
    Optional[str],
    Field(
        description="Component instance in the active product (e.g. 'Part1.1'). "
        "Default: the active part, or the root product of the active assembly."
    ),
]
_FIELDS = {
    "part_number": "PartNumber",
    "revision": "Revision",
    "definition": "Definition",
    "nomenclature": "Nomenclature",
    "description": "DescriptionRef",
}
_SOURCES = {v: k for k, v in enums.PRODUCT_SOURCES.items()}


def _target(s: Session, instance: str | None) -> Any:
    """The reference product that carries the properties."""
    doc = s.active_document()
    kind = s.doc_kind(doc)
    if instance:
        _, product = s.product_doc()
        for c in iter_collection(product.Products):
            if str(c.Name) == instance:
                return safe_get(c, "ReferenceProduct") or c
        raise DocumentError(f"No component instance {instance!r}.", hint="Use catia_list_components.")
    if kind not in ("part", "product"):
        raise DocumentError("Properties need an active part or product document.")
    return doc.Product


def _read(prod: Any) -> dict[str, Any]:
    out: dict[str, Any] = {k: str(safe_get(prod, attr, "") or "") for k, attr in _FIELDS.items()}
    src = safe_get(prod, "Source")
    out["source"] = _SOURCES.get(int(src), str(src)) if src is not None else None
    user = {}
    props = safe_get(prod, "UserRefProperties")
    if props is not None:
        for p in iter_collection(props):
            name = str(p.Name).rsplit("\\", 1)[-1]
            try:
                user[name] = str(p.ValueAsString())
            except Exception:  # noqa: BLE001
                user[name] = str(safe_get(p, "Value", ""))
    out["user_properties"] = user
    return out


@tool("properties", tier="read")
def catia_get_properties(s: Session, instance: Instance = None) -> dict:
    """Part number, revision, definition, nomenclature, source, description and user properties."""
    prod = _target(s, instance)
    return {"product": str(safe_get(prod, "Name", "")), **_read(prod)}


@tool("properties", tier="write")
def catia_set_properties(
    s: Session,
    instance: Instance = None,
    part_number: Optional[str] = None,
    revision: Optional[str] = None,
    definition: Optional[str] = None,
    nomenclature: Optional[str] = None,
    description: Optional[str] = None,
    source: Optional[Literal["unknown", "made", "bought"]] = None,
    user_properties: Annotated[
        Optional[dict[str, str]],
        Field(description="User-defined string properties to create or change: {name: value}."),
    ] = None,
) -> dict:
    """Set product properties of the active part / product or of a component. Only the given fields change."""
    fields = {
        "part_number": part_number,
        "revision": revision,
        "definition": definition,
        "nomenclature": nomenclature,
        "description": description,
    }
    given = {k: v for k, v in fields.items() if v is not None}
    if not given and source is None and not user_properties:
        raise ValidationError_("Nothing to set.")
    if part_number is not None and not part_number.strip():
        raise ValidationError_("part_number must not be empty.")
    prod = _target(s, instance)
    before = _read(prod)
    for key, value in given.items():
        setattr(prod, _FIELDS[key], value)
    if source is not None:
        prod.Source = enums.PRODUCT_SOURCES[source]
    if user_properties:
        props = prod.UserRefProperties
        existing = {str(p.Name).rsplit("\\", 1)[-1]: p for p in iter_collection(props)}
        for name, value in user_properties.items():
            if name in existing:
                existing[name].Value = value
            else:
                props.CreateString(name, value)
    after = _read(prod)
    changed = {k: [before.get(k), after.get(k)] for k in after if before.get(k) != after.get(k)}
    return {"ok": True, "product": str(safe_get(prod, "Name", "")), "changed": changed}


def _default_catalog(s: Session) -> str:
    startup = str(s.app.SystemService.Environ("CATStartupPath") or "")
    for root in startup.split(";"):
        path = os.path.join(root.strip(), "materials", "Catalog.CATMaterial")
        if root.strip() and os.path.exists(path):
            return path
    raise ValidationError_(
        "No default material catalog found under CATStartupPath.", hint="Pass catalog=<path to .CATMaterial>."
    )


@tool("properties", tier="write")
def catia_apply_material(
    s: Session,
    material: Annotated[str, Field(description="Material name as in the catalog, e.g. 'Steel'.")],
    family: Annotated[Optional[str], Field(description="Catalog family (tab). Default: search every family.")] = None,
    catalog: Annotated[
        Optional[str], Field(description="Absolute path of a .CATMaterial file. Default: CATIA's Catalog.CATMaterial.")
    ] = None,
    body: Annotated[Optional[str], Field(description="Apply to this body only. Default: the whole part.")] = None,
) -> dict:
    """Apply a material from a material catalog to the active part (or one body), linked by copy."""
    doc, part = s.part_doc()
    target_body = s.find(part, body) if body else None
    path = str(s.check_path(catalog, for_write=False)) if catalog else _default_catalog(s)
    cat_doc = s.app.Documents.Open(path)
    try:
        found = None
        names: list[str] = []
        for fam in iter_collection(cat_doc.Families):
            if family and str(fam.Name) != family:
                continue
            for mat in iter_collection(fam.Materials):
                names.append(str(mat.Name))
                if str(mat.Name) == material:
                    found = mat
                    break
            if found is not None:
                break
        if found is None:
            raise ValidationError_(f"Material {material!r} not in the catalog.", hint=f"Available: {names[:60]}")
        manager = part.GetItem("CATMatManagerVBExt")
        if target_body is not None:
            manager.ApplyMaterialOnBody(target_body, found, 0)
        else:
            manager.ApplyMaterialOnPart(part, found, 0)
    finally:
        try:
            cat_doc.Close()
        except Exception:  # noqa: BLE001
            pass
        doc.Activate()
    part.Update()
    return {"ok": True, "material": material, "target": body or str(part.Name), "catalog": path}
