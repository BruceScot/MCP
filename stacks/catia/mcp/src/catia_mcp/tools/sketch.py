"""Sketcher tools: geometry, geometric & dimensional constraints, DOF report.

See ``core/sketcher.py`` for the element-reference grammar and the DOF estimate.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from pydantic import Field

from ..core import containers, refs
from ..core.com import describe_exception
from ..core.errors import DocumentError, FeatureError, ValidationError_
from ..core.features import FeatureBuilder
from ..core.session import Session, iter_collection, safe_get, type_name
from ..core.sketcher import (
    Constraint,
    Drawer,
    Drawn,
    Element,
    add_constraints,
    add_shape_constraints,
    analyse,
    check_constraints,
    check_elements,
    remove_constraints,
)
from ..registry import tool
from ._types import NewName, RefList

Elements = Annotated[
    list[Element],
    Field(
        description="Geometry in sketch coordinates (mm, local H/V axes). Types: line, circle, arc, rectangle, "
        "polyline (closed by default), slot (obround: arc centres x1,y1 / x2,y2 and radius r), point. "
        "Give elements an 'id' to constrain them in the same call."
    ),
]
Constraints = Annotated[
    list[Constraint],
    Field(
        description="Constraints. Geometric: coincident, horizontal, vertical, parallel, perpendicular, tangent, "
        "concentric, symmetric (a, b, axis), midpoint (point, line), fix. Dimensional (value): distance, length, "
        "radius, diameter (mm), angle (deg). Example: {'type':'length','elements':['rect.bottom'],'value':80,"
        "'name':'Width'}; {'type':'distance','elements':['rect.p1','V'],'value':40}."
    ),
]
SketchName = Annotated[str, Field(description="Sketch name, e.g. 'Sketch.1'.")]


def _validate(elements: list[Any] | None, constraints: list[Constraint] | None) -> None:
    if elements:
        check_elements(elements)
    if constraints:
        check_constraints(constraints)


def _edit(
    s: Session, doc: Any, part: Any, sk: Any, elements: list[Any], constraints: list[Constraint]
) -> tuple[Drawn, list[Any], Drawer]:
    """Draw + constrain inside one sketch edition. Rolls back this call's geometry on error."""
    f2d = sk.OpenEdition()
    drawer = Drawer(f2d)
    created_csts: list[Any] = []
    try:
        for el in elements:
            drawer.draw(el)
        created_csts += add_shape_constraints(part, sk, drawer.out)
        created_csts += add_constraints(s, part, sk, constraints, drawer.out)
    except Exception:
        remove_constraints(s, sk, created_csts)
        if drawer.created:
            try:
                sel = doc.Selection
                sel.Clear()
                for obj in drawer.created:
                    sel.Add(obj)
                sel.Delete()
                sel.Clear()
            except Exception:  # noqa: BLE001
                pass
        raise
    finally:
        sk.CloseEdition()
    return drawer.out, created_csts, drawer


def _report(s: Session, sk: Any, drawn: Drawn | None, n_csts: int) -> dict[str, Any]:
    out: dict[str, Any] = {"sketch": str(sk.Name)}
    if drawn is not None:
        out["elements_drawn"] = drawn.count
        if drawn.ids:
            out["ids"] = drawn.names()
    out["constraints_added"] = n_csts
    try:
        a = analyse(s, sk)
    except Exception as exc:  # noqa: BLE001
        out["analysis_error"] = describe_exception(exc)
        return out
    out["dof_estimate"] = a.get("dof_estimate")
    for key in ("constraint_state", "dof_note", "problem_constraints"):
        if key in a:
            out[key] = a[key]
    if a.get("problem_constraints"):
        out.setdefault("warnings", []).append(
            "CATIA reports these constraints as not satisfied (status != OK): "
            + ", ".join(a["problem_constraints"])
            + ". The sketch is probably over-constrained or inconsistent."
        )
    return out


@tool("sketch", tier="write")
def catia_create_sketch(
    s: Session,
    support: Annotated[
        str,
        Field(
            description="Sketch plane: 'xy'|'yz'|'zx', a plane name ('Plane.1') or a planar face token "
            "('face@X,Y,Z'). On faces CATIA chooses the local axes; prefer an offset plane for precise work."
        ),
    ] = "xy",
    elements: Optional[Elements] = None,
    constraints: Optional[Constraints] = None,
    name: NewName = None,
) -> dict:
    """Create a sketch (in the geometrical set KBE_Sketch of this session), drawing and constraining
    its geometry in the same call.

    Fully constrained example (80 x 50 plate that stays centred on the origin):
    elements=[{"type":"rectangle","id":"r","x":0,"y":0,"width":80,"height":50,"centered":true},
              {"type":"line","id":"diag","x1":-40,"y1":-25,"x2":40,"y2":25,"construction":true}],
    constraints=[{"type":"length","elements":["r.bottom"],"value":80,"name":"Width"},
                 {"type":"length","elements":["r.left"],"value":50,"name":"Height"},
                 {"type":"midpoint","elements":["O","diag"]}]
    (the rectangle already carries horizontal/vertical constraints; do not add redundant ones).
    A circle is {"type":"circle","id":"c","cx":0,"cy":0,"r":25} (centre cx/cy and radius r, in mm).
    The result reports 'dof_estimate' (0 = fully constrained) and maps your ids to CATIA names.
    """
    _validate(elements, constraints)
    doc, part = s.part_doc()
    support_ref = refs.resolve(s, doc, part, support)
    work = safe_get(part, "InWorkObject")
    hb = containers.sketch_set(s, part)
    with FeatureBuilder(s, doc, part, label="Sketch", name=name, solid=False) as fb:
        sk = fb.track(hb.HybridSketches.Add(support_ref))
        drawn, csts, _ = _edit(s, doc, part, sk, elements or [], constraints or [])
        result = fb.commit(support=support, geometrical_set=str(hb.Name))
    containers.restore(part, work)  # the next solid goes where it would have without the sketch
    result.update(_report(s, sk, drawn, len(csts)))
    return result


@tool("sketch", tier="write")
def catia_sketch_add(
    s: Session,
    sketch: SketchName,
    elements: Elements,
    constraints: Optional[Constraints] = None,
) -> dict:
    """Add geometry (and optionally constraints) to an existing sketch. All-or-nothing."""
    _validate(elements, constraints)
    doc, part = s.part_doc()
    sk = s.find(part, sketch)
    drawn, csts, _ = _edit(s, doc, part, sk, elements, constraints or [])
    _update_or_rollback(s, part, sk, csts, "Adding geometry")
    return {"ok": True, **_report(s, sk, drawn, len(csts))}


def _update_or_rollback(s: Session, part: Any, sk: Any, csts: list[Any], what: str) -> None:
    try:
        part.Update()
    except Exception as exc:  # noqa: BLE001
        remove_constraints(s, sk, csts)
        try:
            part.Update()
        except Exception:  # noqa: BLE001
            pass
        raise FeatureError(
            f"{what} made the part fail to update: {describe_exception(exc)}. The new constraints were removed.",
            hint="The sketch is probably over-constrained or a dimension is impossible; check catia_sketch_info.",
        ) from exc


@tool("sketch", tier="write")
def catia_sketch_constrain(s: Session, sketch: SketchName, constraints: Constraints) -> dict:
    """Add geometric and/or dimensional constraints to an existing sketch. All-or-nothing.

    Reference existing geometry by CATIA name ('Line.3', 'Point.2', 'Circle.1.center'),
    or 'H' / 'V' / 'O' for the sketch axes and origin (names: see catia_sketch_info).
    """
    if not constraints:
        raise ValidationError_("No constraints given.")
    check_constraints(constraints)
    doc, part = s.part_doc()
    sk = s.find(part, sketch)
    sk.OpenEdition()
    try:
        csts = add_constraints(s, part, sk, constraints, None)
    finally:
        sk.CloseEdition()
    _update_or_rollback(s, part, sk, csts, "The constraints")
    out = {"ok": True, **_report(s, sk, None, len(csts))}
    out["created"] = [str(k.Name) for k in csts]
    return out


@tool("sketch", tier="write")
def catia_sketch_set_dimension(
    s: Session,
    sketch: SketchName,
    constraint: Annotated[str, Field(description="Dimensional constraint name, e.g. 'Width' or 'Length.3'.")],
    value: Annotated[float, Field(description="New value: mm (radius constraints take the radius) or degrees.")],
) -> dict:
    """Change a sketch dimension and update; the old value is restored if the update fails."""
    _, part = s.part_doc()
    sk = s.find(part, sketch)
    try:
        k = sk.Constraints.Item(constraint)
    except Exception as exc:  # noqa: BLE001
        raise DocumentError(f"No constraint {constraint!r} in {sk.Name}.", hint="See catia_sketch_info.") from exc
    dim = safe_get(k, "Dimension")
    if dim is None or safe_get(dim, "Value") is None:
        raise ValidationError_(f"{constraint!r} is a geometric constraint; it has no value.")
    old = float(dim.Value)
    dim.Value = value
    try:
        part.Update()
    except Exception as exc:  # noqa: BLE001
        dim.Value = old
        try:
            part.Update()
        except Exception:  # noqa: BLE001
            pass
        raise FeatureError(
            f"Update failed with {constraint}={value} ({describe_exception(exc)}); restored {old}."
        ) from exc
    return {"ok": True, "constraint": constraint, "old": old, "new": float(dim.Value)}


@tool("sketch", tier="write", destructive=True)
def catia_sketch_delete(
    s: Session,
    sketch: SketchName,
    items: Annotated[list[str], Field(min_length=1, description="Constraint and/or geometry names in the sketch.")],
) -> dict:
    """Delete constraints or geometric elements from a sketch (e.g. to fix an over-constrained sketch)."""
    doc, part = s.part_doc()
    sk = s.find(part, sketch)
    objs = []
    for name in items:
        obj = None
        for coll in (sk.Constraints, sk.GeometricElements):
            try:
                obj = coll.Item(name)
                break
            except Exception:  # noqa: BLE001
                continue
        if obj is None:
            raise DocumentError(f"No constraint or element {name!r} in {sk.Name}.")
        objs.append(obj)
    sk.OpenEdition()
    try:
        sel = doc.Selection
        sel.Clear()
        for o in objs:
            sel.Add(o)
        sel.Delete()
        sel.Clear()
    finally:
        sk.CloseEdition()
    try:
        part.Update()
        updated = True
    except Exception:  # noqa: BLE001
        updated = False
    return {"ok": True, "deleted": items, "part_updated": updated, **_report(s, sk, None, 0)}


def _delete(doc: Any, objs: list[Any]) -> None:
    if not objs:
        return
    try:
        sel = doc.Selection
        sel.Clear()
        for o in objs:
            sel.Add(o)
        sel.Delete()
        sel.Clear()
    except Exception:  # noqa: BLE001
        pass


@tool("sketch", tier="write")
def catia_sketch_project(
    s: Session,
    sketch: SketchName,
    elements: Annotated[RefList, Field(description="3D edges, curves, points or faces (their boundary).")],
    mode: Annotated[
        Literal["projection", "intersection"],
        Field(description="projection: onto the sketch plane; intersection: where they cross the sketch plane."),
    ] = "projection",
    construction: Annotated[bool, Field(description="Mark the result as construction geometry.")] = False,
) -> dict:
    """Bring existing 3D geometry into a sketch (CATIA 'Project 3D Elements' / 'Intersect 3D Elements').

    The result stays linked to the 3D element and follows its changes; constrain your own geometry to it by the
    returned CATIA names (e.g. a hole centre coincident with a projected edge's end point).
    """
    doc, part = s.part_doc()
    sk = s.find(part, sketch)
    targets = refs.resolve_many(s, doc, part, elements)  # before the edition: proximity tokens use the selection
    f2d = sk.OpenEdition()
    created: list[Any] = []
    try:
        for r in targets:
            coll = f2d.CreateProjections(r) if mode == "projection" else f2d.CreateIntersections(r)
            for g in iter_collection(coll):
                if construction:
                    g.Construction = True
                created.append(g)
    except Exception as exc:  # noqa: BLE001
        _delete(doc, created)
        raise FeatureError(
            f"{mode.capitalize()} into {sk.Name} failed: {describe_exception(exc)}. Nothing was kept.",
            hint="An intersection needs elements that cross the sketch plane; a projection of a face uses its edges.",
        ) from exc
    finally:
        sk.CloseEdition()
    if not created:
        raise FeatureError(f"The {mode} produced no geometry in {sk.Name}.")
    try:
        part.Update()
    except Exception as exc:  # noqa: BLE001
        _delete(doc, created)
        msg = f"The part failed to update after the {mode}: {describe_exception(exc)}. Removed it."
        raise FeatureError(msg) from exc
    return {"ok": True, "created": [str(g.Name) for g in created], **_report(s, sk, None, 0)}


@tool("sketch", tier="write")
def catia_sketch_translate(
    s: Session,
    sketch: SketchName,
    dx: Annotated[float, Field(description="Move along the part X axis (mm).")] = 0.0,
    dy: Annotated[float, Field(description="Move along the part Y axis (mm).")] = 0.0,
    dz: Annotated[float, Field(description="Move along the part Z axis (mm).")] = 0.0,
) -> dict:
    """Move a whole sketch in its plane, and with it the features built on it: e.g. move one cylinder (the Pad
    of 'Sketch_Cylinder') 10 mm along X without moving the rest of the body (catia_translate_body moves the body).

    The sketch's absolute axis (origin) is shifted by (dx, dy, dz) in part coordinates; geometry and
    constraints keep their sketch coordinates. The vector must lie in the sketch plane. The old position is
    restored if the part fails to update (e.g. the geometry is constrained to projected 3D elements).
    """
    if not any((dx, dy, dz)):
        raise ValidationError_("Give a non-zero dx, dy or dz (mm).")
    _, part = s.part_doc()
    sk = s.find(part, sketch)
    old = list(s.vbs_array(sk, "GetAbsoluteAxisData", 9))
    h, v = old[3:6], old[6:9]
    n = (h[1] * v[2] - h[2] * v[1], h[2] * v[0] - h[0] * v[2], h[0] * v[1] - h[1] * v[0])
    norm = sum(c * c for c in n) ** 0.5 or 1.0
    d = (dx, dy, dz)
    off = sum(a * b for a, b in zip(d, n, strict=True)) / norm
    if abs(off) > 1e-6:
        raise ValidationError_(
            f"The move leaves the plane of {sk.Name} ({off:.4g} mm along its normal).",
            hint="A sketch only moves in its own plane; to move the solid out of plane use catia_translate_body "
            "(whole body) or change the sketch support.",
        )
    new = [old[0] + dx, old[1] + dy, old[2] + dz, *old[3:]]
    sk.SetAbsoluteAxisData(new)
    try:
        part.Update()
    except Exception as exc:  # noqa: BLE001
        sk.SetAbsoluteAxisData(old)
        try:
            part.Update()
        except Exception:  # noqa: BLE001
            pass
        raise FeatureError(
            f"The part failed to update after moving {sk.Name}: {describe_exception(exc)}. Restored its position.",
            hint="Geometry constrained to projected 3D elements cannot follow the sketch; see catia_sketch_info.",
        ) from exc
    hv = [round(sum(a * b for a, b in zip(d, axis, strict=True)), 6) for axis in (h, v)]
    return {
        "ok": True,
        "sketch": str(sk.Name),
        "moved_mm": [dx, dy, dz],
        "in_sketch_hv_mm": hv,
        "origin_before": [round(c, 6) for c in old[:3]],
        "origin_after": [round(c, 6) for c in new[:3]],
    }


def _element_info(s: Session, e: Any) -> dict[str, Any]:
    t = type_name(e)
    info: dict[str, Any] = {"name": str(e.Name), "type": t}
    if safe_get(e, "Construction"):
        info["construction"] = True
    if t == "Point2D":
        try:
            info["xy"] = [round(v, 6) for v in s.vbs_array(e, "GetCoordinates", 2)]
        except Exception:  # noqa: BLE001
            pass
    for attr, key in (("StartPoint", "start"), ("EndPoint", "end"), ("CenterPoint", "center")):
        p = safe_get(e, attr)
        if p is not None:
            info[key] = str(safe_get(p, "Name", "?"))
    if t == "Circle2D":
        r = safe_get(e, "Radius")
        if r is not None:
            info["radius"] = round(float(r), 6)
    return info


@tool("sketch", tier="read")
def catia_sketch_info(
    s: Session,
    sketch: SketchName,
    limit: Annotated[int, Field(ge=1, le=5000)] = 300,
) -> dict:
    """Geometry (names, coordinates, end/centre points), constraints (type, value, parameter, status)
    and the estimated degrees of freedom of a sketch. Use the names in catia_sketch_constrain."""
    _, part = s.part_doc()
    sk = s.find(part, sketch)
    elements = []
    for i, e in enumerate(iter_collection(sk.GeometricElements)):
        if i >= limit:
            break
        elements.append(_element_info(s, e))
    axis = sk.AbsoluteAxis
    a = analyse(s, sk)
    return {
        "sketch": str(sk.Name),
        "axes": {
            "H": str(safe_get(safe_get(axis, "HorizontalReference"), "Name", "")),
            "V": str(safe_get(safe_get(axis, "VerticalReference"), "Name", "")),
            "O": str(safe_get(safe_get(axis, "Origin"), "Name", "")),
        },
        "elements": elements,
        **a,
    }
