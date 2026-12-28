"""Generative Shape Design: wireframe and surfaces in geometrical sets."""

from __future__ import annotations

import math
from typing import Annotated, Any, Literal, Optional, Union

from pydantic import Field

from ..core import containers, refs
from ..core.errors import FeatureError, ValidationError_
from ..core.features import FeatureBuilder
from ..core.session import Session, iter_collection, safe_get, type_name
from ..registry import tool
from ._types import Angle, NewName, Ref, RefList, Toward

GeoSet = Annotated[
    Optional[str],
    Field(
        description="Target geometrical set (created if missing). Default: KBE_Geo of this session, or "
        "the set put in work with catia_new_geometrical_set / catia_set_in_work."
    ),
]


def _target_set(s: Session, part: Any, geo_set: str | None) -> Any:
    return containers.target_set(s, part, geo_set)


def _build(s: Session, label: str, name: str | None, geo_set: str | None, make: Any, **extra: Any) -> dict:
    doc, part = s.part_doc()
    hb = _target_set(s, part, geo_set)
    with FeatureBuilder(s, doc, part, label=label, name=name, solid=False) as fb:
        shape = fb.track(make(doc, part, part.HybridShapeFactory))
        hb.AppendHybridShape(shape)
        return fb.commit(geometrical_set=str(hb.Name), **extra)


@tool("gsd", tier="write")
def catia_gsd_point(s: Session, x: float, y: float, z: float, name: NewName = None, geo_set: GeoSet = None) -> dict:
    """3D point by coordinates (mm)."""
    return _build(s, "Point", name, geo_set, lambda d, p, f: f.AddNewPointCoord(x, y, z))


@tool("gsd", tier="write")
def catia_gsd_line(
    s: Session,
    start: Annotated[Ref, Field(description="Start point (name of a point, e.g. 'Point.1').")],
    end: Annotated[Ref, Field(description="End point.")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Line between two existing points."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewLinePtPt(refs.resolve(s, d, p, start), refs.resolve(s, d, p, end))

    return _build(s, "Line", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_plane_offset(
    s: Session,
    reference: Annotated[Ref, Field(description="Reference plane: 'xy'|'yz'|'zx', plane name or planar face.")],
    offset: Annotated[float, Field(description="Offset distance (mm).")],
    reverse: bool = False,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Plane parallel to a reference plane at a distance."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewPlaneOffset(refs.resolve(s, d, p, reference), offset, reverse)

    return _build(s, "Plane", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_plane_3points(
    s: Session,
    points: Annotated[list[str], Field(min_length=3, max_length=3, description="Three point names.")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Plane through three existing points."""

    def make(d: Any, p: Any, f: Any) -> Any:
        r = [refs.resolve(s, d, p, t) for t in points]
        return f.AddNewPlane3Points(r[0], r[1], r[2])

    return _build(s, "Plane", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_spline(
    s: Session,
    points: Annotated[list[str], Field(min_length=2, description="Point names, in order.")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Spline through existing points."""

    def make(d: Any, p: Any, f: Any) -> Any:
        spl = f.AddNewSpline()
        for t in points:
            spl.AddPoint(refs.resolve(s, d, p, t))
        return spl

    return _build(s, "Spline", name, geo_set, make)


def _direction(s: Session, d: Any, p: Any, f: Any, direction: Any) -> Any:
    if isinstance(direction, list):
        if len(direction) != 3 or not any(direction):
            raise ValidationError_("direction vector must be 3 numbers, not all zero.")
        return f.AddNewDirectionByCoord(*direction)
    return f.AddNewDirection(refs.resolve(s, d, p, direction))


@tool("gsd", tier="write")
def catia_gsd_extrude(
    s: Session,
    profile: Annotated[Ref, Field(description="Curve or sketch to extrude.")],
    length1: float,
    direction: Annotated[
        Optional[Union[Annotated[list[float], Field(min_length=3, max_length=3)], str]],
        Field(description="[dx,dy,dz] vector, or a line/plane token (plane = its normal). Default +Z."),
    ] = None,
    length2: float = 0.0,
    up_to1: Annotated[
        Optional[Ref], Field(description="Limit 1 'Up-to element' (surface / plane) instead of length1.")
    ] = None,
    up_to2: Annotated[
        Optional[Ref], Field(description="Limit 2 'Up-to element' (surface / plane) instead of length2.")
    ] = None,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Extruded surface from a profile along a direction (default: +Z).

    Limit 1 is along the direction, limit 2 on the other side (both sides: give both). A limit can be an
    'Up-to element' (up_to1 / up_to2: the extrusion stops on that surface or plane, its length is then ignored).
    """

    def make(d: Any, p: Any, f: Any) -> Any:
        dirn = _direction(s, d, p, f, direction if direction is not None else [0.0, 0.0, 1.0])
        ex = f.AddNewExtrude(refs.resolve(s, d, p, profile), length1, length2, dirn)
        if up_to1:
            ex.FirstLimitType = 2  # Up-to element
            ex.FirstUptoElement = refs.resolve(s, d, p, up_to1)
        if up_to2:
            ex.SecondLimitType = 2
            ex.SecondUptoElement = refs.resolve(s, d, p, up_to2)
        return ex

    return _build(s, "Extrude", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_revolve(
    s: Session,
    profile: Annotated[Ref, Field(description="Curve or sketch to revolve.")],
    axis: Annotated[Ref, Field(description="Axis: a line or straight edge token.")],
    angle1: Angle = 360.0,
    angle2: Angle = 0.0,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Revolved surface."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewRevol(refs.resolve(s, d, p, profile), angle1, angle2, refs.resolve(s, d, p, axis))

    return _build(s, "Revolve", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_offset(
    s: Session,
    surface: Ref,
    offset: float,
    reverse: bool = False,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Offset surface."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewOffset(refs.resolve(s, d, p, surface), offset, reverse, 0.0)

    return _build(s, "Offset", name, geo_set, make)


def _topological(x: str) -> bool:
    """A face / edge of a solid in any of its spellings (also face@x,y,z / edge@x,y,z of catia_list_edges)."""
    return x.strip().lower().startswith(("selection_", "face#", "edge#", "face@", "edge@")) or "Brp:(" in x


def _extracted(s: Session, elements: list[str], name: str | None) -> list[str]:
    if not any(_topological(x) for x in elements):
        return elements
    from .gsd_toolbars import catia_gsd_extract  # gsd_toolbars imports this module

    pieces = f"{name or 'Join'}_Pieces"
    out = [
        catia_gsd_extract(s, x, name=f"{pieces}_{k}", geo_set=pieces)["name"] if _topological(x) else x
        for k, x in enumerate(elements, 1)
    ]
    try:  # process data: kept, hidden
        doc, part = s.part_doc()
        s.hide(doc, s.find(part, pieces))
    except Exception:  # noqa: BLE001 - hiding is cosmetic
        pass
    return out


@tool("gsd", tier="write")
def catia_gsd_join(
    s: Session,
    elements: Annotated[RefList, Field(min_length=2, description="Curves or surfaces to join.")],
    name: NewName = None,
    geo_set: GeoSet = None,
    check_tangency: Annotated[
        bool | None,
        Field(description="'Check tangency' of the join. Default: on for surfaces, off for curves."),
    ] = None,
) -> dict:
    """Join curves or surfaces into one element.

    Use: pieces that touch; faces / edges of a solid (Selection_RSur:..., face#3, edge@x,y,z...) are extracted
    one by one first (joined directly, only part of the picked faces was kept: tasks 40/43/44).
    Not for: a single surface (use it as it is; one face of a solid: catia_gsd_extract); pieces lying apart.
    Output: name.
    Placed in: KBE_Geo, visible; the extracted pieces in KBE_Process/<name>_Pieces, hidden.
    Errors: surfaces are joined with 'Check tangency' on (designer 12-25): pieces that are not tangent make it fail
    to update instead of joining a crease; ask the user to check the picked surfaces.
    Same method as Kbe.Join.
    """
    elements = _extracted(s, elements, name)
    tangency: list[bool] = []

    def make(d: Any, p: Any, f: Any) -> Any:
        r = refs.resolve_many(s, d, p, elements)
        j = f.AddNewJoin(r[0], r[1])
        for extra in r[2:]:
            j.AddElement(extra)
        on = check_tangency
        if on is None:
            try:
                on = float(s.spa(d).GetMeasurable(r[0]).Area) > 0
            except Exception:  # noqa: BLE001 - a curve has no area
                on = False
        if on:
            j.SetTangencyContinuity(True)
        tangency.append(bool(on))
        return j

    out = _build(s, "Join", name, geo_set, make, count=len(elements))
    out["check_tangency"] = tangency[0] if tangency else False
    return out


@tool("gsd", tier="write")
def catia_gsd_fill(
    s: Session,
    boundaries: Annotated[
        RefList,
        Field(
            description="ONE closed loop: boundary curves joined end to end, in order. Not an outer loop plus an "
            "inner one - a fill has no holes (task 58: 'Update failed'). For a surface with a hole, fill the outer "
            "loop and split it by the inner loop (catia_gsd_split), or pass the inner loop to the circle tools as "
            "inner_boundaries."
        ),
    ],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Fill surface bounded by curves."""

    def make(d: Any, p: Any, f: Any) -> Any:
        fill = f.AddNewFill()
        for r in refs.resolve_many(s, d, p, boundaries):
            fill.AddBound(r)
        return fill

    return _build(s, "Fill", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_blend(
    s: Session,
    curve1: Annotated[Ref, Field(description="First curve or surface edge.")],
    curve2: Annotated[Ref, Field(description="Second curve or surface edge.")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Blend surface bridging two curves."""

    def make(d: Any, p: Any, f: Any) -> Any:
        bl = f.AddNewBlend()
        bl.SetCurve(1, refs.resolve(s, d, p, curve1))
        bl.SetCurve(2, refs.resolve(s, d, p, curve2))
        return bl

    return _build(s, "Blend", name, geo_set, make)


# ---------------------------------------------------------------- reference elements on existing geometry
Direction = Annotated[
    Union[Annotated[list[float], Field(min_length=3, max_length=3)], str],
    Field(description="[dx,dy,dz] vector, or a line/plane token (plane = its normal)."),
]


@tool("gsd", tier="write")
def catia_gsd_point_on_curve(
    s: Session,
    curve: Annotated[Ref, Field(description="Curve, line or edge.")],
    value: Annotated[float, Field(description="Ratio 0..1 (mode 'ratio') or distance along the curve in mm.")],
    mode: Literal["ratio", "distance"] = "ratio",
    reverse: Annotated[bool, Field(description="Measure from the other end of the curve.")] = False,
    reference_point: Annotated[
        Optional[Ref],
        Field(
            description="Point on the curve to measure from. Required for closed curves (whole circle, closed spline)."
        ),
    ] = None,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Point on a curve at a ratio of its length or at a distance from its start (or from reference_point).

    A closed curve has no start: give reference_point, a point lying on the curve.
    """
    if mode == "ratio" and not 0.0 <= value <= 1.0:
        raise ValidationError_("ratio must be between 0 and 1.")

    def make(d: Any, p: Any, f: Any) -> Any:
        ref = refs.resolve(s, d, p, curve)
        if reference_point:
            start = refs.resolve(s, d, p, reference_point)
            if mode == "ratio":
                return f.AddNewPointOnCurveWithReferenceFromPercent(ref, start, value, reverse)
            return f.AddNewPointOnCurveWithReferenceFromDistance(ref, start, value, reverse)
        if mode == "ratio":
            return f.AddNewPointOnCurveFromPercent(ref, value, reverse)
        return f.AddNewPointOnCurveFromDistance(ref, value, reverse)

    try:
        return _build(s, "Point", name, geo_set, make, mode=mode, value=value)
    except FeatureError as exc:
        if reference_point:
            raise
        raise FeatureError(
            str(exc),
            hint="If the curve is closed (a whole circle), give reference_point: a point on the curve, e.g. from "
            "catia_gsd_intersection of the circle with a line or plane, or catia_gsd_extremum.",
        ) from exc


@tool("gsd", tier="write")
def catia_gsd_line_pt_dir(
    s: Session,
    point: Annotated[Ref, Field(description="Start point.")],
    direction: Direction,
    length: Annotated[float, Field(description="Length in the direction (mm).")],
    length_back: Annotated[float, Field(description="Length against the direction (mm).")] = 0.0,
    name: NewName = None,
    geo_set: GeoSet = None,
    infinite: Annotated[
        bool,
        Field(description="Infinite line (lengths ignored): to intersect with a surface wherever it lies (task 51)."),
    ] = False,
) -> dict:
    """Line from a point along a direction (finite, or infinite both ways). Read back: catia_measure_between /
    the line's direction with catia_element_info."""

    def make(d: Any, p: Any, f: Any) -> Any:
        dirn = _direction(s, d, p, f, direction)
        if not infinite:
            return f.AddNewLinePtDir(refs.resolve(s, d, p, point), dirn, -length_back, length, False)
        # ±50 m if CATIA takes no infinite type (task 56: no LengthType property; the method is SetLengthType)
        line = f.AddNewLinePtDir(refs.resolve(s, d, p, point), dirn, -50000.0, 50000.0, False)
        try:
            line.SetLengthType(1)  # catLengthTypeInfinite
        except Exception:  # noqa: BLE001
            try:
                line.LengthType = 1
            except Exception:  # noqa: BLE001 - the long line reaches the surface all the same
                pass
        return line

    return _build(s, "Line", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_plane_angle(
    s: Session,
    reference: Annotated[Ref, Field(description="Reference plane.")],
    axis: Annotated[Ref, Field(description="Rotation axis: a line or straight edge lying in the reference plane.")],
    angle: Angle,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Plane through an axis at an angle to a reference plane."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewPlaneAngle(refs.resolve(s, d, p, reference), refs.resolve(s, d, p, axis), angle, False)

    return _build(s, "Plane", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_plane_normal(
    s: Session,
    curve: Annotated[Ref, Field(description="Curve the plane is normal to.")],
    point: Annotated[Ref, Field(description="Point on the curve.")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Plane normal to a curve at a point (e.g. the section plane for a sweep profile)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewPlaneNormal(refs.resolve(s, d, p, curve), refs.resolve(s, d, p, point))

    return _build(s, "Plane", name, geo_set, make)


# ---------------------------------------------------------------- curves
@tool("gsd", tier="write")
def catia_gsd_circle(
    s: Session,
    center: Annotated[Ref, Field(description="Centre point.")],
    support: Annotated[Ref, Field(description="Support plane or surface.")],
    radius: Annotated[float, Field(gt=0, description="Radius (mm).")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Whole circle by centre and radius; it lies in the plane through the centre parallel to the support.

    The support only orients the circle: an off-plane centre is not projected, so project the
    centre onto the support first (catia_gsd_project) if the circle must lie on it.
    """

    def make(d: Any, p: Any, f: Any) -> Any:
        c = f.AddNewCircleCtrRad(refs.resolve(s, d, p, center), refs.resolve(s, d, p, support), False, radius)
        c.SetLimitation(1)  # whole circle
        return c

    return _build(s, "Circle", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_project(
    s: Session,
    element: Annotated[Ref, Field(description="Point or curve to project.")],
    support: Annotated[Ref, Field(description="Plane or surface to project onto.")],
    direction: Annotated[
        Optional[Union[Annotated[list[float], Field(min_length=3, max_length=3)], str]],
        Field(description="Projection direction ([dx,dy,dz] or a line/plane token); default: normal to the support."),
    ] = None,
    name: NewName = None,
    geo_set: GeoSet = None,
    hide_input: Annotated[
        bool, Field(description="Hide the projected element afterwards (it is only a construction input).")
    ] = False,
) -> dict:
    """Projection of a point or curve onto a plane or surface, normal or along 'direction'.

    Use: a sketch is first made a 3D curve (catia_gsd_sketch_to_curve, <sketch>_Curve).
    Not for: projecting several edges of a closed frame one by one: project the joined curve once.
    Output: name.
    Placed in: KBE_Geo, visible.
    Errors: nothing projected: the support does not reach under the element along that direction.
    Same method as Kbe.ProjectAlong (with direction) / Kbe.Project.
    """
    doc, part = s.part_doc()
    if isinstance(element, str) and type_name(_find_quiet(s, part, element)) == "Sketch":
        element = catia_gsd_sketch_to_curve(s, element, name=f"{element}_Curve", geo_set=geo_set)["name"]

    def make(d: Any, p: Any, f: Any) -> Any:
        pr = f.AddNewProject(refs.resolve(s, d, p, element), refs.resolve(s, d, p, support))
        if direction is not None:
            pr.Normal = False
            pr.Direction = _direction(s, d, p, f, direction)
        return pr

    out = _build(s, "Project", name, geo_set, make)
    if hide_input:
        from .export_view import catia_set_visibility

        try:
            out["hidden"] = catia_set_visibility(s, [element])["hidden"]
        except Exception as exc:  # noqa: BLE001 - the projection itself is done
            out["hide_error"] = str(exc)
    return out


def _find_quiet(s: Session, part: Any, name: str) -> Any:
    try:
        return s.find(part, name)
    except Exception:  # noqa: BLE001 - not a named feature (a face, a selection): not a sketch
        return None


@tool("gsd", tier="write")
def catia_gsd_sketch_to_curve(
    s: Session,
    sketch: Annotated[str, Field(description="Sketch name.")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """A sketch as a 3D curve, for projecting, splitting or joining: CATIA does not project the sketch itself.

    Use: a sketch of lines (e.g. the lettering frames) is rebuilt as 3D lines sharing their corner points, joined;
    a line touching no other is left out. A sketch with arcs becomes an isolated copy (datum).
    Not for: elements that are 3D curves already; catia_gsd_project does this step itself when given a sketch.
    Output: name (default <sketch>_Curve); read back with catia_measure_length.
    Placed in: KBE_Geo, visible; points and lines in KBE_Process/<name>_Pieces, hidden.
    Errors: stops with the piece that could not be built named (no datum copy instead, designer 12-24).
    Same method as Kbe.SketchToCurve.
    """
    doc, part = s.part_doc()
    sk = s.find(part, sketch)
    a = list(s.vbs_array(sk, "GetAbsoluteAxisData", 9))
    segs, other = [], False
    for e in iter_collection(sk.GeometricElements):
        t = type_name(e)
        if t in ("Axis2D", "Point2D") or safe_get(e, "Construction"):
            continue
        if t != "Line2D":
            other = True
            continue
        x1, y1, x2, y2 = s.vbs_array(e, "GetEndPoints", 4)
        seg = [[a[i] + x * a[3 + i] + y * a[6 + i] for i in range(3)] for x, y in ((x1, y1), (x2, y2))]
        if math.dist(*seg) > 1e-6:
            segs.append((safe_get(e, "Name") or "", seg))
    out_name = name or f"{sketch}_Curve"
    if other:
        out = _build(s, "Curve", out_name, geo_set, lambda d, p, f: f.AddNewCurveDatum(refs.resolve(s, d, p, sketch)))
        return {**out, "how": "datum"}
    if not segs:
        raise ValidationError_(f"Sketch {sketch} has no line to turn into a 3D curve.")
    corners: list[list[float]] = []

    def corner(p: list[float]) -> int:
        for k, c in enumerate(corners):
            if math.dist(c, p) < 1e-4:
                return k
        corners.append(p)
        return len(corners) - 1

    ends = [(corner(p1), corner(p2)) for _, (p1, p2) in segs]
    degree = [0] * len(corners)
    for c1, c2 in ends:
        degree[c1] += 1
        degree[c2] += 1
    keep = [k for k, (c1, c2) in enumerate(ends) if len(segs) == 1 or degree[c1] > 1 or degree[c2] > 1]
    left_out = [segs[k][0] for k in range(len(segs)) if k not in keep]
    pieces = f"{out_name}_Pieces"  # process data: kept, hidden
    points: dict[int, str] = {}

    def point(c: int) -> str:
        if c not in points:
            points[c] = catia_gsd_point(s, *corners[c], name=f"{out_name}_P{c + 1}", geo_set=pieces)["name"]
        return points[c]

    lines = []
    try:
        for n, k in enumerate(keep, start=1):
            c1, c2 = ends[k]
            if len(keep) == 1:
                out = catia_gsd_line(s, point(c1), point(c2), name=out_name, geo_set=geo_set)
            else:
                lines.append(catia_gsd_line(s, point(c1), point(c2), name=f"{out_name}_L{n}", geo_set=pieces)["name"])
    finally:
        try:
            s.hide(doc, s.find(part, pieces))
        except Exception:  # noqa: BLE001 - hiding is cosmetic
            pass
    if lines:
        out = catia_gsd_join(s, lines, name=out_name, geo_set=geo_set)
    used = [0] * len(corners)
    for k in keep:
        used[ends[k][0]] += 1
        used[ends[k][1]] += 1
    result = {**out, "how": "lines", "segments": len(keep), "corners": len(points), "closed": 1 not in used}
    if left_out:
        result["left_out"] = left_out  # lines touching no other one (e.g. a reference line of the sketch)
    return result


@tool("gsd", tier="write")
def catia_gsd_intersection(
    s: Session,
    first: Annotated[Ref, Field(description="Curve, surface or plane.")],
    second: Annotated[Ref, Field(description="Curve, surface or plane.")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Intersection of two elements (surface x surface = curve, curve x surface = point...)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewIntersection(refs.resolve(s, d, p, first), refs.resolve(s, d, p, second))

    return _build(s, "Intersect", name, geo_set, make)


# ---------------------------------------------------------------- surfaces
@tool("gsd", tier="write")
def catia_gsd_sweep(
    s: Session,
    profile: Annotated[Ref, Field(description="Profile curve or sketch (ideally in a plane normal to the guide).")],
    guide: Annotated[Ref, Field(description="Guide curve.")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Explicit sweep: a profile swept along a guide curve."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewSweepExplicit(refs.resolve(s, d, p, profile), refs.resolve(s, d, p, guide))

    return _build(s, "Sweep", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_loft(
    s: Session,
    sections: Annotated[RefList, Field(min_length=2, description="Section curves, in order.")],
    guides: Annotated[Optional[list[str]], Field(description="Optional guide curves.")] = None,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Multi-section surface through ordered sections (optionally along guides)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        loft = f.AddNewLoft()
        for r in refs.resolve_many(s, d, p, sections):
            loft.AddSectionToLoft(r, 1, None)
        for r in refs.resolve_many(s, d, p, guides) if guides else []:
            loft.AddGuide(r)
        return loft

    return _build(s, "Loft", name, geo_set, make, sections=len(sections))


# ---------------------------------------------------------------- operations
def _touch_mm(s: Session, name: str, other: str | list[str]) -> float:
    """Smallest distance (mm) between a built element and another element (the nearest of several)."""
    if isinstance(other, list):
        return min(_touch_mm(s, name, o) for o in other)
    doc, part = s.part_doc()
    a, b = s.ref(part, s.find(part, name)), refs.resolve_measured(s, doc, part, other)
    return refs.min_distance(s, doc, a, b, f"{name} and {other}")


@tool("gsd", tier="write")
def catia_gsd_split(
    s: Session,
    element: Annotated[Ref, Field(description="Curve or surface to split.")],
    cutting: Annotated[Ref, Field(description="Cutting element (point, curve, plane or surface).")],
    keep_other_side: bool = False,
    keep_touching: Annotated[
        Optional[Toward],
        Field(
            description="Keep the side that touches this element (e.g. the guide the kept part must stay joined to): "
            "the side is checked after the split and flipped when CATIA kept the other one. Overrides keep_other_side."
        ),
    ] = None,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Split a curve or surface by a cutting element, keeping one side.

    Use: with 'keep_touching' the side touching that element is kept, e.g. the part that must stay joined to a guide
    (which side CATIA keeps by itself depends on the orientation of the elements).
    Not for: keeping the side where an element lies without touching it (catia_gsd_split_keep_side); solids
    (catia_split_solid).
    Output: name, flipped, touching_mm, basis (which rule decided).
    Other side: a wrong side is flipped in place, not rebuilt; keep_other_side only without keep_touching; an
    existing split: catia_gsd_edit(target, flip=true).
    Placed in: KBE_Geo, visible.
    Errors: both sides touching: a planar cutter decides by the centre of gravity, else use
    catia_gsd_split_keep_side. Neither touching: the nearer side with a warning; equally near: error.
    Same method as Kbe.SplitKeeping.
    """

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewHybridSplit(
            refs.resolve(s, d, p, element), refs.resolve(s, d, p, cutting), -1 if keep_other_side else 1
        )

    out = _build(s, "Split", name, geo_set, make)
    if keep_touching is None:
        return out
    from .fixture_ops import _plane_of, _point_or_cog

    tol = s.cfg.topo_tolerance
    sn = out["name"]
    first = _touch_mm(s, sn, keep_touching)
    catia_gsd_edit(s, sn, flip=True)
    second = _touch_mm(s, sn, keep_touching)
    basis = "touching"
    if first <= tol and second <= tol:
        plane = _plane_of(s, cutting)
        if plane is None:
            catia_gsd_edit(s, sn, flip=True)
            raise FeatureError(
                f"Both sides of {sn} touch {keep_touching}: cannot tell which side to keep.",
                hint="Use catia_gsd_split_keep_side with a point (or element) on the side to keep.",
            )

        def side(q: list[float]) -> float:
            return sum((a - b) * n for a, b, n in zip(q, plane[0:3], plane[3:6], strict=True))

        ho = side(_point_or_cog(s, keep_touching))
        if abs(ho) < 1e-3:
            raise FeatureError(
                f"Both sides of {sn} touch {keep_touching} and its centre of gravity lies on {cutting}.",
                hint="Use catia_gsd_split_keep_side with a point on the side to keep.",
            )
        basis, keep_second = "plane", side(_point_or_cog(s, sn)) * ho > 0
    elif first <= tol or second <= tol:
        keep_second = second <= tol
    else:  # neither side touches (designer 12-25: too strict): keep the nearer side
        if abs(first - second) <= tol:
            raise FeatureError(
                f"Neither side of {sn} touches {keep_touching} and both are {first:.3f} mm away.",
                hint="Check the cutting element, or use catia_gsd_split_keep_side with a point.",
            )
        basis, keep_second = "nearer", second < first
    if not keep_second:
        catia_gsd_edit(s, sn, flip=True)
    gap = second if keep_second else first
    out.update(flipped=keep_second, touching_mm=round(gap, 6), basis=basis)
    if basis == "nearer":
        out["warning"] = (
            f"Neither side of the split touches {keep_touching}; kept the nearer side ({gap:.3f} mm): "
            "check the cutting element."
        )
    return out


@tool("gsd", tier="write")
def catia_gsd_edit(
    s: Session,
    target: Annotated[str, Field(description="Tree name of an existing element, e.g. 'PanelExt_Trimmed'.")],
    flip: Annotated[
        bool,
        Field(
            description="Split: keep the other side. Trim: keep the other side of the first element (flip_second "
            "for the second). Extrude: reverse the direction."
        ),  # fmt: skip
    ] = False,
    flip_second: Annotated[bool, Field(description="Trim only: keep the other side of the second element.")] = False,
    length1: Annotated[Optional[float], Field(description="Extrude: limit 1 as a length (mm).")] = None,
    length2: Annotated[Optional[float], Field(description="Extrude: limit 2 as a length (mm).")] = None,
    up_to1: Annotated[Optional[Ref], Field(description="Extrude: limit 1 'Up-to element' (surface / plane).")] = None,
    up_to2: Annotated[Optional[Ref], Field(description="Extrude: limit 2 'Up-to element' (surface / plane).")] = None,
) -> dict:
    """Change an element already built, in place: the side a split / trim keeps, an extrude's direction or limits.

    Elements built on it (join, thick surface ...) follow after the update - no need to delete and rebuild them.
    If the update fails the change is undone. Read the result back with catia_gsd_inspect.
    """
    doc, part = s.part_doc()
    obj = s.find(part, target)
    kind = type_name(obj)
    kind = kind.removeprefix("HybridShape")  # Split / Trim / Extrude
    extrude_args = any(v is not None for v in (length1, length2, up_to1, up_to2))
    if extrude_args and kind != "Extrude":
        raise ValidationError_(f"{target} is a {kind}: lengths and up-to limits apply to an extrude only.")
    if flip_second and kind != "Trim":
        raise ValidationError_(f"{target} is a {kind}: flip_second applies to a trim only.")
    if flip and kind not in ("Split", "Trim", "Extrude"):
        raise ValidationError_(f"{target} is a {kind}: flip applies to a split, a trim or an extrude.")
    undo: list[Any] = []
    changed: list[str] = []

    def setp(o: Any, prop: str, value: Any) -> None:
        old = getattr(o, prop)
        setattr(o, prop, value)
        undo.append(lambda: setattr(o, prop, old))

    if flip and kind == "Split":
        obj.InvertOrientation()
        undo.append(obj.InvertOrientation)
        changed.append("kept side")
    if kind == "Trim":
        for on, method in ((flip, "InvertFirstOrientation"), (flip_second, "InvertSecondOrientation")):
            if on:
                getattr(obj, method)()
                undo.append(getattr(obj, method))
                changed.append("kept side of the " + ("first" if method.startswith("InvertFirst") else "second"))
    if flip and kind == "Extrude":
        setp(obj, "Orientation", not bool(obj.Orientation))
        changed.append("direction")
    for n, length, up_to in ((1, length1, up_to1), (2, length2, up_to2)):
        limit, offset = ("First", "BeginOffset") if n == 1 else ("Second", "EndOffset")
        if up_to is not None:
            setp(obj, f"{limit}LimitType", 2)
            setp(obj, f"{limit}UptoElement", refs.resolve(s, doc, part, up_to))
            changed.append(f"limit {n} up to {up_to}")
        elif length is not None:
            setp(obj, f"{limit}LimitType", 1)
            off = getattr(obj, offset)
            old = off.Value
            off.Value = length
            undo.append(lambda off=off, old=old: setattr(off, "Value", old))
            changed.append(f"limit {n} = {length} mm")
    if not changed:
        raise ValidationError_("Nothing to change: give flip, flip_second, length1/2 or up_to1/2.")
    try:
        part.UpdateObject(obj)
        part.Update()
    except Exception as exc:
        for u in reversed(undo):
            try:
                u()
            except Exception:  # noqa: BLE001
                pass
        try:
            part.Update()
        except Exception:  # noqa: BLE001
            pass
        raise FeatureError(
            f"Editing {target} failed, the change was undone: {exc}",
            hint="An up-to element must be crossed by the extrusion on that side; a split side may leave nothing.",
        ) from exc
    return {"ok": True, "target": target, "type": kind, "changed": changed}


@tool("gsd", tier="write")
def catia_gsd_trim(
    s: Session,
    first: Ref,
    second: Ref,
    flip_first: Annotated[bool, Field(description="Keep the other side of the first element.")] = False,
    flip_second: Annotated[bool, Field(description="Keep the other side of the second element.")] = False,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Trim two intersecting curves or surfaces against each other into one element."""

    def make(d: Any, p: Any, f: Any) -> Any:
        a, b = refs.resolve(s, d, p, first), refs.resolve(s, d, p, second)
        return f.AddNewHybridTrim(a, -1 if flip_first else 1, b, -1 if flip_second else 1)

    return _build(s, "Trim", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_symmetry(
    s: Session,
    element: Ref,
    reference: Annotated[Ref, Field(description="Mirror plane (or point / line).")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Symmetric copy of a wireframe element or surface (e.g. left/right parts about the zx plane)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewSymmetry(refs.resolve(s, d, p, element), refs.resolve(s, d, p, reference))

    return _build(s, "Symmetry", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_translate(
    s: Session,
    element: Ref,
    direction: Direction,
    distance: Annotated[float, Field(description="Distance (mm).")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Translated copy of a wireframe element or surface."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewTranslate(refs.resolve(s, d, p, element), _direction(s, d, p, f, direction), distance)

    return _build(s, "Translate", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_rotate(
    s: Session,
    element: Ref,
    axis: Annotated[Ref, Field(description="Rotation axis: a line or straight edge.")],
    angle: Angle,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Rotated copy of a wireframe element or surface."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewRotate(refs.resolve(s, d, p, element), refs.resolve(s, d, p, axis), angle)

    return _build(s, "Rotate", name, geo_set, make)


@tool("gsd", tier="write")
def catia_new_geometrical_set(s: Session, name: Annotated[str, Field(min_length=1)]) -> dict:
    """Create a geometrical set and put it in work: elements built later in this session go there instead of KBE_Geo.
    Only when the user asks for a set of their own."""
    _, part = s.part_doc()
    if s.name_taken(part, name):
        raise ValidationError_(f"{name!r} already exists.")
    hb = part.HybridBodies.Add()
    hb.Name = name
    part.InWorkObject = hb
    containers.choose(s, part, hb)
    return {"ok": True, "name": str(hb.Name)}
