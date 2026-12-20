"""Checking fixture: surface curvature (flange or panel), cut by an axis plane, circles on a surface.

- curvature: points around the boundary (and inside) of each surface and the surface normal there; for every pair
  of points, the radius of the arc that turns one normal into the other over their distance
  (R = d / (2 sin(angle / 2))). A flange (hem roll) has a small radius, the outer panel a large one;
- cut by an axis: split by the plane through the axis-system origin normal to one of its axes, keeping the side the
  user gives (else the side of the element's centre of gravity) - checked on the result's centre of gravity, flipped
  if CATIA kept the other side;
- circles: centres along the outer contour of the surface (a curve parallel to it, inside the surface at the edge
  distance + radius), spaced by diameter + gap; each centre is checked (distance to every boundary, holes included,
  minus the radius; distance to the other circles), then all circles go in one sketch on a plane normal to the
  direction the user gives (default: the surface normal at its centre).
"""

from __future__ import annotations

import math
from typing import Annotated, Any, Literal, Optional, Union

from pydantic import Field

from ..core import refs
from ..core.errors import FeatureError, ValidationError_
from ..core.session import Session, iter_collection
from ..core.sketcher import CircleEl
from ..registry import tool
from ._types import NewName, Ref
from .frame import _FAR, _axes, _cog, _dot, _scratch
from .gsd import GeoSet, catia_gsd_point, catia_gsd_point_on_curve, catia_gsd_project, catia_gsd_split
from .gsd_toolbars import (
    catia_gsd_boundary,
    catia_gsd_extract,
    catia_gsd_extremum,
    catia_gsd_line_normal,
    catia_gsd_near,
    catia_gsd_parallel_curve,
    catia_gsd_plane_equation,
)
from .sketch import catia_create_sketch, catia_sketch_add
from .support import _default_set, _delete, _dist, _hide, _line_dir, _plane_normal, _xyz

CUT_CONSTRUCTION = "CutConstruction"
CIRCLE_CONSTRUCTION = "CircleConstruction"
_MAX_GRID = 400  # candidate centres tried at most (each is a projection in CATIA)

Axis = Annotated[Literal["X", "Y", "Z"], Field(description="Axis of the axis system.")]
AxisSystem = Annotated[
    Optional[str], Field(description="Axis system name (e.g. 'Axis System.1'). Default: the absolute axes.")
]


def _sub(a: list[float], b: list[float]) -> list[float]:
    return [a[i] - b[i] for i in range(3)]


def _len(a: list[float]) -> float:
    return math.sqrt(_dot(a, a))


def _reach_one(s: Session, element: str, c: list[float], d: list[float], g: str, tag: str) -> float:
    """How far 'element' reaches from c along the unit vector d (mm): far plane minus its distance to the element."""
    plane = catia_gsd_plane_equation(s, *d, _dot(d, c) + _FAR, name=tag, geo_set=g)["name"]
    try:
        return _FAR - _dist(s, plane, element)
    finally:
        _delete(s, plane)


def _is_face(ref: str) -> bool:
    """A face of a solid (face#N, face@x,y,z, a selected face 'Selection_RSur:(Face:...'), not a surface feature."""
    r = ref.strip().lower()
    return r.startswith(("face#", "face@")) or ("rsur:" in r and "face:" in r)


def _as_surface(s: Session, ref: str, tag: str, g: str) -> str:
    """A surface feature for 'ref': a face of a solid is extracted first (Boundary, Split, Parallel Curve... refuse
    a face of a solid: CATIA 'Selected element(s) not allowed for this operation')."""
    if not _is_face(ref):
        return ref
    return catia_gsd_extract(s, ref, propagation="none", name=f"{tag}_Srf", geo_set=g)["name"]


# ================================================================== curvature
def _samples(s: Session, surface: str, count: int, tag: str, g: str) -> list[tuple[list[float], list[float]]]:
    """(point, normal) around the boundary, at the centre and between opposite boundary points."""
    boundary = catia_gsd_boundary(s, surface, name=f"{tag}_Bnd", geo_set=g)["name"]
    cog = catia_gsd_point(s, *_cog(s, surface), name=f"{tag}_Cog", geo_set=g)["name"]
    start = catia_gsd_project(s, cog, boundary, name=f"{tag}_B0", geo_set=g)["name"]
    names = [start]
    for k in range(1, count):
        out = catia_gsd_point_on_curve(s, boundary, k / count, reference_point=start, name=f"{tag}_B{k}", geo_set=g)
        names.append(out["name"])
    xyz = {n: _xyz(s, n) for n in names}
    inner = [(cog, f"{tag}_Mid")]
    half = count // 2
    for k in range(half):
        a, b = xyz[names[k]], xyz[names[k + half]]
        mid = catia_gsd_point(s, *[(a[i] + b[i]) / 2 for i in range(3)], name=f"{tag}_M{k}r", geo_set=g)["name"]
        inner.append((mid, f"{tag}_M{k}"))
    for raw, label in inner:
        try:  # off the surface (e.g. a strongly curved strip): no inner point there
            names.append(catia_gsd_project(s, raw, surface, name=label, geo_set=g)["name"])
        except FeatureError:
            pass
    out_pts = []
    for n in names:
        try:  # 12-20 field log: the normal line at a point on the surface edge can fail ('Line could not be built')
            line = catia_gsd_line_normal(s, surface, n, 10.0, name=f"{n}_N", geo_set=g)["name"]
        except FeatureError:
            continue
        out_pts.append((xyz.get(n) or _xyz(s, n), _line_dir(s, line)))
    if len(out_pts) < 3:
        raise FeatureError(
            f"Only {len(out_pts)} surface normals could be built on '{surface}'.",
            hint="Extract the face first (catia_gsd_extract), or pass a surface feature.",
        )
    return out_pts


def _curvature(pts: list[tuple[list[float], list[float]]]) -> dict[str, Any]:
    radii: list[float] = []
    spread = 0.0
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            (pa, na), (pb, nb) = pts[i], pts[j]
            d = _len(_sub(pa, pb))
            if d < 1e-6:
                continue
            angle = math.acos(max(-1.0, min(1.0, _dot(na, nb))))
            spread = max(spread, angle)
            if angle > 1e-4:
                radii.append(d / (2 * math.sin(angle / 2)))
    radii.sort()
    r = (lambda x: round(x, 3)) if radii else (lambda x: None)
    return {
        "min_radius_mm": r(radii[0]) if radii else None,
        "median_radius_mm": r(radii[len(radii) // 2]) if radii else None,
        "max_curvature_per_mm": round(1 / radii[0], 6) if radii else 0.0,
        "normal_spread_deg": round(math.degrees(spread), 3),
        "samples": len(pts),
    }


@tool("measure", tier="read")
def catia_surface_curvature(
    s: Session,
    surfaces: Annotated[list[Ref], Field(min_length=1, max_length=10, description="Surfaces to compare.")],
    samples: Annotated[int, Field(ge=6, le=40, description="Points around each boundary.")] = 16,
    flange_radius: Annotated[
        float, Field(gt=0, description="A surface bending tighter than this (mm) is reported as a flange.")
    ] = 50.0,
) -> dict:
    """Overall curvature of surfaces, to tell a flange (hem roll) from the outer panel (read only).

    For each surface: points around its boundary, at its centre and between opposite boundary points, with the
    surface normal at each; for every pair the radius of the arc turning one normal into the other over their
    distance. Returns per surface the tightest ('min_radius_mm') and typical ('median_radius_mm') radius, the
    largest angle between normals ('normal_spread_deg') and 'class' flange / panel (min radius below
    flange_radius); 'most_curved' is the surface with the smallest radius. A face of a solid is extracted first.
    An estimate from samples (a fillet narrower than the sample spacing can be missed); temporary elements are
    removed.
    """
    rows = []
    with _scratch(s) as tmp:
        for k, surface in enumerate(surfaces, 1):
            srf = _as_surface(s, surface, f"Curv{k}", tmp)
            row = {"surface": surface, **_curvature(_samples(s, srf, samples, f"Curv{k}", tmp))}
            r = row["min_radius_mm"]
            row["class"] = "flange" if r is not None and r < flange_radius else "panel"
            rows.append(row)
    ranked = sorted(rows, key=lambda x: x["min_radius_mm"] if x["min_radius_mm"] is not None else math.inf)
    return {
        "surfaces": rows,
        "most_curved": ranked[0]["surface"],
        "flange": [x["surface"] for x in rows if x["class"] == "flange"],
        "flange_radius_mm": flange_radius,
    }


# ================================================================== cut by an axis plane
def _axis(s: Session, axis_system: str | None, axis: str) -> tuple[list[float], list[float]]:
    """Origin and unit direction of one axis of an axis system (absolute axes by default)."""
    if not axis_system:
        return [0.0, 0.0, 0.0], [1.0 if axis == a else 0.0 for a in "XYZ"]
    _, part = s.part_doc()
    ax = next((a for a in iter_collection(part.AxisSystems) if str(a.Name) == axis_system), None)
    if ax is None:
        raise ValidationError_(f"No axis system '{axis_system}' in the part.", hint="Omit it for the absolute axes.")
    d = list(s.vbs_array(ax, f"Get{axis}Axis", 3))
    n = _len(d)
    if n < 1e-12:
        raise FeatureError(f"Axis {axis} of '{axis_system}' has no direction.")
    return list(s.vbs_array(ax, "GetOrigin", 3)), [x / n for x in d]


def _along(s: Session, element: str, o: list[float], d: list[float]) -> float:
    """Position of the element's centre of gravity along d, from o (mm)."""
    return _dot(_sub(_cog(s, element), o), d)


@tool("measure", tier="read")
def catia_extent_along_axis(
    s: Session,
    elements: Annotated[list[Ref], Field(min_length=1, max_length=50, description="Curves, surfaces or bodies.")],
    axis: Axis,
    axis_system: AxisSystem = None,
) -> dict:
    """Where elements lie along one axis of an axis system: min / max coordinate (mm, from the axis origin, exact,
    nothing sampled) and 'side' negative / positive / both (both: the axis plane cuts it). Read only; use it
    before / after catia_cut_by_axis."""
    o, d = _axis(s, axis_system, axis)
    rows = []
    with _scratch(s) as tmp:
        for k, el in enumerate(elements, 1):
            c = _cog(s, el)
            base = _dot(_sub(c, o), d)
            hi = base + _reach_one(s, el, c, d, tmp, f"Ext{k}_P")
            lo = base - _reach_one(s, el, c, [-x for x in d], tmp, f"Ext{k}_N")
            side = "positive" if lo >= -1e-3 else "negative" if hi <= 1e-3 else "both"
            rows.append({"element": el, "min_mm": round(lo, 4), "max_mm": round(hi, 4), "side": side})
    return {"axis": axis, "axis_system": axis_system or "absolute", "origin": o, "direction": d, "elements": rows}


@tool("gsd", tier="write")
def catia_cut_by_axis(
    s: Session,
    element: Annotated[Ref, Field(description="Curve or surface to cut.")],
    axis: Axis,
    axis_system: AxisSystem = None,
    keep: Annotated[
        Optional[Literal["negative", "positive"]],
        Field(
            description="Side to keep: negative = opposite to the axis direction, positive = along it. Not given: "
            "the side where the element's centre of gravity lies (its main part)."
        ),
    ] = None,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Cut a curve or surface by the plane through an axis system's origin normal to one of its axes, keeping the
    side the user gives ('keep'), or without it the side where the element's centre of gravity lies.

    The plane stays in 'CutConstruction', hidden (the split depends on it). The kept side is checked on the result's
    centre of gravity and the split is flipped if CATIA kept the other one ('flipped'). The element must cross
    the plane (catia_extent_along_axis tells where it lies).
    """
    o, d = _axis(s, axis_system, axis)
    kept_by = "user"
    if keep is None:
        at = _along(s, element, o, d)
        if abs(at) < 1e-6:
            raise ValidationError_(
                f"The centre of gravity of {element} lies on the {axis} plane: give 'keep' (negative / positive)."
            )
        keep, kept_by = ("negative" if at < 0 else "positive"), "centre_of_gravity"
    g = geo_set or _default_set(s)
    label = name or "Cut"
    element = _as_surface(s, element, label, CUT_CONSTRUCTION)
    plane = catia_gsd_plane_equation(s, *d, _dot(d, o), name=f"{label}_{axis}Plane", geo_set=CUT_CONSTRUCTION)["name"]
    sign = -1.0 if keep == "negative" else 1.0
    try:
        out = catia_gsd_split(s, element, plane, keep_other_side=False, name=name, geo_set=g)
        side = _along(s, out["name"], o, d)
        flipped = side * sign < 0
        if flipped:
            _delete(s, out["name"])
            out = catia_gsd_split(s, element, plane, keep_other_side=True, name=name, geo_set=g)
            side = _along(s, out["name"], o, d)
    except FeatureError as exc:
        _hide(s, CUT_CONSTRUCTION)
        raise FeatureError(
            f"Cutting {element} by the {axis} plane failed: {exc.args[0] if exc.args else exc}",
            hint="The element probably does not cross the plane: catia_extent_along_axis shows on which side it is.",
        ) from exc
    result = {**out, "plane": plane, "kept": keep, "kept_by": kept_by, "centre_along_axis_mm": round(side, 4)}
    result["flipped"] = flipped
    if side * sign < 0:
        result["warning"] = "The kept part's centre is still on the other side: check the result in CATIA."
    _hide(s, CUT_CONSTRUCTION)
    return result


# ================================================================== circles on a surface
Centres = Annotated[
    Optional[list[Union[str, Annotated[list[float], Field(min_length=3, max_length=3)]]]],
    Field(
        max_length=200,
        description="Centres to use instead of the contour row: point names or [x,y,z] (projected onto the "
        "surface), e.g. proposed after looking at the surface. Each is still checked.",
    ),
]
Diameter = Annotated[float, Field(gt=0, description="Circle diameter (mm).")]
Gap = Annotated[float, Field(ge=0, description="Smallest distance between two circles (edge to edge, mm).")]
EdgeMin = Annotated[float, Field(description="Smallest distance from a circle to the surface boundary (mm).")]
EdgePreferred = Annotated[
    Optional[float],
    Field(description="Preferred distance from the circles to the outer contour (mm, low priority): the row of "
          "centres is laid at this distance + the radius. Default: edge_min."),
]  # fmt: skip
Surface = Annotated[Ref, Field(description="The surface to place circles on (it may have holes).")]
Contour = Annotated[
    Optional[Ref],
    Field(description="Outer contour curve of the surface. Default: found from the boundary (the piece furthest out)."),
]
MaxCount = Annotated[int, Field(ge=1, le=200, description="At most this many circles.")]


def _length(s: Session, name: str) -> float:
    doc, part = s.part_doc()
    return float(s.spa(doc).GetMeasurable(refs.resolve(s, doc, part, name)).Length)


def _outer(s: Session, boundary: str, u: list[float], tag: str, g: str) -> str:
    """The outer loop of a boundary with holes: the piece through the boundary's furthest point along u."""
    try:
        far = catia_gsd_extremum(s, boundary, u, name=f"{tag}_Far", geo_set=g)["name"]
        return catia_gsd_near(s, boundary, far, name=f"{tag}_Outer", geo_set=g)["name"]
    except FeatureError:  # one loop only (or Near refused it): the whole boundary
        return boundary


def _row(s: Session, contour: str, surface: str, offset: float, tag: str, g: str) -> str:
    """The curve parallel to the contour inside the surface at 'offset' (the shorter of the two sides that work)."""
    made = []
    for k, reverse in enumerate((False, True)):
        try:
            out = catia_gsd_parallel_curve(
                s, contour, surface, offset, reverse=reverse, name=f"{tag}_Row{k}", geo_set=g
            )
            made.append((_length(s, out["name"]), out["name"]))
        except FeatureError:
            pass
    if not made:
        raise FeatureError(
            f"No curve parallel to the contour at {offset:g} mm inside {surface}.",
            hint="The surface is narrower than edge distance + radius: lower edge_preferred / edge_min, or give "
            "centres.",
        )
    made.sort()
    for _, other in made[1:]:
        _hide(s, other)
    return made[0][1]


def _place(
    s: Session,
    surface: str,
    diameter: float,
    gap: float,
    edge_min: float,
    edge_preferred: float | None,
    centres: list | None,
    contour: str | None,
    max_count: int,
    tag: str,
    g: str,
) -> tuple[dict[str, Any], list[dict], list[dict]]:
    """(axes at the surface centre, accepted, rejected); each centre {'point','xyz','edge_gap_mm',...}."""
    r = diameter / 2
    pref = edge_min if edge_preferred is None else max(edge_preferred, edge_min)
    surface = _as_surface(s, surface, tag, g)
    try:
        ax = _axes(s, [surface], surface, [1.0, 0.0, 0.0], tag, g)
    except FeatureError:  # X along the surface normal
        ax = _axes(s, [surface], surface, [0.0, 1.0, 0.0], tag, g)
    boundary = catia_gsd_boundary(s, surface, name=f"{tag}_Bnd", geo_set=g)["name"]
    cands: list[tuple[str, str | None]] = []  # (point on the surface, construction point to remove with it)
    if centres:
        for k, c in enumerate(centres, 1):
            raw = c if isinstance(c, str) else catia_gsd_point(s, *c, name=f"{tag}_R{k}", geo_set=g)["name"]
            try:
                on = catia_gsd_project(s, raw, surface, name=f"{tag}_C{k}", geo_set=g)["name"]
            except FeatureError as exc:
                raise FeatureError(f"Centre {c} does not project onto {surface}.") from exc
            cands.append((on, None if isinstance(c, str) else raw))
    else:
        outer = contour or _outer(s, boundary, ax["u"], tag, g)
        row = _row(s, outer, surface, pref + r, tag, g)
        n = max(1, math.floor(_length(s, row) / (diameter + gap)))
        start = catia_gsd_project(s, ax["centre"], row, name=f"{tag}_K0", geo_set=g)["name"]
        cands.append((start, None))
        for i in range(1, n):
            p = catia_gsd_point_on_curve(s, row, i / n, reference_point=start, name=f"{tag}_K{i}", geo_set=g)
            cands.append((p["name"], None))
    rows = []
    for point, raw in cands:
        edge = _dist(s, point, boundary) - r  # to every boundary (holes included) minus the radius
        status = "too_close_to_edge" if edge < edge_min else "below_preferred_edge" if edge < pref - 1e-6 else "ok"
        row = {"point": point, "raw": raw, "xyz": _xyz(s, point), "edge_gap_mm": round(edge, 4), "status": status}
        rows.append(row)
    accepted: list[dict] = []
    rejected = [x for x in rows if x["status"] == "too_close_to_edge"]
    for row in (x for x in rows if x["status"] != "too_close_to_edge"):
        near = min((_len(_sub(row["xyz"], a["xyz"])) - diameter for a in accepted), default=None)
        row["nearest_gap_mm"] = None if near is None else round(near, 4)
        if near is not None and near < gap:
            row["status"] = "too_close_to_circle"
            rejected.append(row)
        elif len(accepted) >= max_count:
            row["status"] = "over_max_count"
            rejected.append(row)
        else:
            accepted.append(row)
    return ax, accepted, rejected


def _public(row: dict) -> dict:
    return {k: v for k, v in row.items() if k != "raw"}


@tool("measure", tier="read")
def catia_circle_centres(
    s: Session,
    surface: Surface,
    diameter: Diameter,
    gap: Gap,
    edge_min: EdgeMin = 0.0,
    edge_preferred: EdgePreferred = None,
    centres: Centres = None,
    contour: Contour = None,
    max_count: MaxCount = 50,
) -> dict:
    """Centres for circles on a surface, checked (read only; catia_circles_on_surface builds them).

    Without 'centres': one row along the outer contour - the curve parallel to it inside the surface at
    edge_preferred (else edge_min) + radius, points spaced evenly by at least diameter + gap. Each point:
    'edge_gap_mm' = distance to the surface boundary (holes included) minus the radius, 'nearest_gap_mm' to the
    nearest kept circle (straight distance minus the diameter); status ok / below_preferred_edge (kept) /
    too_close_to_edge / too_close_to_circle / over_max_count. For other layouts look at the surface and pass
    your own 'centres'.
    """
    with _scratch(s) as tmp:
        _, acc, rej = _place(
            s, surface, diameter, gap, edge_min, edge_preferred, centres, contour, max_count, "Hc", tmp
        )
    return {"count": len(acc), "centres": [_public(x) for x in acc], "rejected": [_public(x) for x in rej]}


def _sketch_axis(s: Session, sketch: str) -> list[float]:
    _, part = s.part_doc()
    return list(s.vbs_array(s.find(part, sketch), "GetAbsoluteAxisData", 9))


def _direction_of(s: Session, direction: Any) -> list[float]:
    if isinstance(direction, list):
        n = _len(direction)
        if n < 1e-12:
            raise ValidationError_("The direction is a zero vector.")
        return [x / n for x in direction]
    try:
        return _line_dir(s, direction)
    except Exception:  # noqa: BLE001 - not a line: a plane gives its normal
        return _plane_normal(s, direction)


@tool("gsd", tier="write")
def catia_circles_on_surface(
    s: Session,
    surface: Surface,
    diameter: Diameter,
    gap: Gap,
    edge_min: EdgeMin = 0.0,
    edge_preferred: EdgePreferred = None,
    direction: Annotated[
        Optional[Union[Annotated[list[float], Field(min_length=3, max_length=3)], str]],
        Field(
            description="Direction of the circles: [dx,dy,dz], a line, or a plane (its normal). The sketch plane "
            "is normal to it. Default: the surface normal at its centre."
        ),
    ] = None,
    centres: Centres = None,
    contour: Contour = None,
    max_count: MaxCount = 50,
    name: Annotated[str, Field(min_length=1, max_length=30, description="Prefix of the new elements.")] = "Circle",
) -> dict:
    """Circles of a diameter on a surface (which may have holes), in one sketch.

    Centre points first (as catia_circle_centres: a row along the outer contour, or the given centres), each
    checked against the boundary (holes included: distance minus radius >= edge_min) and the other circles
    (gap); then one sketch <name>_Sketch on a plane through the surface centre normal to 'direction' (default the
    surface normal there), with a circle at each kept centre (seen along the direction). The centre points and
    the plane stay in 'CircleConstruction', hidden; rejected centres are listed with the reason.
    """
    g = CIRCLE_CONSTRUCTION
    ax, acc, rej = _place(s, surface, diameter, gap, edge_min, edge_preferred, centres, contour, max_count, name, g)
    if not acc:
        _hide(s, g)
        raise FeatureError(
            f"No circle fits: {len(rej)} centres rejected.",
            hint="Lower edge_min / gap, or give centres; catia_circle_centres lists the reasons.",
        )
    d = ax["n"] if direction is None else _direction_of(s, direction)
    plane = catia_gsd_plane_equation(s, *d, _dot(d, ax["c"]), name=f"{name}_Plane", geo_set=g)["name"]
    sk = catia_create_sketch(s, support=plane, name=f"{name}_Sketch")["name"]
    a = _sketch_axis(s, sk)
    elements = []
    for i, row in enumerate(acc, 1):
        rel = _sub(row["xyz"], a[0:3])
        elements.append(CircleEl(type="circle", id=f"c{i}", cx=_dot(rel, a[3:6]), cy=_dot(rel, a[6:9]), r=diameter / 2))
    catia_sketch_add(s, sk, elements=elements)
    _hide(s, g)  # process data (centres, rejected ones too, contour row, plane) stays, hidden
    return {
        "ok": True,
        "sketch": sk,
        "plane": plane,
        "direction": [round(x, 6) for x in d],
        "count": len(acc),
        "centres": [_public(x) for x in acc],
        "rejected": [{k: v for k, v in _public(x).items() if k != "point"} for x in rej],
        "construction": g,
    }
