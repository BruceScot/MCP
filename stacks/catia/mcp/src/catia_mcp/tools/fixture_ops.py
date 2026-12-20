"""Checking fixture: surface curvature (flange or panel), cut by an axis plane, circles on a surface.

- curvature: points around the boundary (and inside) of each surface and the surface normal there; for every pair
  of points, the radius of the arc that turns one normal into the other over their distance
  (R = d / (2 sin(angle / 2))). A flange (hem roll) has a small radius, the outer panel a large one;
- cut by an axis: split by the plane through the axis-system origin normal to one of its axes, keeping the side
  opposite to the axis (default) - checked on the result's centre of gravity, flipped if CATIA kept the other side;
- circles: centres on a grid in the surface's tangent plane at its centre, projected onto the surface along the
  normal there, kept when far enough from the boundary and from each other; at each centre the plane tangent to the
  surface and a sketch with the circle.
"""

from __future__ import annotations

import math
from typing import Annotated, Any, Literal, Optional, Union

from pydantic import Field

from ..core.errors import FeatureError, ValidationError_
from ..core.session import Session, iter_collection
from ..core.sketcher import CircleEl
from ..registry import tool
from ._types import NewName, Ref
from .frame import _FAR, _axes, _cog, _dot, _scratch
from .gsd import GeoSet, catia_gsd_point, catia_gsd_point_on_curve, catia_gsd_project, catia_gsd_split
from .gsd_toolbars import catia_gsd_boundary, catia_gsd_line_normal, catia_gsd_plane_equation, catia_gsd_plane_tangent
from .sketch import catia_create_sketch, catia_sketch_add
from .support import _default_set, _delete, _dist, _line_dir, _xyz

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
        line = catia_gsd_line_normal(s, surface, n, 10.0, name=f"{n}_N", geo_set=g)["name"]
        out_pts.append((xyz.get(n) or _xyz(s, n), _line_dir(s, line)))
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
    flange_radius); 'most_curved' is the surface with the smallest radius. An estimate from samples (a fillet
    narrower than the sample spacing can be missed); temporary elements are removed.
    """
    rows = []
    with _scratch(s) as tmp:
        for k, surface in enumerate(surfaces, 1):
            row = {"surface": surface, **_curvature(_samples(s, surface, samples, f"Curv{k}", tmp))}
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
        Literal["negative", "positive"],
        Field(description="negative (default): keep the part opposite to the axis direction; positive: along it."),
    ] = "negative",
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Cut a curve or surface by the plane through an axis system's origin normal to one of its axes, keeping the
    part on the side opposite to the axis (keep='positive' for the other part).

    The plane stays in 'CutConstruction' (the split depends on it). The kept side is checked on the result's
    centre of gravity and the split is flipped if CATIA kept the other one ('flipped'). The element must cross
    the plane (catia_extent_along_axis tells where it lies).
    """
    o, d = _axis(s, axis_system, axis)
    g = geo_set or _default_set(s)
    label = name or "Cut"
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
        _delete(s, plane)
        raise FeatureError(
            f"Cutting {element} by the {axis} plane failed: {exc.args[0] if exc.args else exc}",
            hint="The element probably does not cross the plane: catia_extent_along_axis shows on which side it is.",
        ) from exc
    result = {**out, "plane": plane, "kept": keep, "centre_along_axis_mm": round(side, 4), "flipped": flipped}
    if side * sign < 0:
        result["warning"] = "The kept part's centre is still on the other side: check the result in CATIA."
    return result


# ================================================================== circles on a surface
Centres = Annotated[
    Optional[list[Union[str, Annotated[list[float], Field(min_length=3, max_length=3)]]]],
    Field(
        max_length=200,
        description="Centres to use instead of the automatic grid: point names or [x,y,z] (projected onto the "
        "surface), e.g. proposed after looking at the surface. Each is still checked.",
    ),
]


def _place(
    s: Session,
    surface: str,
    diameter: float,
    gap: float,
    edge_min: float,
    edge_preferred: float | None,
    centres: list | None,
    reference: Any,
    max_count: int,
    tag: str,
    g: str,
) -> tuple[list[dict], list[dict]]:
    """Candidate centres on the surface, checked: (accepted, rejected); each {'point','xyz','edge_gap_mm',...}."""
    r = diameter / 2
    pref = edge_min if edge_preferred is None else max(edge_preferred, edge_min)
    cands: list[tuple[str, str | None]] = []  # (point on the surface, construction point to remove with it)
    if centres:
        for k, c in enumerate(centres, 1):
            raw = c if isinstance(c, str) else catia_gsd_point(s, *c, name=f"{tag}_R{k}", geo_set=g)["name"]
            try:
                cands.append((catia_gsd_project(s, raw, surface, name=f"{tag}_C{k}", geo_set=g)["name"], None))
            except FeatureError as exc:
                raise FeatureError(f"Centre {c} does not project onto {surface}.") from exc
    else:
        try:
            ax = _axes(s, [surface], surface, reference or [1.0, 0.0, 0.0], tag, g)
        except FeatureError:
            if reference is not None:
                raise
            ax = _axes(s, [surface], surface, [0.0, 1.0, 0.0], tag, g)
        c, u, v, n = ax["c"], ax["u"], ax["v"], ax["n"]
        reach = {
            k: _reach_one(s, surface, c, vec, g, f"{tag}_E{k}")
            for k, vec in {"u0": [-x for x in u], "u1": u, "v0": [-x for x in v], "v1": v}.items()
        }
        pitch = diameter + gap
        iu = range(-math.floor(reach["u0"] / pitch), math.floor(reach["u1"] / pitch) + 1)
        iv = range(-math.floor(reach["v0"] / pitch), math.floor(reach["v1"] / pitch) + 1)
        if len(iu) * len(iv) > _MAX_GRID:
            raise ValidationError_(
                f"{len(iu) * len(iv)} grid positions (surface about {reach['u0'] + reach['u1']:.0f} x "
                f"{reach['v0'] + reach['v1']:.0f} mm, pitch {pitch:g} mm): more than {_MAX_GRID}.",
                hint="Give the centres ('centres'), or a larger gap.",
            )
        grid = sorted(((i, j) for i in iu for j in iv), key=lambda ij: (ij[0] ** 2 + ij[1] ** 2, ij))
        for i, j in grid:
            xyz = [c[k] + i * pitch * u[k] + j * pitch * v[k] for k in range(3)]
            raw = catia_gsd_point(s, *xyz, name=f"{tag}_G{i}_{j}", geo_set=g)["name"]
            try:
                on = catia_gsd_project(s, raw, surface, direction=n, name=f"{tag}_C{i}_{j}", geo_set=g)["name"]
                cands.append((on, raw))
            except FeatureError:  # outside the surface
                _delete(s, raw)
    boundary = catia_gsd_boundary(s, surface, name=f"{tag}_Bnd", geo_set=g)["name"]
    rows = []
    for point, raw in cands:
        edge = _dist(s, point, boundary) - r
        status = "too_close_to_edge" if edge < edge_min else "below_preferred_edge" if edge < pref else "ok"
        row = {"point": point, "raw": raw, "xyz": _xyz(s, point), "edge_gap_mm": round(edge, 4), "status": status}
        rows.append(row)
    accepted: list[dict] = []
    rejected = [x for x in rows if x["status"] == "too_close_to_edge"]
    for row in sorted((x for x in rows if x["status"] != "too_close_to_edge"), key=lambda x: x["status"] != "ok"):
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
    return accepted, rejected


def _public(row: dict) -> dict:
    return {k: v for k, v in row.items() if k != "raw"}


Diameter = Annotated[float, Field(gt=0, description="Circle diameter (mm).")]
Gap = Annotated[float, Field(ge=0, description="Smallest distance between two circles (edge to edge, mm).")]
EdgeMin = Annotated[float, Field(description="Smallest distance from a circle to the surface boundary (mm).")]
EdgePreferred = Annotated[
    Optional[float],
    Field(description="Preferred distance to the boundary (mm, low priority): circles meeting it are placed first."),
]
Surface = Annotated[Ref, Field(description="The surface to place circles on.")]
MaxCount = Annotated[int, Field(ge=1, le=200, description="At most this many circles.")]
GridRef = Annotated[
    Optional[Union[Annotated[list[float], Field(min_length=3, max_length=3)], str]],
    Field(description="Grid direction: a curve / line on the surface or a vector. Default: the X axis (else Y)."),
]


@tool("measure", tier="read")
def catia_circle_centres(
    s: Session,
    surface: Surface,
    diameter: Diameter,
    gap: Gap,
    edge_min: EdgeMin = 0.0,
    edge_preferred: EdgePreferred = None,
    centres: Centres = None,
    reference: GridRef = None,
    max_count: MaxCount = 50,
) -> dict:
    """Centres for circles on a surface, checked (read only; catia_circles_on_surface builds them).

    Without 'centres': a square grid (pitch diameter + gap) in the surface's tangent plane at its centre, projected
    onto the surface along the normal there. Each centre: 'edge_gap_mm' (circle to the boundary) and
    'nearest_gap_mm' (to the nearest kept circle, straight distance minus the diameter); status ok /
    below_preferred_edge (kept, below edge_preferred) / too_close_to_edge / too_close_to_circle / over_max_count.
    When the grid does not suit the shape, look at the surface and pass your own 'centres'.
    """
    with _scratch(s) as tmp:
        acc, rej = _place(s, surface, diameter, gap, edge_min, edge_preferred, centres, reference, max_count, "Hc", tmp)
    return {"count": len(acc), "centres": [_public(x) for x in acc], "rejected": [_public(x) for x in rej]}


def _sketch_axis(s: Session, sketch: str) -> list[float]:
    _, part = s.part_doc()
    return list(s.vbs_array(s.find(part, sketch), "GetAbsoluteAxisData", 9))


@tool("gsd", tier="write")
def catia_circles_on_surface(
    s: Session,
    surface: Surface,
    diameter: Diameter,
    gap: Gap,
    edge_min: EdgeMin = 0.0,
    edge_preferred: EdgePreferred = None,
    centres: Centres = None,
    reference: GridRef = None,
    max_count: MaxCount = 50,
    name: Annotated[str, Field(min_length=1, max_length=30, description="Prefix of the new elements.")] = "Circle",
) -> dict:
    """Circles of a diameter on a surface: centre points on the surface (checked as in catia_circle_centres), at
    each the plane tangent to the surface and a sketch on it with the circle. Returns all sketches.

    Kept in 'CircleConstruction': the centre points (<name>_C...) and tangent planes <name>_T<i>; sketches
    <name>_S<i> go to the in-work body. Rejected centres are listed with the reason and removed.
    """
    g = CIRCLE_CONSTRUCTION
    acc, rej = _place(s, surface, diameter, gap, edge_min, edge_preferred, centres, reference, max_count, name, g)
    for row in rej:
        _delete(s, row["point"])
        if row["raw"]:
            _delete(s, row["raw"])
    if not acc:
        raise FeatureError(
            f"No circle fits: {len(rej)} centres rejected.",
            hint="Lower edge_min / gap, or give centres; catia_circle_centres lists the reasons.",
        )
    sketches = []
    for i, row in enumerate(acc, 1):
        plane = catia_gsd_plane_tangent(s, surface, row["point"], name=f"{name}_T{i}", geo_set=g)["name"]
        sk = catia_create_sketch(s, support=plane, name=f"{name}_S{i}")["name"]
        ax = _sketch_axis(s, sk)
        rel = _sub(row["xyz"], ax[0:3])
        cx, cy = _dot(rel, ax[3:6]), _dot(rel, ax[6:9])
        catia_sketch_add(s, sk, elements=[CircleEl(type="circle", id="c", cx=cx, cy=cy, r=diameter / 2)])
        row.update(plane=plane, sketch=sk)
        sketches.append(sk)
    return {
        "ok": True,
        "sketches": sketches,
        "count": len(sketches),
        "centres": [_public(x) for x in acc],
        "rejected": [{k: v for k, v in _public(x).items() if k != "point"} for x in rej],
        "construction": g,
    }
