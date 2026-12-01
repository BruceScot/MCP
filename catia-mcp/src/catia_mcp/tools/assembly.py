"""Assembly design: components, positions and constraints.

Assembly references use CATIA's path syntax, built for you from an instance
name and an element name *inside that part*: element must be the tree name of a
plane, axis, point or published element ('Plane.1', 'Axis_Main'). Publishing
the faces you constrain (or adding reference planes) keeps assemblies robust.
"""

from __future__ import annotations

import math
from typing import Annotated, Any, Literal, Optional

from pydantic import Field

from ..core import enums
from ..core.com import describe_exception
from ..core.errors import DocumentError, ValidationError_
from ..core.session import Session, iter_collection, safe_get
from ..registry import tool


def _instance(product: Any, name: str) -> Any:
    for c in iter_collection(product.Products):
        if str(c.Name) == name:
            return c
    names = [str(c.Name) for c in iter_collection(product.Products)]
    raise DocumentError(f"No component instance {name!r}.", hint=f"Instances: {names}")


def _position(s: Session, comp: Any) -> dict[str, list[float]] | None:
    try:
        c = s.vbs_array(comp.Position, "GetComponents", 12)
    except Exception:  # noqa: BLE001
        return None
    return {"x_axis": list(c[0:3]), "y_axis": list(c[3:6]), "z_axis": list(c[6:9]), "origin": list(c[9:12])}


@tool("assembly", tier="read")
def catia_list_components(s: Session) -> dict:
    """Components of the active product with part numbers, files and positions (mm)."""
    _, product = s.product_doc()
    out = []
    for c in iter_collection(product.Products):
        ref_doc = safe_get(safe_get(c, "ReferenceProduct"), "Parent")
        out.append(
            {
                "instance": str(c.Name),
                "part_number": str(safe_get(c, "PartNumber", "")),
                "file": str(safe_get(ref_doc, "FullName", "")) if ref_doc is not None else None,
                "position": _position(s, c),
            }
        )
    return {"product": str(product.Name), "components": out}


@tool("assembly", tier="write")
def catia_add_components(
    s: Session,
    paths: Annotated[list[str], Field(min_length=1, description="Absolute paths of CATPart/CATProduct files.")],
) -> dict:
    """Insert existing files as components of the active product."""
    _, product = s.product_doc()
    files = [str(s.check_path(p, for_write=False)) for p in paths]
    before = {str(c.Name) for c in iter_collection(product.Products)}
    product.Products.AddComponentsFromFiles(files, "All")
    added = [str(c.Name) for c in iter_collection(product.Products) if str(c.Name) not in before]
    return {"ok": True, "added_instances": added}


@tool("assembly", tier="write")
def catia_add_new_part(
    s: Session, part_number: Annotated[str, Field(min_length=1, description="Part number of the new part.")]
) -> dict:
    """Create a new empty part inside the active product."""
    _, product = s.product_doc()
    comp = product.Products.AddNewComponent("Part", part_number)
    return {"ok": True, "instance": str(comp.Name), "part_number": str(comp.PartNumber)}


def _unit(v: list[float], label: str) -> list[float]:
    n = math.sqrt(sum(x * x for x in v))
    if n < 1e-12:
        raise ValidationError_(f"{label} must not be the zero vector.")
    return [x / n for x in v]


@tool("assembly", tier="write")
def catia_set_position(
    s: Session,
    instance: Annotated[str, Field(description="Component instance name, e.g. 'Part2.1'.")],
    origin: Annotated[list[float], Field(min_length=3, max_length=3, description="[x,y,z] mm.")],
    x_axis: Annotated[list[float], Field(min_length=3, max_length=3)] = [1.0, 0.0, 0.0],  # noqa: B006
    y_axis: Annotated[list[float], Field(min_length=3, max_length=3)] = [0.0, 1.0, 0.0],  # noqa: B006
) -> dict:
    """Place a component absolutely: its local axes and origin in the product frame.

    Constraints, if any, win at the next update.
    """
    _, product = s.product_doc()
    comp = _instance(product, instance)
    xa, ya = _unit(x_axis, "x_axis"), _unit(y_axis, "y_axis")
    if abs(sum(a * b for a, b in zip(xa, ya, strict=True))) > 1e-6:
        raise ValidationError_("x_axis and y_axis must be perpendicular.")
    za = [xa[1] * ya[2] - xa[2] * ya[1], xa[2] * ya[0] - xa[0] * ya[2], xa[0] * ya[1] - xa[1] * ya[0]]
    comp.Position.SetComponents(xa + ya + za + list(origin))
    return {"ok": True, "instance": instance, "position": _position(s, comp)}


def _ref(product: Any, instance: str, element: str | None) -> Any:
    root = str(product.Name)
    if element is None:  # the component itself (for fix)
        return product.CreateReferenceFromName(f"{root}/{instance}/!{root}/{instance}/")
    return product.CreateReferenceFromName(f"{root}/{instance}/!{element}")


@tool("assembly", tier="write")
def catia_add_constraint(
    s: Session,
    kind: Literal["fix", "coincidence", "offset", "angle"],
    instance1: Annotated[str, Field(description="First component instance.")],
    element1: Annotated[Optional[str], Field(description="Element in instance1 (not used for fix).")] = None,
    instance2: Optional[str] = None,
    element2: Optional[str] = None,
    value: Annotated[Optional[float], Field(description="Offset (mm) or angle (deg).")] = None,
) -> dict:
    """Assembly constraint between elements (planes, axes, points, published faces) of two components.

    fix: instance1 only. coincidence/offset/angle: instance1+element1 and instance2+element2.
    """
    _, product = s.product_doc()
    _instance(product, instance1)
    csts = product.Connections("CATIAConstraints")
    if kind == "fix":
        cst = csts.AddMonoEltCst(enums.CST_REFERENCE, _ref(product, instance1, None))
    else:
        if not (element1 and instance2 and element2):
            raise ValidationError_(f"{kind} needs element1, instance2 and element2.")
        if kind in ("offset", "angle") and value is None:
            raise ValidationError_(f"{kind} needs value.")
        _instance(product, instance2)
        r1 = _ref(product, instance1, element1)
        r2 = _ref(product, instance2, element2)
        ctype = {"coincidence": enums.CST_ON, "offset": enums.CST_DISTANCE, "angle": enums.CST_ANGLE}[kind]
        cst = csts.AddBiEltCst(ctype, r1, r2)
        if value is not None:
            cst.Dimension.Value = value
    result: dict[str, Any] = {"ok": True, "constraint": str(cst.Name), "kind": kind}
    try:
        product.Update()
    except Exception as exc:  # noqa: BLE001
        result["ok"] = False
        result["update_error"] = describe_exception(exc)
    status = safe_get(cst, "Status")
    if status is not None:
        result["status"] = int(status)  # 0 = OK (catCstStatusOK)
        if int(status) != 0:
            result["ok"] = False
            result["warning"] = "Constraint is not satisfied (status != 0); check orientation and references."
    return result
