"""Assembly design: components, positions and constraints.

Assembly references use CATIA's path syntax, built for you from an instance
name and an element name *inside that part*: element must be the tree name of a
plane, axis, point or published element ('Plane.1', 'Axis_Main'). Publishing
the faces you constrain (or adding reference planes) keeps assemblies robust.
"""

from __future__ import annotations

import math
from typing import Annotated, Any, Literal, Optional, Union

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
    """Components of the active product with part numbers, files and positions (mm).

    Returns 'product' and 'components' [{instance, part_number, file, position {origin, x_axis, y_axis, z_axis}}].
    """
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
    """Create a new empty part inside the active product.

    Part tools (sketch, pad, points ...) then build in this new part until another component is edited
    (catia_edit_component) or another document is made active.
    """
    doc, product = s.product_doc()
    comp = product.Products.AddNewComponent("Part", part_number)
    _edit(s, doc, comp)
    return {"ok": True, "instance": str(comp.Name), "part_number": str(comp.PartNumber), "editing": str(comp.Name)}


def _edit(s: Session, product_doc: Any, comp: Any) -> None:
    part_doc = safe_get(safe_get(comp, "ReferenceProduct"), "Parent")
    if part_doc is None or s.doc_kind(part_doc) != "part":
        raise DocumentError(f"Component {comp.Name} is not a part.", hint="Only part components can be edited.")
    s.editing = (str(product_doc.Name), part_doc)


@tool("assembly", tier="write")
def catia_edit_component(
    s: Session, instance: Annotated[str, Field(description="Part component instance, e.g. 'Part2.1'.")]
) -> dict:
    """Edit a part component of the active product: part tools (sketch, pad, points ...) then build in that part
    (its own coordinates, before the component's position) until another component is edited or another document
    is made active."""
    doc, product = s.product_doc()
    comp = _instance(product, instance)
    _edit(s, doc, comp)
    return {"ok": True, "editing": instance, "document": str(s.editing[1].Name) if s.editing else None}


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


def _rotation(axis: list[float], angle_deg: float) -> list[list[float]]:
    """Rotation matrix (right-hand rule) about a unit axis."""
    x, y, z = _unit(axis, "rotation_axis")
    a = math.radians(angle_deg)
    c, s_, t = math.cos(a), math.sin(a), 1 - math.cos(a)
    return [
        [t * x * x + c, t * x * y - s_ * z, t * x * z + s_ * y],
        [t * x * y + s_ * z, t * y * y + c, t * y * z - s_ * x],
        [t * x * z - s_ * y, t * y * z + s_ * x, t * z * z + c],
    ]


def _apply(m: list[list[float]], v: list[float]) -> list[float]:
    return [sum(m[i][j] * v[j] for j in range(3)) for i in range(3)]


AXES = {"x": [1.0, 0.0, 0.0], "y": [0.0, 1.0, 0.0], "z": [0.0, 0.0, 1.0]}
Vec3 = Annotated[list[float], Field(min_length=3, max_length=3)]


@tool("assembly", tier="write")
def catia_move_component(
    s: Session,
    instance: Annotated[str, Field(description="Component instance name, e.g. 'Part2.1'.")],
    translation: Annotated[Vec3, Field(description="[dx,dy,dz] mm in the product frame.")] = [0.0, 0.0, 0.0],  # noqa: B006
    rotation_axis: Annotated[
        Union[Literal["x", "y", "z"], Vec3], Field(description="Product axis 'x'|'y'|'z' or a [dx,dy,dz] vector.")
    ] = "z",
    angle: Annotated[float, Field(description="Rotation angle in degrees (right-hand rule); 0 = no rotation.")] = 0.0,
    center: Annotated[
        Optional[Vec3], Field(description="Point the rotation axis passes through. Default: the component origin.")
    ] = None,
) -> dict:
    """Move a component relative to where it is: rotate about an axis, then translate.

    Constraints, if any, win at the next update. Use catia_set_position for an absolute placement.
    """
    if not any(translation) and not angle:
        raise ValidationError_("Nothing to do: give a translation and/or a non-zero angle.")
    _, product = s.product_doc()
    comp = _instance(product, instance)
    pos = _position(s, comp)
    if pos is None:
        raise DocumentError(f"Cannot read the position of {instance!r}.")
    axes = [pos["x_axis"], pos["y_axis"], pos["z_axis"]]
    origin = pos["origin"]
    if angle:
        rot = _rotation(AXES[rotation_axis] if isinstance(rotation_axis, str) else rotation_axis, angle)
        c = list(center) if center is not None else origin
        axes = [_apply(rot, a) for a in axes]
        origin = [
            ci + di for ci, di in zip(c, _apply(rot, [o - ci for o, ci in zip(origin, c, strict=True)]), strict=True)
        ]
    origin = [o + d for o, d in zip(origin, translation, strict=True)]
    comp.Position.SetComponents(axes[0] + axes[1] + axes[2] + origin)
    return {"ok": True, "instance": instance, "before": pos, "after": _position(s, comp)}


def _load_shapes(product: Any) -> None:
    """Activate every component's shape representation; measurement and clash results are empty until then."""
    for comp in iter_collection(product.Products):
        try:
            comp.ActivateDefaultShape()
        except Exception:  # noqa: BLE001 - component without a shape representation
            pass
    product.Update()


def _component_ref(product: Any, instance: str, element: str | None) -> Any:
    _instance(product, instance)
    return _ref(product, instance, element)


@tool("measure", tier="read")
def catia_measure_components(
    s: Session,
    instance1: Annotated[str, Field(description="First component instance, e.g. 'Part1.1'.")],
    instance2: Annotated[str, Field(description="Second component instance.")],
    element1: Annotated[
        Optional[str], Field(description="Element inside instance1 (plane, point, published face). Default: whole.")
    ] = None,
    element2: Annotated[
        Optional[str], Field(description="Element inside instance2. Default: the whole component.")
    ] = None,
) -> dict:
    """Assembly: minimum distance (mm) between two components or elements of them; angle when both are planar/linear.

    Distance 0 means touching or interfering: use catia_check_interference to tell which.
    Returns 'a', 'b', 'distance_mm' and 'angle_deg' (when an angle applies).
    """
    doc, product = s.product_doc()
    _load_shapes(product)
    r1 = _component_ref(product, instance1, element1)
    r2 = _component_ref(product, instance2, element2)
    m = s.spa(doc).GetMeasurable(r1)
    out: dict[str, Any] = {"a": [instance1, element1], "b": [instance2, element2]}
    out["distance_mm"] = round(float(m.GetMinimumDistance(r2)), 6)
    if element1 and element2:
        try:
            out["angle_deg"] = round(float(m.GetAngleBetween(r2)), 6)
        except Exception:  # noqa: BLE001 - no angle between these element types
            pass
    return out


@tool("measure", tier="read")
def catia_measure_component(
    s: Session,
    instance: Annotated[str, Field(description="Component instance name, e.g. 'Part1.1'.")],
) -> dict:
    """Assembly: volume, wet area, mass and centre of gravity of one component (product frame).

    Returns 'instance', 'position', 'volume_mm3', 'area_mm2', 'mass_kg' and 'center_of_gravity' [x, y, z].
    """
    _, product = s.product_doc()
    comp = _instance(product, instance)
    try:
        comp.ActivateDefaultShape()  # Analyze reads zero until the shape representation is loaded
    except Exception:  # noqa: BLE001 - component without a shape representation
        pass
    an = comp.Analyze
    out: dict[str, Any] = {"instance": instance, "position": _position(s, comp)}
    for key, attr in (("volume_mm3", "Volume"), ("area_mm2", "WetArea"), ("mass_kg", "Mass")):
        v = safe_get(an, attr)
        if v is not None:
            out[key] = round(float(v), 6)
    try:
        out["center_of_gravity"] = [round(v, 4) for v in s.vbs_array(an, "GetGravityCenter", 3)]
    except Exception:  # noqa: BLE001
        pass
    return out


@tool("assembly", tier="read")
def catia_check_interference(
    s: Session,
    group1: Annotated[
        Optional[list[str]],
        Field(description="Instances to check against group2. Default: every component against every other."),
    ] = None,
    group2: Annotated[Optional[list[str]], Field(description="Second group (needed with group1).")] = None,
    clearance: Annotated[
        float, Field(ge=0, description="Also report pairs closer than this (mm). 0 = clashes and contacts only.")
    ] = 0.0,
    max_conflicts: Annotated[int, Field(ge=1, le=1000)] = 200,
    keep: Annotated[
        bool,
        Field(
            description="Keep the clash object and its groups in the product (e.g. to inspect them in DMU) "
            "instead of deleting them."
        ),
    ] = False,
) -> dict:
    """Assembly clash analysis (DMU Space Analysis): clashes, contacts and clearance violations between components.

    Each interfering pair is reported once. By default the temporary clash object and its groups are removed
    afterwards; keep=True leaves them in the product and returns their names.
    Needs a DMU Space Analysis licence.
    Returns 'total', 'counts', 'conflicts' [{type, value_mm, first, second}] and 'truncated'.
    """
    if bool(group1) != bool(group2):
        raise ValidationError_("Give both group1 and group2, or neither (all components).")
    _, product = s.product_doc()
    _load_shapes(product)
    clashes = product.GetTechnologicalObject("Clashes")
    groups = product.GetTechnologicalObject("Groups")
    made: list[Any] = []
    clash = clashes.Add()
    try:
        g1, g2 = groups.Add(), groups.Add()
        made.extend([g1, g2])
        if group1 and group2:
            for g, names in ((g1, group1), (g2, group2)):
                for n in names:
                    g.AddExplicit(_instance(product, n))
        else:
            for comp in iter_collection(product.Products):
                g1.AddExplicit(comp)
                g2.AddExplicit(comp)
        clash.FirstGroup = g1
        clash.SecondGroup = g2
        # R34 only computes with BETWEEN_ALL; the group pair still restricts the checked pairs
        # (live-verified: BETWEEN_TWO yields no conflicts, and no groups yields none either).
        clash.ComputationType = enums.CLASH_BETWEEN_ALL
        if clearance > 0:
            clash.InterferenceType = enums.CLASH_CLEARANCE
            clash.Clearance = clearance
        else:
            clash.InterferenceType = enums.CLASH_CONTACT
        clash.Compute()
        items = []
        seen: set[frozenset[str]] = set()
        for c in iter_collection(clash.Conflicts):
            first = str(safe_get(safe_get(c, "FirstProduct"), "Name", "?"))
            second = str(safe_get(safe_get(c, "SecondProduct"), "Name", "?"))
            key = frozenset((first, second))
            if key in seen:  # overlapping groups yield each ordered pair twice
                continue
            seen.add(key)
            items.append(
                {
                    "type": enums.CONFLICT_TYPES.get(int(safe_get(c, "Type", -1)), str(safe_get(c, "Type"))),
                    "value_mm": round(float(safe_get(c, "Value", 0.0)), 4),
                    "first": first,
                    "second": second,
                }
            )
    finally:
        if not keep:
            _remove_quietly(clashes, clash)
            for g in made:
                _remove_quietly(groups, g)
    counts = {k: sum(1 for i in items if i["type"] == k) for k in ("clash", "contact", "clearance")}
    out = {
        "ok": True,
        "total": len(items),
        "counts": counts,
        "conflicts": items[:max_conflicts],
        "truncated": len(items) > max_conflicts,
        "note": "value_mm is negative for clashes and positive for clearance gaps; clash depth is CATIA's "
        "mesh-sampled estimate, not the exact geometric overlap.",
    }
    if keep:
        out["clash"] = str(safe_get(clash, "Name", ""))
        out["groups"] = [str(safe_get(g, "Name", "")) for g in made]
    return out


def _remove_quietly(coll: Any, obj: Any) -> None:
    try:
        coll.Remove(str(obj.Name))
    except Exception:  # noqa: BLE001 - cleanup only
        pass
