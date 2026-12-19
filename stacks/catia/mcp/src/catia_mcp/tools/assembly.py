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
from ._types import InstanceList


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


@tool("assembly", tier="write")
def catia_copy_to_component(
    s: Session,
    source_instance: Annotated[str, Field(description="Part component to copy from, e.g. 'Part1.1'.")],
    elements: Annotated[
        list[str], Field(min_length=1, description="Tree names in the source part (surfaces, curves, points, bodies).")
    ],
    target_instance: Annotated[str, Field(description="Part component to paste into.")],
    geo_set: Annotated[str, Field(description="Geometrical set of the target part (created if missing).")] = "Copied",
    link: Annotated[bool, Field(description="Keep a link to the source (As Result With Link).")] = False,
) -> dict:
    """Copy elements from one part of the active product into another part, as result (Paste Special).

    The usual first step of fixture design: take the product's surfaces / edges into the fixture part, then work
    on the copies there (catia_edit_component on the target). Returns the names of the pasted elements.
    """
    doc, product = s.product_doc()
    src_part = _part_of(_instance(product, source_instance))
    dst_part = _part_of(_instance(product, target_instance))
    objs = [s.find(src_part, e) for e in elements]  # all names first: nothing pasted on a typo
    try:
        target = s.find(dst_part, geo_set)
    except DocumentError:
        target = dst_part.HybridBodies.Add()
        target.Name = geo_set
    before = {str(x.Name) for x in iter_collection(target.HybridShapes)}
    sel = doc.Selection
    try:
        sel.Clear()
        for o in objs:
            sel.Add(o)
        sel.Copy()
        sel.Clear()
        sel.Add(target)
        sel.PasteSpecial("CATPrtResult" if link else "CATPrtResultWithOutLink")
    finally:
        sel.Clear()
    try:
        dst_part.Update()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"Pasted, but the target part does not update: {describe_exception(exc)}"}
    pasted = [str(x.Name) for x in iter_collection(target.HybridShapes) if str(x.Name) not in before]
    return {"ok": True, "target": target_instance, "geo_set": geo_set, "pasted": pasted, "link": link}


def _part_of(comp: Any) -> Any:
    part_doc = safe_get(safe_get(comp, "ReferenceProduct"), "Parent")
    if part_doc is None or safe_get(part_doc, "Part") is None:
        raise DocumentError(f"Component {comp.Name} is not a part.")
    return part_doc.Part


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
    axis = AXES[rotation_axis] if isinstance(rotation_axis, str) else rotation_axis
    m = _rotated(pos, axis, angle, list(center) if center is not None else pos["origin"])
    m[9:12] = [o + d for o, d in zip(m[9:12], translation, strict=True)]
    comp.Position.SetComponents(m)
    return {"ok": True, "instance": instance, "before": pos, "after": _position(s, comp)}


def _rotated(pos: dict[str, list[float]], axis: list[float], angle: float, center: list[float]) -> list[float]:
    """Position components (12 values) after rotating `pos` by `angle` degrees about the axis through `center`."""
    axes = [pos["x_axis"], pos["y_axis"], pos["z_axis"]]
    origin = pos["origin"]
    if angle:
        rot = _rotation(axis, angle)
        axes = [_apply(rot, a) for a in axes]
        moved = _apply(rot, [o - c for o, c in zip(origin, center, strict=True)])
        origin = [c + d for c, d in zip(center, moved, strict=True)]
    return axes[0] + axes[1] + axes[2] + list(origin)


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


def _solid_ref(product: Any, instance: str) -> Any:
    """The component's main body, for distances: measured as a whole, a component's reference planes and axis lines
    (infinite, and shared with the other part through a joint) meet the other component's, so the distance reads 0."""
    comp = _instance(product, instance)
    try:
        body = str(comp.ReferenceProduct.Parent.Part.MainBody.Name)  # localized: PartBody / 零件几何体
    except Exception:  # noqa: BLE001 - a sub-assembly or an unloaded part: the whole component
        return _ref(product, instance, None)
    return _ref(product, instance, body)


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

    Without elements the components' main bodies (solids) are measured, not their planes and wireframe.
    Distance 0 means touching or interfering: use catia_check_interference to tell which.
    Returns 'a', 'b', 'distance_mm' and 'angle_deg' (when an angle applies).
    """
    doc, product = s.product_doc()
    _load_shapes(product)
    r1 = _component_ref(product, instance1, element1) if element1 else _solid_ref(product, instance1)
    r2 = _component_ref(product, instance2, element2) if element2 else _solid_ref(product, instance2)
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

    Returns 'instance', 'position', 'volume_mm3', 'area_mm2', 'mass_kg', 'center_of_gravity' [x, y, z]
    and 'inertia_matrix' (3x3 by rows, kg*m2, about the centre of gravity) when CATIA gives it.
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
    try:
        out["inertia_matrix"] = [round(v, 9) for v in s.vbs_array(an, "GetInertia", 9)]
    except Exception:  # noqa: BLE001
        pass
    return out


@tool("assembly", tier="read")
def catia_check_interference(
    s: Session,
    group1: Annotated[
        InstanceList,
        Field(description="Instances to check against group2. Default: every component against every other."),
    ] = None,
    group2: Annotated[InstanceList, Field(description="Second group (needed with group1).")] = None,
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
    Returns 'total', 'counts' {clash, contact, clearance}, 'conflicts' [{type, value_mm, first, second}] and
    'truncated'.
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


@tool("assembly", tier="read")
def catia_list_clashes(s: Session) -> dict:
    """Clash (interference) objects stored in the active product, with the result of their last computation.

    Use it to check that a tool saved its interference analyses. Nothing is recomputed.
    Returns 'clashes' [{name, computation_type, interference_type, clearance_mm, conflicts, counts {clash, contact,
    clearance}}].
    """
    _, product = s.product_doc()
    kinds = {0: "clash", 1: "contact", 2: "clearance"}
    out = []
    for c in iter_collection(product.GetTechnologicalObject("Clashes")):
        counts = {"clash": 0, "contact": 0, "clearance": 0}
        conflicts = list(iter_collection(safe_get(c, "Conflicts"))) if safe_get(c, "Conflicts") is not None else []
        for x in conflicts:
            k = kinds.get(int(safe_get(x, "Type", -1)))
            if k:
                counts[k] += 1
        out.append(
            {
                "name": str(safe_get(c, "Name", "")),
                "computation_type": safe_get(c, "ComputationType"),
                "interference_type": safe_get(c, "InterferenceType"),
                "clearance_mm": safe_get(c, "Clearance"),
                "conflicts": len(conflicts),
                "counts": counts,
            }
        )
    return {"product": str(product.Name), "clashes": out}


@tool("assembly", tier="read")
def catia_list_distances(s: Session) -> dict:
    """Distance analysis objects (DMU Space Analysis) stored in the active product, with their last computed value.

    Use it to check that a tool kept one distance object per step (Kbe.SaveDistance) and that the values are right.
    Nothing is recomputed. Returns 'distances' [{name, value_mm, computation_type, measure_type, first, second}]
    where first / second are the member names of the two groups.
    """
    _, product = s.product_doc()
    try:
        distances = product.GetTechnologicalObject("Distances")
    except Exception as exc:  # noqa: BLE001
        raise DocumentError(
            f"Cannot read the distance analyses of {product.Name!r}: {describe_exception(exc)}",
            hint="Distance analysis needs the DMU Space Analysis (SPA) licence.",
        ) from exc

    def members(group) -> list[str]:
        if group is None:
            return []
        try:
            return [str(safe_get(group.ItemExplicit(i), "Name", "")) for i in range(1, int(group.CountExplicit()) + 1)]
        except Exception:  # noqa: BLE001 - the members are not exposed on every version
            return []

    out = []
    for d in iter_collection(distances):
        value = safe_get(d, "Value")
        out.append(
            {
                "name": str(safe_get(d, "Name", "")),
                "value_mm": None if value is None else round(float(value), 4),
                "computation_type": safe_get(d, "ComputationType"),
                "measure_type": safe_get(d, "MeasureType"),
                "first": members(safe_get(d, "FirstGroup")),
                "second": members(safe_get(d, "SecondGroup")),
            }
        )
    return {"product": str(product.Name), "distances": out}


@tool("assembly", tier="read")
def catia_list_mechanisms(s: Session) -> dict:
    """DMU Kinematics mechanisms of the active product: fixed part, joints and commands.

    Use it to check what a kinematics tool built (e.g. a revolute joint driven by an angle command).
    Values a CATIA version does not expose come back as null.
    Returns 'mechanisms' [{name, fixed_part, dof, joints [{name, type}], commands [{name, type, value}]}].
    """
    _, product = s.product_doc()
    try:
        mechanisms = product.GetTechnologicalObject("Mechanisms")
    except Exception as exc:  # noqa: BLE001
        raise DocumentError(
            f"Cannot read the mechanisms of {product.Name!r}: {describe_exception(exc)}",
            hint="DMU Kinematics mechanisms need the KIN licence.",
        ) from exc
    out = []
    for m in iter_collection(mechanisms):
        fixed = safe_get(m, "FixedPart")
        joints = safe_get(m, "Joints")
        commands = safe_get(m, "Commands")
        out.append(
            {
                "name": str(safe_get(m, "Name", "")),
                "fixed_part": str(safe_get(fixed, "Name", "")) if fixed is not None else None,
                "dof": safe_get(m, "NbDof"),
                "joints": [
                    {"name": str(safe_get(j, "Name", "")), "type": safe_get(j, "Type")}
                    for j in (iter_collection(joints) if joints is not None else [])
                ],
                "commands": [
                    {
                        "name": str(safe_get(c, "Name", "")),
                        "type": safe_get(c, "Type"),
                        "value": safe_get(c, "CurrentValue"),
                    }
                    for c in (iter_collection(commands) if commands is not None else [])
                ],
            }
        )
    return {"product": str(product.Name), "mechanisms": out}


def _remove_quietly(coll: Any, obj: Any) -> None:
    try:
        coll.Remove(str(obj.Name))
    except Exception:  # noqa: BLE001 - cleanup only
        pass


def _axis_of(s: Session, doc: Any, product: Any, instance: str, element: str) -> tuple[list[float], list[float]]:
    """Point and unit direction (product frame) of a line, axis or straight edge inside a component."""
    m = s.spa(doc).GetMeasurable(_component_ref(product, instance, element))
    try:
        pts = s.vbs_array(m, "GetPointsOnCurve", 9)
    except Exception as exc:  # noqa: BLE001
        raise DocumentError(
            f"Cannot read {element!r} of {instance!r} as a line: {describe_exception(exc)}",
            hint="Give a straight line, axis or edge of the component, or axis_point + axis_direction.",
        ) from exc
    start, end = list(pts[0:3]), list(pts[6:9])
    return start, _unit([e - b for b, e in zip(start, end, strict=True)], f"axis {element!r}")


def _pair_conflict(clash: Any, a: str, b: str) -> tuple[str, float] | None:
    """Type and value of the conflict between instances a and b after clash.Compute()."""
    for c in iter_collection(clash.Conflicts):
        names = {
            str(safe_get(safe_get(c, "FirstProduct"), "Name", "")),
            str(safe_get(safe_get(c, "SecondProduct"), "Name", "")),
        }
        if names == {a, b}:
            kind = enums.CONFLICT_TYPES.get(int(safe_get(c, "Type", -1)), "?")
            return kind, float(safe_get(c, "Value", 0.0))
    return None


@tool("assembly", tier="write")
def catia_rotation_sweep(
    s: Session,
    instance: Annotated[str, Field(description="Component that rotates, e.g. 'Door.1'.")],
    target: Annotated[str, Field(description="Component checked against, e.g. 'Frame.1'.")],
    end_deg: Annotated[float, Field(description="Last angle (degrees, right-hand rule about the axis).")],
    start_deg: Annotated[float, Field(description="First angle; 0 = the current position.")] = 0.0,
    step_deg: Annotated[float, Field(gt=0, le=90, description="Angle between samples.")] = 5.0,
    axis_instance: Annotated[
        Optional[str], Field(description="Component holding the rotation axis (with axis_element).")
    ] = None,
    axis_element: Annotated[
        Optional[str], Field(description="Line, axis or straight edge in axis_instance, e.g. 'HingeAxis'.")
    ] = None,
    axis_direction: Annotated[
        Union[Literal["x", "y", "z"], Vec3], Field(description="Without axis_element: product axis or [dx,dy,dz].")
    ] = "z",
    axis_point: Annotated[
        Optional[Vec3], Field(description="Without axis_element: a point of the axis. Default: component origin.")
    ] = None,
    clearance: Annotated[
        float, Field(ge=0, description="Report angle ranges where the distance is at most this (mm); 0 = contact.")
    ] = 0.0,
    refine_deg: Annotated[
        float, Field(ge=0, description="Refine range limits to this angle by bisection; 0 = samples only.")
    ] = 0.05,
    penetration: Annotated[bool, Field(description="At distance 0, run a clash to get the penetration depth.")] = True,
    restore: Annotated[bool, Field(description="Put the component back where it was afterwards.")] = True,
) -> dict:
    """DMU rotation check: rotate a component about an axis step by step and measure it against another one.

    At each angle: minimum distance (mm); at distance 0 also the clash penetration depth (DMU Space Analysis
    licence). Angles are absolute from the current position, so the result does not drift. Constraints that
    fix the component are not updated during the sweep.
    Returns 'samples' [{angle_deg, distance_mm, penetration_mm, state clear|clearance|contact|clash}],
    'min_distance' {angle_deg, distance_mm}, 'max_penetration' {angle_deg, penetration_mm} (if any clash),
    'ranges' [{from_deg, to_deg}] where distance <= clearance (limits refined), 'axis' {point, direction}.
    Each sample costs a CATIA computation: keep the sample count modest (<= 721).
    """
    n = int(math.floor(abs(end_deg - start_deg) / step_deg + 1e-9))
    if n + 1 > 721:
        raise ValidationError_(f"{n + 1} samples is too many (max 721): use a larger step_deg.")
    if bool(axis_instance) != bool(axis_element):
        raise ValidationError_("Give both axis_instance and axis_element, or neither.")
    if target == instance:
        raise ValidationError_("target must be another component.")
    doc, product = s.product_doc()
    comp = _instance(product, instance)
    _instance(product, target)
    pos = _position(s, comp)
    if pos is None:
        raise DocumentError(f"Cannot read the position of {instance!r}.")
    if axis_instance and axis_element:
        center, direction = _axis_of(s, doc, product, axis_instance, axis_element)
    else:
        direction = _unit(AXES[axis_direction] if isinstance(axis_direction, str) else list(axis_direction), "axis")
        center = list(axis_point) if axis_point is not None else pos["origin"]
    _load_shapes(product)
    sign = 1.0 if end_deg >= start_deg else -1.0
    angles = [start_deg + sign * i * step_deg for i in range(n + 1)]
    if abs(angles[-1] - end_deg) > 1e-9:
        angles.append(end_deg)
    clashes = groups = clash = None
    made: list[Any] = []

    def probe(angle: float, with_depth: bool = True) -> dict[str, Any]:
        nonlocal clashes, groups, clash
        comp.Position.SetComponents(_rotated(pos, direction, angle, center))
        m = s.spa(doc).GetMeasurable(_solid_ref(product, instance))
        d = float(m.GetMinimumDistance(_solid_ref(product, target)))
        out: dict[str, Any] = {"angle_deg": round(angle, 6), "distance_mm": round(d, 6), "penetration_mm": 0.0}
        state = "clear" if d > clearance + 1e-9 else ("clearance" if d > 1e-6 else "contact")
        if state == "contact" and penetration and with_depth:
            if clash is None:
                clashes = product.GetTechnologicalObject("Clashes")
                groups = product.GetTechnologicalObject("Groups")
                clash = clashes.Add()
                g1, g2 = groups.Add(), groups.Add()
                made.extend([g1, g2])
                g1.AddExplicit(comp)
                g2.AddExplicit(_instance(product, target))
                clash.FirstGroup, clash.SecondGroup = g1, g2
                clash.ComputationType = enums.CLASH_BETWEEN_ALL  # see catia_check_interference
                clash.InterferenceType = enums.CLASH_CONTACT
            clash.Compute()
            hit = _pair_conflict(clash, instance, target)
            if hit and hit[0] == "clash":
                state = "clash"
                out["penetration_mm"] = round(abs(hit[1]), 4)
        out["state"] = state
        return out

    def inside(p: dict[str, Any]) -> bool:
        return p["state"] != "clear"

    def limit(a: dict[str, Any], b: dict[str, Any]) -> float:
        """Angle where the state changes between samples a and b (bisection on distance only)."""
        lo, hi, want = a["angle_deg"], b["angle_deg"], inside(a)
        while refine_deg and abs(hi - lo) > refine_deg:
            mid = (lo + hi) / 2
            if inside(probe(mid, with_depth=False)) == want:
                lo = mid
            else:
                hi = mid
        return round(hi if not want else lo, 4)

    samples: list[dict[str, Any]] = []
    ranges: list[dict[str, float]] = []
    try:
        samples = [probe(a) for a in angles]
        opened: float | None = samples[0]["angle_deg"] if inside(samples[0]) else None
        for a, b in zip(samples, samples[1:], strict=False):
            if inside(a) != inside(b):
                at = limit(a, b)
                if inside(b):
                    opened = at
                else:
                    ranges.append({"from_deg": opened, "to_deg": at})
                    opened = None
        if opened is not None:
            ranges.append({"from_deg": opened, "to_deg": samples[-1]["angle_deg"]})
    finally:
        if restore:
            comp.Position.SetComponents(_rotated(pos, direction, 0.0, center))
        if clash is not None:
            _remove_quietly(clashes, clash)
            for g in made:
                _remove_quietly(groups, g)
    best = min(samples, key=lambda p: p["distance_mm"])
    out: dict[str, Any] = {
        "ok": True,
        "instance": instance,
        "target": target,
        "axis": {"point": [round(v, 4) for v in center], "direction": [round(v, 6) for v in direction]},
        "samples": samples,
        "min_distance": {"angle_deg": best["angle_deg"], "distance_mm": best["distance_mm"]},
        "ranges": ranges,
        "restored": restore,
        "note": "Distances are between the samples only; penetration is CATIA's mesh-sampled clash depth.",
    }
    clashed = [p for p in samples if p["state"] == "clash"]
    if clashed:
        worst = max(clashed, key=lambda p: p["penetration_mm"])
        out["max_penetration"] = {"angle_deg": worst["angle_deg"], "penetration_mm": worst["penetration_mm"]}
    return out


_CST_TYPES = {0: "fix", 1: "offset", 2: "coincidence", 6: "angle", 20: "surface_contact"}


@tool("assembly", tier="read")
def catia_list_constraints(s: Session) -> dict:
    """Assembly constraints of the active product: name, type, status, value and the elements they join.

    Use it to check that constraints were created and are satisfied ('status' 0 = OK).
    Returns 'constraints' [{name, type, type_code, status, value, elements}].
    """
    _, product = s.product_doc()
    out = []
    for c in iter_collection(product.Connections("CATIAConstraints")):
        code = safe_get(c, "Type")
        dim = safe_get(c, "Dimension")
        elements = []
        for i in (1, 2):
            try:
                elements.append(str(c.GetConstraintElement(i).DisplayName))
            except Exception:  # noqa: BLE001 - mono-element constraint
                break
        out.append(
            {
                "name": str(safe_get(c, "Name", "")),
                "type": _CST_TYPES.get(code, str(code)),
                "type_code": code,
                "status": safe_get(c, "Status"),
                "value": safe_get(dim, "Value") if dim is not None else None,
                "elements": elements,
            }
        )
    return {"product": str(product.Name), "constraints": out}
