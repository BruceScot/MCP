"""Knowledgeware: parameters and formulas of the active part or product."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional, Union

from pydantic import Field

from ..core.com import describe_exception
from ..core.errors import DocumentError, FeatureError, ValidationError_
from ..core.session import Session, iter_collection, safe_get, type_name
from ..registry import tool


def _owner(s: Session) -> Any:
    doc = s.active_document()
    kind = s.doc_kind(doc)
    if kind == "part":
        return doc.Part
    if kind == "product":
        return doc.Product
    raise DocumentError(f"{doc.Name} is a {kind}; parameters live in parts and products.")


def _find_param(owner: Any, name: str) -> Any:
    params = owner.Parameters
    try:
        return params.Item(name)
    except Exception:  # noqa: BLE001 - try a suffix match on the full path name
        pass
    matches = [p for p in iter_collection(params) if str(p.Name).replace("/", "\\").endswith("\\" + name)]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise DocumentError(f"No parameter {name!r}.", hint="Use catia_list_parameters to see exact names.")
    raise DocumentError(
        f"{name!r} matches {len(matches)} parameters.", hint=f"Use a full name, e.g. {str(matches[0].Name)!r}."
    )


def _value(p: Any) -> str:
    try:
        return str(p.ValueAsString())
    except Exception:  # noqa: BLE001
        return str(getattr(p, "Value", "?"))


@tool("parameters", tier="read")
def catia_list_parameters(
    s: Session,
    contains: Annotated[Optional[str], Field(description="Case-insensitive name filter.")] = None,
    user_only: Annotated[bool, Field(description="Only parameters directly under the part (user parameters).")] = False,
    limit: Annotated[int, Field(ge=1, le=5000)] = 200,
) -> dict:
    """List parameters with their current values (e.g. 'Part1\\PartBody\\Pad.1\\FirstLimit\\Length' = '20mm')."""
    owner = _owner(s)
    out = []
    total = 0
    for p in iter_collection(owner.Parameters):
        name = str(p.Name)
        if contains and contains.lower() not in name.lower():
            continue
        if user_only and name.replace("/", "\\").count("\\") > 1:
            continue
        total += 1
        if len(out) < limit:
            out.append({"name": name, "value": _value(p), "type": type_name(p)})
    return {"owner": str(owner.Name), "matched": total, "parameters": out}


@tool("parameters", tier="write")
def catia_set_parameter(
    s: Session,
    name: Annotated[str, Field(description="Full or trailing name, e.g. 'Pad.1\\FirstLimit\\Length' or 'Width'.")],
    value: Annotated[
        Union[float, str], Field(description="Number in model units (mm, deg) or a string with units like '25mm'.")
    ],
) -> dict:
    """Set a parameter and update. If the update fails the old value is restored."""
    owner = _owner(s)
    p = _find_param(owner, name)
    old = _value(p)
    if isinstance(value, str):
        p.ValuateFromString(value)
    else:
        p.Value = value
    try:
        owner.Update()
    except Exception as exc:  # noqa: BLE001
        p.ValuateFromString(old)
        try:
            owner.Update()
        except Exception:  # noqa: BLE001
            pass
        raise FeatureError(
            f"Update failed with {name}={value!r} ({describe_exception(exc)}); restored {old!r}."
        ) from exc
    return {"ok": True, "name": str(p.Name), "old": old, "new": _value(p)}


@tool("parameters", tier="write")
def catia_create_parameter(
    s: Session,
    name: Annotated[str, Field(min_length=1)],
    kind: Literal["length", "angle", "real", "integer", "string", "boolean"],
    value: Union[float, int, str, bool],
) -> dict:
    """Create a user parameter (length in mm, angle in degrees)."""
    owner = _owner(s)
    params = owner.Parameters
    if kind == "length":
        p = params.CreateDimension(name, "LENGTH", float(value))
    elif kind == "angle":
        p = params.CreateDimension(name, "ANGLE", float(value))
    elif kind == "real":
        p = params.CreateReal(name, float(value))
    elif kind == "integer":
        p = params.CreateInteger(name, int(value))
    elif kind == "string":
        p = params.CreateString(name, str(value))
    else:
        p = params.CreateBoolean(name, bool(value))
    return {"ok": True, "name": str(p.Name), "value": _value(p)}


@tool("parameters", tier="write")
def catia_create_formula(
    s: Session,
    target: Annotated[str, Field(description="Parameter driven by the formula, e.g. 'Pad.1\\FirstLimit\\Length'.")],
    expression: Annotated[str, Field(description="CATIA formula, e.g. 'Width * 2 + 5mm'.")],
    name: Annotated[Optional[str], Field(description="Formula name.")] = None,
) -> dict:
    """Drive a parameter with a formula (Knowledgeware relation) and update."""
    owner = _owner(s)
    p = _find_param(owner, target)
    f = owner.Relations.CreateFormula(name or "", "", p, expression)
    try:
        owner.Update()
    except Exception as exc:  # noqa: BLE001
        removed = False
        try:
            owner.Relations.Remove(str(f.Name))
            owner.Update()
            removed = True
        except Exception:  # noqa: BLE001
            pass
        raise FeatureError(
            f"Update failed with formula {expression!r}: {describe_exception(exc)}."
            + (" The formula was removed." if removed else "")
        ) from exc
    return {"ok": True, "formula": str(f.Name), "target": str(p.Name), "value": _value(p)}


@tool("parameters", tier="read")
def catia_list_relations(s: Session) -> dict:
    """Knowledgeware relations of the active part / product: formulas, rules, checks and design tables.

    Use it to check that a formula or design table was created and what it drives.
    Returns 'relations' [{name, type, expression, comment, active}] (values a relation does not have are null).
    """
    owner = _owner(s)
    out = []
    for r in iter_collection(owner.Relations):
        out.append(
            {
                "name": str(r.Name),
                "type": type_name(r),
                "expression": safe_get(r, "Value"),
                "comment": safe_get(r, "Comment"),
                "active": safe_get(r, "Activated"),
            }
        )
    return {"owner": str(owner.Name), "relations": out}


@tool("parameters", tier="write")
def catia_delete_relation(
    s: Session,
    name: Annotated[str, Field(description="Relation name from catia_list_relations, e.g. 'Formula.1'.")],
) -> dict:
    """Delete a formula, rule, check or design table; the parameters it drove keep their current values."""
    owner = _owner(s)
    names = [str(r.Name) for r in iter_collection(owner.Relations)]
    if name not in names:
        raise DocumentError(f"No relation {name!r}.", hint=f"Relations: {names}")
    owner.Relations.Remove(name)
    return {"ok": True, "deleted": name}


@tool("parameters", tier="write")
def catia_create_design_table(
    s: Session,
    path: Annotated[str, Field(description="Excel (.xls/.xlsx) or tab-separated .txt sheet, absolute path.")],
    associations: Annotated[
        dict[str, str],
        Field(min_length=1, description="Sheet column -> parameter, e.g. {'Length': 'Pad.1\\FirstLimit\\Length'}."),
    ],
    row: Annotated[Optional[int], Field(ge=1, description="Configuration (row) to apply; default: keep row 1.")] = None,
    name: Annotated[Optional[str], Field(description="Design table name.")] = None,
) -> dict:
    """Design table: drive parameters from the columns of a sheet; each row is a configuration of the part.

    Returns 'design_table', 'configurations' (row count, when CATIA reports it) and 'row'.
    """
    owner = _owner(s)
    sheet = s.check_path(path, for_write=False)
    params = {col: _find_param(owner, target) for col, target in associations.items()}
    dt = owner.Relations.CreateDesignTable(name or "DesignTable", "", False, str(sheet))
    try:
        for col, p in params.items():
            dt.AddAssociation(p, col)
        if row is not None:
            dt.Configuration = row
        owner.Update()
    except Exception as exc:  # noqa: BLE001
        try:
            owner.Relations.Remove(str(dt.Name))
            owner.Update()
        except Exception:  # noqa: BLE001
            pass
        raise FeatureError(
            f"Design table on {sheet.name} failed: {describe_exception(exc)}. The table was removed.",
            hint="Column names must match the sheet header exactly; the row must exist.",
        ) from exc
    rows = safe_get(dt, "ConfigurationsNb")
    if row is not None and isinstance(rows, int) and row > rows:
        raise ValidationError_(f"Row {row} does not exist (the sheet has {rows}).")
    return {"ok": True, "design_table": str(dt.Name), "configurations": rows, "row": row or 1}
