"""Checking-fixture supports: the tangent curve on a hem (surface B) for a support face normal to surface A.

At a point of the guide (the A/B edge): the plane normal to the guide, and the line normal to A (direction n). The
reflect line of B along n (90°: where B's normal is perpendicular to n) cut by that plane is where a line normal to A
touches B (the designer's manual construction; Extremum of the section across n is the fallback).
That tangent point is carried along the guide in one of three ways:

- 'parallel' (default): the curve parallel to the guide on B through the point (offset solved numerically;
  designer's test: 0 mm at the other end);
- 'isoparametric': the isoparametric curve of B through the point (not in V5R34's Automation, site log 12-19);
- 'sections': tangent points on several sections, joined by a spline projected onto B (backup, no assumption on B).

The support face is then catia_gsd_sweep_line(guide=<curve>, surface=A, angle=90).
"""

from __future__ import annotations

import math
from typing import Annotated, Any, Literal

from pydantic import Field

from ..core import refs
from ..core.errors import FeatureError, ValidationError_
from ..core.session import Session, iter_collection, method_names, safe_get
from ..registry import tool
from ._types import NewName, Ref
from .gsd import (
    GeoSet,
    _build,
    _target_set,
    catia_gsd_intersection,
    catia_gsd_plane_normal,
    catia_gsd_point_on_curve,
    catia_gsd_project,
    catia_gsd_spline,
)
from .gsd_toolbars import catia_gsd_extremum, catia_gsd_line_normal, catia_gsd_reflect_line

CONSTRUCTION = "TangentConstruction"
_ISO_METHODS = ("AddNewIsoparametricCurve", "AddNewCurveIsoparametric", "AddNewIsoCurve")


# ---------------------------------------------------------------- geometry read back (patched in tests)
def _ref(s: Session, name: str) -> Any:
    doc, part = s.part_doc()
    return refs.resolve(s, doc, part, name)


def _xyz(s: Session, name: str) -> list[float]:
    doc, _ = s.part_doc()
    return list(s.vbs_array(s.spa(doc).GetMeasurable(_ref(s, name)), "GetPoint", 3))


def _plane_normal(s: Session, name: str) -> list[float]:
    doc, _ = s.part_doc()
    p = s.vbs_array(s.spa(doc).GetMeasurable(_ref(s, name)), "GetPlane", 9)
    return _unit(_cross(p[3:6], p[6:9]))


def _line_dir(s: Session, name: str) -> list[float]:
    doc, _ = s.part_doc()
    p = s.vbs_array(s.spa(doc).GetMeasurable(_ref(s, name)), "GetPointsOnCurve", 9)
    return _unit([p[6] - p[0], p[7] - p[1], p[8] - p[2]])


def _dist(s: Session, a: str, b: str) -> float:
    doc, _ = s.part_doc()
    return float(s.spa(doc).GetMeasurable(_ref(s, a)).GetMinimumDistance(_ref(s, b)))


def _cross(a: Any, b: Any) -> list[float]:
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _unit(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v))
    if n < 1e-12:
        raise FeatureError("Degenerate direction (the line normal to A is parallel to the guide?).")
    return [x / n for x in v]


def _delete(s: Session, name: str) -> None:
    try:
        doc, part = s.part_doc()
        s.delete(doc, _find(part, name))
    except Exception:  # noqa: BLE001 - only a construction element
        pass


# ---------------------------------------------------------------- tangent point
def _tangent_point(s: Session, guide: str, surface_a: str, surface_b: str, ratio: float, tag: str) -> dict:
    """The designer's construction (verified on site, 0 mm): reflect line of B along the normal to A, cut by the
    plane normal to the guide. Fallback when that fails: Extremum of B's section across the normal (an arc end is
    reported: the section may not turn far enough to be tangent to the normal there)."""
    g = CONSTRUCTION
    p = catia_gsd_point_on_curve(s, guide, ratio, name=f"TgGuidePt{tag}", geo_set=g)["name"]
    plane = catia_gsd_plane_normal(s, guide, p, name=f"TgPlane{tag}", geo_set=g)["name"]
    normal = catia_gsd_line_normal(s, surface_a, p, 10.0, name=f"TgNormalA{tag}", geo_set=g)["name"]
    out = {"guide_point": p, "plane": plane, "normal_to_a": normal}
    try:
        reflect = catia_gsd_reflect_line(s, surface_b, normal, 90.0, name=f"TgReflect{tag}", geo_set=g)["name"]
        point = catia_gsd_intersection(s, plane, reflect, name=f"TgPoint{tag}", geo_set=g)["name"]
        return out | {"point": point, "reflect_line": reflect, "construction": "reflect_line"}
    except Exception as exc:  # noqa: BLE001 - e.g. B has no silhouette along the normal there
        reason = str(exc).splitlines()[0]
    section = catia_gsd_intersection(s, plane, surface_b, name=f"TgSection{tag}", geo_set=g)["name"]
    across = _unit(_cross(_plane_normal(s, plane), _line_dir(s, normal)))  # in the plane, normal to n
    origin = _xyz(s, p)
    best: tuple[float, str] | None = None
    for maximum in (True, False):
        e = catia_gsd_extremum(s, section, across, maximum, name=f"TgExt{tag}{'Max' if maximum else 'Min'}", geo_set=g)
        x = _xyz(s, e["name"])
        reach = abs(sum((x[i] - origin[i]) * across[i] for i in range(3)))
        if best is None or reach > best[0]:
            if best:
                _delete(s, best[1])
            best = (reach, e["name"])
        else:
            _delete(s, e["name"])
    assert best is not None
    out |= {"point": best[1], "section": section, "construction": "extremum", "reflect_failed": reason}
    if _at_section_end(s, section, best[1]):
        out["warning"] = (
            "The point is an end of B's section, not a tangency: the line normal to A does not touch B there. "
            "Check surface_a / surface_b (B must be the whole hem arc) and the guide."
        )
    return out


def _at_section_end(s: Session, section: str, point: str) -> bool:
    try:
        doc, _ = s.part_doc()
        ends = s.vbs_array(s.spa(doc).GetMeasurable(_ref(s, section)), "GetPointsOnCurve", 9)
        x = _xyz(s, point)
        return any(math.dist(x, ends[i : i + 3]) < 1e-3 for i in (0, 6))
    except Exception:  # noqa: BLE001 - not measurable: no warning
        return False


@tool("gsd", tier="write")
def catia_tangent_point(
    s: Session,
    guide: Annotated[Ref, Field(description="Guide: the edge between surface A and the hem B.")],
    surface_a: Annotated[Ref, Field(description="Surface A (the support face is normal to it).")],
    surface_b: Annotated[Ref, Field(description="Surface B, the hem arc (the support face is tangent to it).")],
    ratio: Annotated[float, Field(ge=0, le=1, description="Where on the guide (0..1).")] = 0.5,
) -> dict:
    """Point of B where a line normal to A touches B, on the section normal to the guide at 'ratio'.

    Built in the geometrical set 'TangentConstruction': point on the guide, plane normal to the guide, line normal
    to A, reflect line of B along that line (90°), its intersection with the plane. If the reflect line fails:
    Extremum of B's section across the normal ('warning' when that is only an end of the arc). Returns the names.
    """
    return _tangent_point(s, guide, surface_a, surface_b, ratio, _tag(s))


def _default_set(s: Session) -> str:
    """The geometrical set a new element goes to without geo_set (catia_gsd's rule)."""
    _, part = s.part_doc()
    return str(_target_set(s, part, None).Name)


def _tag(s: Session) -> str:
    _, part = s.part_doc()
    n = 0
    hb = next((h for h in _iter(part.HybridBodies) if str(h.Name) == CONSTRUCTION), None)
    if hb is not None:
        n = int(safe_get(hb.HybridShapes, "Count", 0) or 0)
    return f".{n + 1}"


def _iter(coll: Any) -> list[Any]:
    return list(iter_collection(coll))


# ---------------------------------------------------------------- isoparametric curve
@tool("gsd", tier="write")
def catia_gsd_isoparametric_curve(
    s: Session,
    support: Annotated[Ref, Field(description="Surface the curve lies on.")],
    point: Annotated[Ref, Field(description="Point on the surface the curve goes through.")],
    other_direction: Annotated[bool, Field(description="Use the other parameter direction (U <-> V).")] = False,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Isoparametric curve of a surface through a point (Isoparametric Curve).

    The Automation API may not offer this command (it is missing from the V5 Automation reference); the method
    names this release has are tried. When none exists the error says so: record a macro of the command in CATIA
    to find the name, or make it a PowerCopy and use catia_instantiate_template.
    """

    def factory_method(f: Any) -> tuple[str, Any]:
        # the factory's own method list (type info) tells the name this release uses, if it has one
        declared = method_names(f)
        found = [m for m in declared if m.startswith("AddNew") and "iso" in m.lower()]
        for m in [*_ISO_METHODS, *found]:
            fn = safe_get(f, m)
            if fn is not None:
                return m, fn
        listed = f" The factory declares {len(declared)} methods, none with 'Iso' in the name." if declared else ""
        raise ValidationError_(
            "This CATIA's Automation has no isoparametric curve (tried " + ", ".join(_ISO_METHODS) + ")." + listed,
            hint="Use catia_gsd_parallel_curve with through_point (or method 'parallel' / 'sections' of "
            "catia_tangent_curve), or record a macro of Isoparametric Curve and send it to the platform team.",
        )

    used: dict[str, str] = {}

    def make(d: Any, p: Any, f: Any) -> Any:
        m, fn = factory_method(f)
        used["method"] = m
        sup, pt = refs.resolve(s, d, p, support), refs.resolve(s, d, p, point)
        try:  # the argument list is not documented: (surface, point, direction) first, then (surface, point)
            return fn(sup, pt, 1 if other_direction else 0)
        except Exception:  # noqa: BLE001
            return fn(sup, pt)

    out = _build(s, "IsoparametricCurve", name, geo_set, make)
    return {**out, "factory_method": used.get("method")}


# ---------------------------------------------------------------- parallel curve through a point
def _parallel_through(
    s: Session, guide: str, surface_b: str, point: str, name: str | None, geo_set: str | None = None
) -> dict:
    """Parallel curve of the guide on B whose offset is solved so that it passes through 'point'.
    Without geo_set it goes where other GSD elements go (the set worked in), not into the construction set."""
    geo_set = geo_set or _default_set(s)
    start = max(_dist(s, guide, point), 0.01)
    best: dict | None = None
    for reverse in (False, True):
        try:
            built = _build(s, "Parallel", None, geo_set,
                           lambda d, p, f, r=reverse: f.AddNewCurvePar(refs.resolve(s, d, p, guide),
                                                                       refs.resolve(s, d, p, surface_b),
                                                                       start, r, True))  # fmt: skip
        except FeatureError:
            continue
        shape_name = built["name"]
        dev, offset = _solve_offset(s, shape_name, point, start)
        if best is None or dev < best["deviation_mm"]:
            if best:
                _delete(s, best["name"])
            best = {"name": shape_name, "type": built.get("type"), "geometrical_set": built.get("geometrical_set"),
                    "deviation_mm": dev, "offset_mm": offset, "reverse": reverse}  # fmt: skip
        else:
            _delete(s, shape_name)
    if best is None:
        raise FeatureError("Parallel curve of the guide on B could not be built on either side.")
    if name:
        _, part = s.part_doc()
        _find(part, best["name"]).Name = name
        best["name"] = name
    return best


def _solve_offset(s: Session, shape_name: str, point: str, start: float) -> tuple[float, float]:
    """Golden-section search of the offset that brings the curve onto the point (the arc is longer than the chord)."""
    _, part = s.part_doc()
    shape = _find(part, shape_name)

    def dev(offset: float) -> float:
        par = safe_get(shape, "Offset")
        if par is not None and hasattr(par, "Value"):
            par.Value = offset  # a Length parameter
        else:
            shape.Offset = offset
        part.UpdateObject(shape)
        return _dist(s, shape_name, point)

    lo, hi = start * 0.8, start * 2.0  # chord .. an arc of up to ~230 degrees
    k = (math.sqrt(5) - 1) / 2
    a, b = hi - k * (hi - lo), lo + k * (hi - lo)
    fa, fb = dev(a), dev(b)
    for _ in range(40):
        if hi - lo < 1e-4:
            break
        if fa < fb:
            hi, b, fb = b, a, fa
            a = hi - k * (hi - lo)
            fa = dev(a)
        else:
            lo, a, fa = a, b, fb
            b = lo + k * (hi - lo)
            fb = dev(b)
    best = (lo + hi) / 2
    return round(dev(best), 5), round(best, 5)


def _find(part: Any, name: str) -> Any:
    for hb in _iter(part.HybridBodies):
        for x in _iter(hb.HybridShapes):
            if str(x.Name) == name:
                return x
    raise FeatureError(f"{name} not found.")


# ---------------------------------------------------------------- the tangent curve
@tool("gsd", tier="write")
def catia_tangent_curve(
    s: Session,
    guide: Annotated[Ref, Field(description="Guide: the edge between surface A and the hem B.")],
    surface_a: Annotated[Ref, Field(description="Surface A (the support face is normal to it).")],
    surface_b: Annotated[Ref, Field(description="Surface B, the hem arc.")],
    method: Annotated[
        Literal["isoparametric", "parallel", "sections"],
        Field(
            description="'isoparametric': iso curve of B through the tangent point; 'parallel': curve parallel "
            "to the guide on B through it; 'sections': tangent points on several sections, spline on B."
        ),
    ] = "parallel",
    ratio: Annotated[float, Field(ge=0, le=1, description="Where the tangent point is taken (0..1).")] = 0.5,
    sections: Annotated[int, Field(ge=3, le=50, description="'sections': number of sections.")] = 7,
    check_ratios: Annotated[
        list[Annotated[float, Field(ge=0, le=1)]],
        Field(max_length=20, description="Where the curve is checked (0..1): distance to the true tangent point (mm)."),
    ] = [0.0, 1.0],  # noqa: B006 - pydantic copies the default
    other_direction: Annotated[bool, Field(description="'isoparametric': the other parameter direction.")] = False,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Curve on the hem B where a surface normal to A touches B, along the guide (A/B edge).

    Then build the support face with catia_gsd_sweep_line(guide=<this curve>, surface=A, angle=90). The result
    gives 'check': at each check ratio the true tangent point is built and its distance to the curve measured
    (0 = exact there), like the manual check at the other end of the guide.
    """
    geo_set = geo_set or _default_set(s)  # taken before the construction set becomes the one worked in
    base = _tag(s)
    if method == "sections":
        pts = []
        for i in range(sections):
            r = i / (sections - 1)
            pts.append(_tangent_point(s, guide, surface_a, surface_b, r, f"{base}S{i + 1}")["point"])
        spline = catia_gsd_spline(s, pts, geo_set=CONSTRUCTION)["name"]
        out = catia_gsd_project(s, spline, surface_b, name=name, geo_set=geo_set)
        out.update(tangent_points=pts, spline=spline)
    else:
        tp = _tangent_point(s, guide, surface_a, surface_b, ratio, base)
        if method == "isoparametric":
            out = catia_gsd_isoparametric_curve(s, surface_b, tp["point"], other_direction, name, geo_set)
        else:
            out = {"ok": True, **_parallel_through(s, guide, surface_b, tp["point"], name, geo_set)}
        out["tangent_point"] = tp["point"]
    curve = out["name"]
    out["check"] = []
    for i, r in enumerate(check_ratios):
        tp = _tangent_point(s, guide, surface_a, surface_b, r, f"{base}C{i + 1}")
        out["check"].append(
            {"ratio": r, "tangent_point": tp["point"], "distance_mm": round(_dist(s, curve, tp["point"]), 4)}
        )
    out["method"] = method
    out["next"] = f"catia_gsd_sweep_line(guide='{curve}', surface='{surface_a}', angle=90) builds the support face."
    return out
