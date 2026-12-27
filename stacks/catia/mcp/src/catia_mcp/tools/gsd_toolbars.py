"""Generative Shape Design, the rest of the Wireframe, Surfaces and Operations toolbars.

gsd.py has the common commands (point, line, plane offset / angle / normal / 3 points, circle, spline, projection,
intersection, extrude, revolve, offset, sweep, multi-sections, fill, blend, join, split, trim, symmetry, translate,
rotate); this module adds the other commands of the three toolbars that the Automation API offers.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from pydantic import Field

from ..core import refs
from ..core.errors import FeatureError, ValidationError_
from ..core.features import FeatureBuilder
from ..core.session import Session, iter_collection
from ..registry import tool
from ._types import Angle, NewName, Ref, RefList
from .gsd import Direction, GeoSet, _build, _direction, _target_set


def _r(s: Session, d: Any, p: Any, token: str) -> Any:
    return refs.resolve(s, d, p, token)


def _try_orientations(build: Any, combos: list[tuple[int, int]]) -> dict:
    """Build with each orientation pair until CATIA accepts one (which pair works depends on the geometry)."""
    last: FeatureError | None = None
    for o1, o2 in combos:
        try:
            return {**build(o1, o2), "orientation1": o1, "orientation2": o2}
        except FeatureError as exc:
            last = exc
    assert last is not None
    raise FeatureError(f"{Exception.__str__(last)} Orientations tried: {combos}.", hint=last.hint)


def _combos(o1: Optional[int], o2: Optional[int]) -> list[tuple[int, int]]:
    order = [(1, -1), (1, 1), (-1, 1), (-1, -1)]  # (1, -1) first: the pair that worked on two crossing lines (R30)
    return [c for c in order if o1 in (None, c[0]) and o2 in (None, c[1])]


# ================================================================== Wireframe: points
@tool("gsd", tier="write")
def catia_gsd_point_on_plane(
    s: Session,
    plane: Annotated[Ref, Field(description="Plane the point lies on.")],
    h: Annotated[float, Field(description="H coordinate on the plane (mm).")],
    v: Annotated[float, Field(description="V coordinate on the plane (mm).")],
    reference_point: Annotated[Optional[Ref], Field(description="Origin of H/V. Default: the plane's origin.")] = None,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Point on a plane at (H, V) from the plane origin or a reference point (Point: On plane)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        if reference_point:
            return f.AddNewPointOnPlaneWithReference(_r(s, d, p, plane), _r(s, d, p, reference_point), h, v)
        return f.AddNewPointOnPlane(_r(s, d, p, plane), h, v)

    try:
        return _build(s, "Point", name, geo_set, make)
    except FeatureError as exc:
        first = exc  # R30: the point-on-plane feature is never up to date; build the same point by coordinates
    doc, part = s.part_doc()
    spa = s.spa(doc)
    try:
        pl = s.vbs_array(spa.GetMeasurable(_r(s, doc, part, plane)), "GetPlane", 9)
        o = (
            s.vbs_array(spa.GetMeasurable(_r(s, doc, part, reference_point)), "GetPoint", 3)
            if reference_point
            else pl[0:3]
        )
    except Exception:  # noqa: BLE001 - not a plane: report the original failure
        raise first from None
    xyz = [o[i] + h * pl[3 + i] + v * pl[6 + i] for i in range(3)]
    out = _build(s, "Point", name, geo_set, lambda d, p, f: f.AddNewPointCoord(*xyz))
    out["warnings"] = [
        *out.get("warnings", []),
        "Point on plane failed in CATIA; built as a coordinate point "
        "(not linked to the plane: it does not follow when the plane moves).",
    ]
    return out


@tool("gsd", tier="write")
def catia_gsd_point_on_surface(
    s: Session,
    surface: Annotated[Ref, Field(description="Surface the point lies on.")],
    direction: Direction,
    distance: Annotated[float, Field(description="Distance along the surface from the reference point (mm).")],
    reference_point: Annotated[
        Optional[Ref], Field(description="Start point on the surface. Default: the surface's middle point.")
    ] = None,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Point on a surface at a distance in a direction from a reference point (Point: On surface)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        sup, dr = _r(s, d, p, surface), _direction(s, d, p, f, direction)
        if reference_point:
            return f.AddNewPointOnSurfaceWithReference(sup, _r(s, d, p, reference_point), dr, distance)
        return f.AddNewPointOnSurface(sup, dr, distance)

    return _build(s, "Point", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_point_center(
    s: Session,
    curve: Annotated[Ref, Field(description="Circle, arc or circular edge.")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Centre point of a circle or arc (Point: Circle / Sphere center)."""
    return _build(s, "Point", name, geo_set, lambda d, p, f: f.AddNewPointCenter(_r(s, d, p, curve)))


@tool("gsd", tier="write")
def catia_gsd_point_between(
    s: Session,
    point1: Ref,
    point2: Ref,
    ratio: Annotated[float, Field(ge=0, le=1, description="0 = point1, 1 = point2, 0.5 = middle.")] = 0.5,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Point between two points at a ratio (Point: Between; 0.5 = midpoint)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewPointBetween(_r(s, d, p, point1), _r(s, d, p, point2), ratio, 1)

    return _build(s, "Point", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_point_tangent(
    s: Session,
    curve: Ref,
    direction: Direction,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Point on a curve where the curve is tangent to a direction (Point: Tangent on curve)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewPointTangent(_r(s, d, p, curve), _direction(s, d, p, f, direction))

    return _build(s, "Point", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_extremum(
    s: Session,
    element: Annotated[Ref, Field(description="Curve, surface or solid.")],
    direction: Direction,
    maximum: Annotated[bool, Field(description="True: furthest along the direction; False: nearest.")] = True,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Extreme element (point, edge or face) of an element in a direction, e.g. the highest point (Extremum)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewExtremum(_r(s, d, p, element), _direction(s, d, p, f, direction), 1 if maximum else 0)

    return _build(s, "Extremum", name, geo_set, make)


# ================================================================== Wireframe: lines, polyline
@tool("gsd", tier="write")
def catia_gsd_line_angle(
    s: Session,
    curve: Annotated[Ref, Field(description="Reference curve.")],
    surface: Annotated[Ref, Field(description="Support surface or plane containing the curve.")],
    point: Annotated[Ref, Field(description="Point on the curve where the line starts.")],
    angle: Angle,
    length: Annotated[float, Field(description="Length in the line direction (mm).")],
    length_back: Annotated[float, Field(description="Length in the opposite direction (mm).")] = 0.0,
    geodesic: bool = False,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Line at an angle to a curve, on a support, through a point of the curve (Line: Angle/Normal to curve;
    angle 90 = normal to the curve)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        c, sup, pt = _r(s, d, p, curve), _r(s, d, p, surface), _r(s, d, p, point)
        return f.AddNewLineAngle(c, sup, pt, geodesic, -length_back, length, angle, False)

    return _build(s, "Line", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_line_normal(
    s: Session,
    surface: Annotated[Ref, Field(description="Surface or plane.")],
    point: Annotated[Ref, Field(description="Point the line goes through (on or off the surface).")],
    length: Annotated[float, Field(description="Length along the normal (mm).")],
    length_back: Annotated[float, Field(description="Length on the other side (mm).")] = 0.0,
    reverse: bool = False,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Line normal to a surface through a point (Line: Normal to surface)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewLineNormal(_r(s, d, p, surface), _r(s, d, p, point), -length_back, length, reverse)

    return _build(s, "Line", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_line_tangent(
    s: Session,
    curve: Ref,
    point: Annotated[Ref, Field(description="Point on the curve.")],
    length: Annotated[float, Field(description="Length along the tangent (mm).")],
    length_back: Annotated[float, Field(description="Length on the other side (mm).")] = 0.0,
    reverse: bool = False,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Line tangent to a curve at a point of the curve (Line: Tangent to curve)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewLineTangency(_r(s, d, p, curve), _r(s, d, p, point), -length_back, length, reverse)

    return _build(s, "Line", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_polyline(
    s: Session,
    points: Annotated[RefList, Field(min_length=2, description="Vertices in order.")],
    closed: bool = False,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Polyline through points in order, open or closed (Polyline)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        pl = f.AddNewPolyline()
        for i, r in enumerate(refs.resolve_many(s, d, p, points), start=1):
            pl.InsertElement(r, i)
        pl.Closure = closed
        return pl

    return _build(s, "Polyline", name, geo_set, make, vertices=len(points))


# ================================================================== Wireframe: planes
@tool("gsd", tier="write")
def catia_gsd_plane_tangent(
    s: Session,
    surface: Ref,
    point: Annotated[Ref, Field(description="Point on the surface where the plane touches it.")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Plane tangent to a surface at a point (Plane: Tangent to surface)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewPlaneTangent(_r(s, d, p, surface), _r(s, d, p, point))

    return _build(s, "Plane", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_plane_through(
    s: Session,
    mode: Annotated[
        Literal["parallel_through_point", "two_lines", "point_and_line", "planar_curve"],
        Field(
            description="parallel_through_point: parallel to `reference` plane through `point`; two_lines: through "
            "`line1` and `line2`; point_and_line: through `point` and `line1`; planar_curve: the plane of `curve`."
        ),
    ],
    reference: Optional[Ref] = None,
    point: Optional[Ref] = None,
    line1: Optional[Ref] = None,
    line2: Optional[Ref] = None,
    curve: Optional[Ref] = None,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Plane through existing elements: parallel through a point, through two lines, through a point and a line,
    or through a planar curve (Plane types)."""
    need = {
        "parallel_through_point": ("reference", "point"),
        "two_lines": ("line1", "line2"),
        "point_and_line": ("point", "line1"),
        "planar_curve": ("curve",),
    }[mode]
    given = {"reference": reference, "point": point, "line1": line1, "line2": line2, "curve": curve}
    missing = [k for k in need if not given[k]]
    if missing:
        raise ValidationError_(f"mode {mode} needs: {', '.join(missing)}")

    def make(d: Any, p: Any, f: Any) -> Any:
        a = [_r(s, d, p, given[k]) for k in need]
        if mode == "parallel_through_point":
            return f.AddNewPlaneOffsetPt(*a)
        if mode == "two_lines":
            return f.AddNewPlane2Lines(*a)
        if mode == "point_and_line":
            return f.AddNewPlane1Line1Pt(a[1], a[0])  # line first, then point
        return f.AddNewPlane1Curve(*a)

    return _build(s, "Plane", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_plane_equation(
    s: Session,
    a: float,
    b: float,
    c: float,
    d: Annotated[float, Field(description="Ax + By + Cz = D (mm).")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Plane from its equation Ax + By + Cz = D (Plane: Equation)."""
    return _build(s, "Plane", name, geo_set, lambda doc, p, f: f.AddNewPlaneEquation(a, b, c, d))


# ================================================================== Wireframe: curves
@tool("gsd", tier="write")
def catia_gsd_combine(
    s: Session,
    curve1: Ref,
    curve2: Ref,
    nearest: Annotated[bool, Field(description="Keep only the nearest solution when there are several.")] = False,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Combined curve: intersection of the extrusions of two curves (Combine, normal mode)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewCombine(_r(s, d, p, curve1), _r(s, d, p, curve2), 1 if nearest else 0)

    return _build(s, "Combine", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_reflect_line(
    s: Session,
    support: Annotated[Ref, Field(description="Surface.")],
    direction: Direction,
    angle: Annotated[float, Field(description="Angle between the direction and the surface normal (deg).")] = 90.0,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Reflect line: curve on a surface where the normal makes a given angle with a direction (silhouette at 90°)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewReflectLine(_r(s, d, p, support), _direction(s, d, p, f, direction), angle, 1, 1)

    return _build(s, "ReflectLine", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_parallel_curve(
    s: Session,
    curve: Ref,
    support: Annotated[Ref, Field(description="Plane or surface containing the curve.")],
    distance: Annotated[
        float, Field(description="Offset distance on the support (mm); ignored with through_point.")
    ] = 0.0,
    reverse: bool = False,
    geodesic: bool = False,
    through_point: Annotated[
        Optional[Ref],
        Field(description="Point the parallel curve must pass through (offset solved, side chosen automatically)."),
    ] = None,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Curve parallel to a curve at a distance on a support (Parallel Curve), or through a point on the support.

    With through_point the offset is solved numerically (geodesic) and 'deviation_mm' gives the remaining
    distance from the point to the curve (0 = through it).
    """
    if through_point:
        from .support import _parallel_through

        return {"ok": True, **_parallel_through(s, curve, support, through_point, name, geo_set)}

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewCurvePar(_r(s, d, p, curve), _r(s, d, p, support), distance, reverse, geodesic)

    return _build(s, "Parallel", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_corner(
    s: Session,
    element1: Annotated[Ref, Field(description="First curve or point.")],
    element2: Annotated[Ref, Field(description="Second curve.")],
    support: Annotated[Ref, Field(description="Plane or surface the curves lie on.")],
    radius: Annotated[float, Field(gt=0, description="Corner radius (mm).")],
    trim: Annotated[bool, Field(description="Trim the two curves and join them with the corner.")] = False,
    orientation1: Annotated[
        Optional[Literal[1, -1]], Field(description="Side of element1. Default: each side is tried.")
    ] = None,
    orientation2: Annotated[
        Optional[Literal[1, -1]], Field(description="Side of element2. Default: each side is tried.")
    ] = None,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Corner (fillet arc) between two curves on a support (Corner).

    Which orientations work depends on the geometry; without them every pair is tried and the one used is returned.
    """

    def build(o1: int, o2: int) -> dict:
        def make(d: Any, p: Any, f: Any) -> Any:
            e1, e2, sup = _r(s, d, p, element1), _r(s, d, p, element2), _r(s, d, p, support)
            return f.AddNewCorner(e1, e2, sup, radius, o1, o2, trim)

        return _build(s, "Corner", name, geo_set, make)

    return _try_orientations(build, _combos(orientation1, orientation2))


_CONTINUITY = {"point": 0, "tangency": 1, "curvature": 2}


@tool("gsd", tier="write")
def catia_gsd_connect_curve(
    s: Session,
    curve1: Ref,
    point1: Annotated[Ref, Field(description="Point on curve1 where the connection starts.")],
    curve2: Ref,
    point2: Annotated[Ref, Field(description="Point on curve2 where the connection ends.")],
    continuity: Literal["point", "tangency", "curvature"] = "tangency",
    tension: Annotated[float, Field(gt=0)] = 1.0,
    trim: bool = False,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Connect curve joining two curves at given points with point / tangent / curvature continuity."""

    def make(d: Any, p: Any, f: Any) -> Any:
        c = _CONTINUITY[continuity]
        a = (_r(s, d, p, curve1), _r(s, d, p, point1), 1, c, tension)
        b = (_r(s, d, p, curve2), _r(s, d, p, point2), 1, c, tension)
        return f.AddNewConnect(*a, *b, trim)

    return _build(s, "Connect", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_helix(
    s: Session,
    axis: Annotated[Ref, Field(description="Axis line.")],
    start_point: Annotated[Ref, Field(description="Start point (its distance to the axis is the radius).")],
    pitch: Annotated[float, Field(gt=0, description="Pitch (mm per turn).")],
    height: Annotated[float, Field(gt=0, description="Height along the axis (mm).")],
    clockwise: bool = False,
    taper_angle: Annotated[float, Field(description="Taper angle (deg), 0 = cylindrical.")] = 0.0,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Helix around an axis from a start point (Helix)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        ax, start = _r(s, d, p, axis), _r(s, d, p, start_point)
        return f.AddNewHelix(ax, False, start, pitch, height, clockwise, 0.0, taper_angle, False)

    return _build(s, "Helix", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_spine(
    s: Session,
    sections: Annotated[
        Optional[list[str]], Field(description="Planar sections (or planes) the spine is normal to, in order.")
    ] = None,
    guides: Annotated[Optional[list[str]], Field(description="Guide curves.")] = None,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Spine curve normal to sections / planes, optionally following guides (Spine, for sweeps and multi-sections).

    At least one section is required.
    """
    if not sections:
        raise ValidationError_(
            "give at least one section: CATIA does not build a spine from guides alone (R30); guides are optional."
        )

    def make(d: Any, p: Any, f: Any) -> Any:
        sp = f.AddNewSpine()
        for r in refs.resolve_many(s, d, p, sections) if sections else []:
            sp.AddSection(r)
        for r in refs.resolve_many(s, d, p, guides) if guides else []:
            sp.AddGuide(r)
        return sp

    return _build(s, "Spine", name, geo_set, make)


# ================================================================== Surfaces
@tool("gsd", tier="write")
def catia_gsd_sphere(
    s: Session,
    center: Ref,
    radius: Annotated[float, Field(gt=0, description="Radius (mm).")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Whole spherical surface around a centre point (Sphere)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        sp = f.AddNewSphere(_r(s, d, p, center), None, radius, -90.0, 90.0, 0.0, 360.0)
        sp.Limitation = 1  # whole sphere (a property, not a method)
        return sp

    return _build(s, "Sphere", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_cylinder(
    s: Session,
    center: Annotated[Ref, Field(description="Point on the axis.")],
    radius: Annotated[float, Field(gt=0, description="Radius (mm).")],
    direction: Direction,
    length1: Annotated[float, Field(description="Length along the direction (mm).")],
    length2: Annotated[float, Field(description="Length in the opposite direction (mm).")] = 0.0,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Cylindrical surface around a point and a direction (Cylinder)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewCylinder(_r(s, d, p, center), radius, length1, length2, _direction(s, d, p, f, direction))

    return _build(s, "Cylinder", name, geo_set, make)


# ================================================================== Operations
@tool("gsd", tier="write")
def catia_gsd_healing(
    s: Session,
    elements: Annotated[RefList, Field(description="Surfaces to heal (close small gaps between them).")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Healing: close small gaps between surfaces (default merging distance)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        r = refs.resolve_many(s, d, p, elements)
        h = f.AddNewHealing(r[0])
        for extra in r[1:]:
            h.AddBodyToHeal(extra)
        return h

    return _build(s, "Healing", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_curve_smooth(
    s: Session,
    curve: Ref,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Curve smooth: remove small tangency / curvature discontinuities of a curve (default thresholds)."""
    return _build(s, "CurveSmooth", name, geo_set, lambda d, p, f: f.AddNewCurveSmooth(_r(s, d, p, curve)))


@tool("gsd", tier="write")
def catia_gsd_boundary(
    s: Session,
    surface: Ref,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Boundary curve of a surface (Boundary, complete boundary)."""
    return _build(s, "Boundary", name, geo_set, lambda d, p, f: f.AddNewBoundaryOfSurface(_r(s, d, p, surface)))


_PROPAGATION = {"point": 1, "tangent": 2, "none": 3}


@tool("gsd", tier="write")
def catia_gsd_extract(
    s: Session,
    element: Annotated[Ref, Field(description="Face, edge or element to extract (e.g. a face of a solid).")],
    propagation: Annotated[
        Literal["point", "tangent", "none"],
        Field(description="Also take neighbours connected by point continuity, by tangency, or nothing."),
    ] = "none",
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Extract a face or edge (with tangent / point propagation) as a separate surface or curve (Extract)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        ex = f.AddNewExtract(_r(s, d, p, element))
        ex.PropagationType = _PROPAGATION[propagation]
        return ex

    return _build(s, "Extract", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_shape_fillet(
    s: Session,
    surface1: Ref,
    surface2: Ref,
    radius: Annotated[float, Field(gt=0, description="Fillet radius (mm).")],
    flip1: Annotated[
        Optional[bool], Field(description="Fillet on the other side of surface1. Default: both sides are tried.")
    ] = None,
    flip2: Annotated[
        Optional[bool], Field(description="Fillet on the other side of surface2. Default: both sides are tried.")
    ] = None,
    trim: Annotated[bool, Field(description="Trim both surfaces and join them with the fillet.")] = True,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Bi-tangent fillet between two surfaces (Shape Fillet).

    The fillet side matters: without flip1 / flip2 each side is tried and the one used is returned. A failure
    message such as 'Radius too large' often means a wrong side, or surfaces that are too small for the radius.
    Use bounded surfaces, not infinite planes.
    """

    def build(o1: int, o2: int) -> dict:
        def make(d: Any, p: Any, f: Any) -> Any:
            a, b = _r(s, d, p, surface1), _r(s, d, p, surface2)
            return f.AddNewFilletBiTangent(a, b, radius, o1, o2, 1 if trim else 0, 0)

        return _build(s, "Fillet", name, geo_set, make)

    side = {None: None, False: 1, True: -1}
    out = _try_orientations(build, _combos(side[flip1], side[flip2]))
    out["flip1"], out["flip2"] = out.pop("orientation1") == -1, out.pop("orientation2") == -1
    return out


@tool("gsd", tier="write")
def catia_gsd_tritangent_fillet(
    s: Session,
    surface1: Ref,
    surface2: Ref,
    removed: Annotated[Ref, Field(description="Surface replaced by the fillet (between surface1 and surface2).")],
    trim: bool = True,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Tritangent fillet: replaces a surface by a fillet tangent to it and to two others (Tritangent Fillet)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        a, b, c = _r(s, d, p, surface1), _r(s, d, p, surface2), _r(s, d, p, removed)
        return f.AddNewFilletTriTangent(a, b, c, 1, 1, 1, 1 if trim else 0, 0)

    return _build(s, "Fillet", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_edge_fillet(
    s: Session,
    edge: Annotated[Ref, Field(description="Sharp edge of a joined surface.")],
    radius: Annotated[float, Field(gt=0, description="Fillet radius (mm).")],
    tangent_propagation: bool = True,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Constant-radius fillet on an edge of a surface (Edge Fillet)."""
    doc, part = s.part_doc()
    hb = _target_set(s, part, geo_set)
    part.InWorkObject = hb  # ShapeFactory puts the surface fillet in the in-work geometrical set
    with FeatureBuilder(s, doc, part, label="EdgeFillet", name=name, solid=False) as fb:
        # a ShapeFactory method (not HybridShapeFactory): the surface variant of the solid edge fillet
        fb.track(
            part.ShapeFactory.AddNewSurfaceEdgeFilletWithConstantRadius(
                _r(s, doc, part, edge), 1 if tangent_propagation else 0, radius
            )
        )
        return fb.commit(geometrical_set=str(hb.Name))


@tool("gsd", tier="write")
def catia_gsd_scaling(
    s: Session,
    element: Ref,
    center: Annotated[Ref, Field(description="Reference point (or plane) of the scaling.")],
    ratio: Annotated[float, Field(gt=0, description="Scale factor, 1 = unchanged.")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Scaled copy of an element about a point (Scaling)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewHybridScaling(_r(s, d, p, element), _r(s, d, p, center), ratio)

    return _build(s, "Scaling", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_affinity(
    s: Session,
    element: Ref,
    x_ratio: Annotated[float, Field(gt=0)] = 1.0,
    y_ratio: Annotated[float, Field(gt=0)] = 1.0,
    z_ratio: Annotated[float, Field(gt=0)] = 1.0,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Copy of an element scaled differently along X, Y and Z of the absolute axis system (Affinity)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewAffinity(_r(s, d, p, element), x_ratio, y_ratio, z_ratio)

    return _build(s, "Affinity", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_axis_to_axis(
    s: Session,
    element: Ref,
    reference_axis: Annotated[Ref, Field(description="Axis system the element is in now.")],
    target_axis: Annotated[Ref, Field(description="Axis system to move it to.")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Copy of an element moved from one axis system to another (Axis To Axis)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewAxisToAxis(_r(s, d, p, element), _r(s, d, p, reference_axis), _r(s, d, p, target_axis))

    return _build(s, "AxisToAxis", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_extrapolate(
    s: Session,
    boundary: Annotated[
        Ref,
        Field(
            description="Edge of the surface as an edge token (e.g. 'edge@x,y,z@Surface'), or the curve's end point. "
            "The output of catia_gsd_boundary is not accepted (R30)."
        ),
    ],
    element: Annotated[Ref, Field(description="Surface or curve to extend.")],
    length: Annotated[float, Field(gt=0, description="Extension length (mm).")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Extend a surface or curve beyond a boundary by a length (Extrapolate, length mode)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewExtrapolLength(_r(s, d, p, boundary), _r(s, d, p, element), length)

    return _build(s, "Extrapol", name, geo_set, make)


@tool("gsd", tier="write")
def catia_gsd_invert_orientation(
    s: Session,
    element: Annotated[Ref, Field(description="Surface or curve.")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Copy of a surface or curve with the orientation reversed (Invert Orientation)."""
    return _build(s, "Inverse", name, geo_set, lambda d, p, f: f.AddNewInverse(_r(s, d, p, element), -1))


@tool("gsd", tier="write")
def catia_gsd_near(
    s: Session,
    element: Annotated[Ref, Field(description="Element made of several separate pieces.")],
    reference: Annotated[Ref, Field(description="Element the wanted piece is nearest to.")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """The piece of a multi-piece element nearest to a reference (Near / Far)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        return f.AddNewNear(_r(s, d, p, element), _r(s, d, p, reference))

    return _build(s, "Near", name, geo_set, make)


# ================================================================== query
# Definition properties the HybridShape interfaces share; each element has only some of them.
_VALUE_PROPS = (
    "X", "Y", "Z", "Ratio", "Distance", "Offset", "Angle", "Radius", "FirstRadius", "SecondRadius",
    "Pitch", "Height", "StartingAngle", "BeginOffset", "EndOffset", "Length", "Tolerance",
    "XRatio", "YRatio", "ZRatio", "PropagationType", "Orientation", "Type", "FirstLimitType", "SecondLimitType",
)  # fmt: skip
_INPUT_PROPS = (
    "Point", "Point1", "Point2", "Curve", "Curve1", "Curve2", "Support", "Surface", "Plane", "Line", "Axis",
    "Center", "Direction", "Element", "Elem", "ElemToExtract", "FirstElem", "SecondElem", "FirstSupport",
    "SecondSupport", "Boundary", "Origin", "Reference", "Spine", "FirstUptoElement", "SecondUptoElement",
)  # fmt: skip


def _value(v: Any) -> Any:
    inner = getattr(v, "Value", v)  # Length / Angle / RealParam objects carry .Value
    if isinstance(inner, bool) or not isinstance(inner, (int, float)):
        return None
    return round(float(inner), 6)


def _input_name(v: Any) -> Optional[str]:
    for attr in ("DisplayName", "Name"):
        try:
            n = getattr(v, attr)
        except Exception:  # noqa: BLE001 - not this kind of object
            continue
        if isinstance(n, str) and n:
            return n
    return None


@tool("gsd", tier="read")
def catia_gsd_inspect(
    s: Session,
    target: Annotated[str, Field(description="Tree name of a wireframe / surface element, e.g. 'Helix.1'.")],
) -> dict:
    """Read back a wireframe or surface element: its type, defining values, input elements and geometry.

    Use it after any catia_gsd_* tool to check what was built. Returns 'type' (e.g. 'HybridShapeHelix'),
    'geo_set', 'values' (radius, pitch, offset, angle, ratio, coordinates... whichever the type has),
    'inputs' (property -> name of the element it was built from) and 'geometry' (as catia_measure:
    point xyz, length, area, end points, plane normal) when CATIA can evaluate the element.
    """
    from ..core.session import type_name
    from .measure import _measure_all

    doc, part = s.part_doc()
    obj = s.find(part, target)
    values: dict[str, Any] = {}
    inputs: dict[str, str] = {}
    for prop in _VALUE_PROPS:
        try:
            v = _value(getattr(obj, prop))
        except Exception:  # noqa: BLE001 - property not on this type
            continue
        if v is not None:
            values[prop] = v
    for prop in _INPUT_PROPS:
        try:
            n = _input_name(getattr(obj, prop))
        except Exception:  # noqa: BLE001
            continue
        if n:
            inputs[prop] = n
    out: dict[str, Any] = {"target": target, "type": type_name(obj), "values": values, "inputs": inputs}
    try:
        out["geo_set"] = str(obj.Parent.Parent.Name)  # HybridShapes collection -> geometrical set
    except Exception:  # noqa: BLE001
        pass
    try:
        owner = refs.solid_owner(part, str(obj.Name))  # a solid feature is measured as its body
        if owner != str(obj.Name):
            obj, out["measured_body"] = s.find(part, owner), owner
        out["geometry"] = _measure_all(s, s.spa(doc).GetMeasurable(s.ref(part, obj)))
    except Exception as exc:  # noqa: BLE001 - not evaluable (not updated, failed)
        out["geometry_error"] = str(exc)[:200]
    return out


# ================================================================== Surfaces: line sweep, templates
_SWEEP_LINE_MODES = {"reference_surface": 4, "tangency_surface": 5}  # CATGSMLinearSweep_GuideAndRefSurfaceAngle / ..


@tool("gsd", tier="write")
def catia_gsd_sweep_line(
    s: Session,
    guide: Annotated[Ref, Field(description="Guide curve the line profile is swept along.")],
    surface: Annotated[Ref, Field(description="Reference surface (angle is measured to it) or tangency surface.")],
    mode: Annotated[
        Literal["reference_surface", "tangency_surface"],
        Field(
            description="'reference_surface': line at 'angle' to the surface (90 = normal to it), lengths from "
            "the guide; 'tangency_surface': line from the guide tangent to the surface."
        ),
    ] = "reference_surface",
    angle: Annotated[float, Field(description="reference_surface: angle to the surface (deg).")] = 90.0,
    length1: Annotated[float, Field(description="Length on one side of the guide (mm).")] = 20.0,
    length2: Annotated[float, Field(description="Length on the other side (mm).")] = 0.0,
    solution: Annotated[
        Optional[int], Field(description="Solution number (1..4). Default: try 1, 2, 3, 4 until CATIA accepts one.")
    ] = None,
    spine: Annotated[Optional[Ref], Field(description="Spine curve. Default: the guide.")] = None,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Line sweep (Sweep > Line profile) with a reference surface or a tangency surface.

    For a support that follows a part edge: guide = the edge (or a curve on surface A), surface = A with
    angle 90 gives a surface normal to A; mode 'tangency_surface' with surface = B gives a surface tangent to B.
    Several solutions exist: check the result with catia_gsd_inspect / a screenshot and pass another
    'solution' if it points the wrong way.
    """
    m = _SWEEP_LINE_MODES[mode]
    # which property takes the surface for mode 5 is not documented: FirstGuideSurf first, then SecondGuideSurf
    props = ["FirstGuideSurf"] if m == 4 else ["FirstGuideSurf", "SecondGuideSurf"]
    tries = [(p, n) for p in props for n in ([solution] if solution else [1, 2, 3, 4])]
    last: FeatureError | None = None
    for prop, sol in tries:

        def make(d: Any, p: Any, f: Any, prop: str = prop, sol: int = sol) -> Any:
            sw = f.AddNewSweepLine(_r(s, d, p, guide))
            sw.Mode = m
            setattr(sw, prop, _r(s, d, p, surface))
            if m == 4:
                sw.SetAngle(1, angle)
            sw.SetLength(1, length1)
            sw.SetLength(2, length2)
            sw.SolutionNo = sol
            if spine:
                sw.Spine = _r(s, d, p, spine)
            return sw

        try:
            return _build(s, "Sweep", name, geo_set, make, mode=mode, surface_property=prop, solution=sol)
        except FeatureError as exc:
            last = exc
    assert last is not None
    raise FeatureError(f"{Exception.__str__(last)} Tried (property, solution): {tries}.", hint=last.hint)


@tool("gsd", tier="write")
def catia_instantiate_template(
    s: Session,
    template_path: Annotated[str, Field(description="Full path of the CATPart that holds the PowerCopy / UDF.")],
    template_name: Annotated[str, Field(description="Name of the PowerCopy / UDF in that part, e.g. 'SupportSweep'.")],
    inputs: Annotated[
        dict[str, Ref],
        Field(
            description="Input role (as named when the template was defined) -> element, e.g. "
            "{'Guide': 'Curve.3', 'SurfaceA': 'Extract.1', 'SurfaceB': 'Extract.2'}."
        ),
    ],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Instantiate a PowerCopy / User Feature from a template part into the active part.

    The way to automate commands the Automation API does not offer (e.g. Adaptive Sweep): the designer builds
    the feature once by hand, publishes it as a PowerCopy with named inputs, and this tool replays it on new
    inputs. Returns the instance and the elements it created; check them with catia_gsd_inspect.
    """
    template_path = str(s.check_path(template_path, for_write=False))  # inside CATIA_MCP_WORKDIR, and exists
    doc, part = s.part_doc()
    hb = _target_set(s, part, geo_set)
    part.InWorkObject = hb
    before = {str(x.Name) for x in _shapes(hb)}
    factory = part.GetCustomerFactory("InstanceFactory")
    opened = None
    try:
        factory.BeginInstanceFactory(template_name, template_path)
    except Exception:  # noqa: BLE001 - some releases need the template document open
        try:
            opened = s.app.Documents.Open(template_path)
            doc.Activate()
            factory.BeginInstanceFactory(template_name, template_path)
        except Exception as exc:  # noqa: BLE001
            raise ValidationError_(
                f"Template {template_name!r} not found in {template_path}: {exc}",
                hint="Check the path and the PowerCopy / UDF name (Insert > Knowledge Templates in CATIA).",
            ) from exc
    try:
        factory.BeginInstantiate()
        for role, token in inputs.items():
            factory.PutInputData(role, _r(s, doc, part, token))
        with FeatureBuilder(s, doc, part, label="Template", name=name, solid=False) as fb:
            fb.track(factory.Instantiate())
            factory.EndInstantiate()
            out = fb.commit(geometrical_set=str(hb.Name), template=template_name)
    finally:
        try:
            factory.EndInstanceFactory()
        except Exception:  # noqa: BLE001
            pass
        if opened is not None:
            try:
                opened.Close()
            except Exception:  # noqa: BLE001
                pass
    out["created"] = [str(x.Name) for x in _shapes(hb) if str(x.Name) not in before]
    return out


def _shapes(hb: Any) -> list[Any]:
    return list(iter_collection(hb.HybridShapes))
