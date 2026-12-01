"""Knowledgeware: parameters and formulas of the active part or product."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional, Union

from pydantic import Field

from ..core.com import describe_exception
from ..core.errors import DocumentError, FeatureError
from ..core.session import Session, iter_collection, type_name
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
