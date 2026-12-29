"""Checking-fixture supports: the tangent curve on a hem (surface B) for a support face normal to surface A.

At a point of the guide (the A/B edge): the plane normal to the guide, and the line normal to A (direction n). The
reflect line of B along n (90°: where B's normal is perpendicular to n) cut by that plane is where a line normal to A
touches B (the designer's manual construction; Extremum of the section across n is the fallback).
That tangent point is carried along the guide in one of two ways:

- 'parallel' (default): the curve parallel to the guide on B through the point (offset solved numerically;
  designer's test: 0 mm at the other end);
- 'sections': tangent points on several sections, joined by a spline projected onto B (backup, no assumption on B).

The support face is then catia_gsd_sweep_line(guide=<curve>, surface=A, angle=90).
"""

from __future__ import annotations

import logging
import math
from typing import Annotated, Any, Literal

from pydantic import Field

from ..core import containers, refs
from ..core.errors import FeatureError
from ..core.session import Session, iter_collection, safe_get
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
from .gsd_toolbars import catia_gsd_extremum, catia_gsd_line_normal, catia_gsd_near, catia_gsd_reflect_line

log = logging.getLogger(__name__)
CONSTRUCTION = "TangentConstruction"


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


def _set_sketch_axis(s: Session, sketch: str, origin: Any, normal: Any, h: Any = None) -> list[float]:
    """Designer 12-24: circles were drawn away from their centres when the new sketch's axis was read before CATIA had
    computed it. Like a recorded macro, the axis is set: origin on the plane, H (or any direction) in it, V = n x H.
    Returns {origin, H, V} as set; if CATIA refuses, the axis it reports."""
    n = _unit(list(normal))
    if h is None:
        h = [0.0, 0.0, 1.0] if abs(n[2]) < 0.9 else [1.0, 0.0, 0.0]
    k = sum(h[i] * n[i] for i in range(3))
    h = _unit([h[i] - k * n[i] for i in range(3)])
    a = [*map(float, origin), *h, *_cross(n, h)]
    _, part = s.part_doc()
    sk = s.find(part, sketch)
    try:
        sk.SetAbsoluteAxisData(a)
        part.UpdateObject(sk)
    except Exception as exc:  # noqa: BLE001 - keep the sketch's own axis
        log.info("sketch axis not set on %s: %s", sketch, exc)
        return list(s.vbs_array(sk, "GetAbsoluteAxisData", 9))
    return a


def _dist(s: Session, a: str, b: str) -> float:
    doc, part = s.part_doc()
    return refs.min_distance(s, doc, _ref(s, a), refs.resolve_measured(s, doc, part, b), f"{a} and {b}")


def _cross(a: Any, b: Any) -> list[float]:
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _unit(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v))
    if n < 1e-12:
        raise FeatureError("Degenerate direction (the line normal to A is parallel to the guide?).")
    return [x / n for x in v]


def _hide(s: Session, name: str) -> None:
    """Construction elements are kept, hidden (the designer: process data is hidden, not deleted)."""
    try:
        doc, part = s.part_doc()
        s.hide(doc, s.find(part, name))  # an element or a whole geometrical set
    except Exception:  # noqa: BLE001 - only a construction element
        pass


def _delete(s: Session, name: str) -> None:
    try:
        doc, part = s.part_doc()
        s.delete(doc, _find(part, name))
    except Exception:  # noqa: BLE001 - only a construction element
        pass


# ---------------------------------------------------------------- tangent point
def _tangent_point(
    s: Session, guide: str, surface_a: str, surface_b: str, ratio: float, tag: str, strip: str | None = None
) -> dict:
    """The designer's construction (verified on site, 0 mm): reflect line of B along the normal to A, cut by the
    plane normal to the guide. Fallback when that fails: Extremum of B's section across the normal (an arc end is
    reported: the section may not turn far enough to be tangent to the normal there). strip: a part of B tried when
    B as a whole has no reflect line (a flat outer flange parallel to the normal)."""
    g = CONSTRUCTION
    p = catia_gsd_point_on_curve(s, guide, ratio, name=f"TgGuidePt{tag}", geo_set=g)["name"]
    plane = catia_gsd_plane_normal(s, guide, p, name=f"TgPlane{tag}", geo_set=g)["name"]
    normal = catia_gsd_line_normal(s, surface_a, p, 10.0, name=f"TgNormalA{tag}", geo_set=g)["name"]
    out = {"guide_point": p, "plane": plane, "normal_to_a": normal}
    reason = ""
    for b, end in ((surface_b, tag), (strip, f"{tag}Strip")):
        if b is None:
            continue
        try:
            reflect = catia_gsd_reflect_line(s, b, normal, 90.0, name=f"TgReflect{end}", geo_set=g)["name"]
            point = catia_gsd_intersection(s, plane, reflect, name=f"TgPoint{end}", geo_set=g)["name"]
            try:  # task 44: several crossings on a long guide failed the part update; keep the one nearest p
                point = catia_gsd_near(s, point, p, name=f"TgNear{end}", geo_set=g)["name"]
            except Exception:  # noqa: BLE001 - a single point: the intersection itself
                pass
            return out | {"point": point, "reflect_line": reflect, "construction": "reflect_line"}
        except Exception as exc:  # noqa: BLE001 - e.g. B has no silhouette along the normal there
            reason = reason or str(exc).splitlines()[0]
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
    hb = next((h for h in containers.geo_sets(part) if str(h.Name) == CONSTRUCTION), None)
    if hb is not None:
        n = int(safe_get(hb.HybridShapes, "Count", 0) or 0)
    return f".{n + 1}"


def _iter(coll: Any) -> list[Any]:
    return list(iter_collection(coll))


# ---------------------------------------------------------------- parallel curve through a point
def _parallel_through(
    s: Session, guide: str, surface_b: str, point: str, name: str | None, geo_set: str | None = None
) -> dict:
    """Parallel curve of the guide on B whose offset is solved so that it passes through 'point'.
    Without geo_set it goes where other GSD elements go (the set worked in), not into the construction set."""
    geo_set = geo_set or _default_set(s)
    start = max(_dist(s, guide, point), 0.01)
    # CATIA's own "passing point" parallel curve (the dialog's Point option): the definition keeps guide + B + point
    exact = _passing_point(s, guide, surface_b, point, start, geo_set)
    if exact is not None:
        if name:
            _, part = s.part_doc()
            _find(part, exact["name"]).Name = name
            exact["name"] = name
        return exact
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


PASSING_TOL_MM = 0.01


def _passing_point(s: Session, guide: str, surface_b: str, point: str, start: float, geo_set: str) -> dict | None:
    """HybridShapeCurvePar.PassingPoint: the curve passes through the point by definition (no offset to solve).
    None when CATIA refuses it or the result misses the point; the offset search is used then."""

    def make(d: Any, p: Any, f: Any) -> Any:
        c = f.AddNewCurvePar(refs.resolve(s, d, p, guide), refs.resolve(s, d, p, surface_b), start, False, True)
        c.PassingPoint = refs.resolve(s, d, p, point)
        return c

    try:
        built = _build(s, "Parallel", None, geo_set, make)
    except (FeatureError, AttributeError) as exc:
        log.info("parallel curve with a passing point refused: %s", exc)
        return None
    dev = _dist(s, built["name"], point)
    if dev > PASSING_TOL_MM:
        log.info("parallel curve with a passing point misses it by %.4f mm", dev)
        _delete(s, built["name"])
        return None
    return {"name": built["name"], "type": built.get("type"), "geometrical_set": built.get("geometrical_set"),
            "deviation_mm": dev, "mode": "passing_point", "passing_point": point}  # fmt: skip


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
    for hb in containers.geo_sets(part):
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
        Literal["parallel", "sections"],
        Field(
            description="'parallel': curve parallel to the guide on B through the tangent point; "
            "'sections': tangent points on several sections, spline on B."
        ),
    ] = "parallel",
    ratio: Annotated[float, Field(ge=0, le=1, description="Where the tangent point is taken (0..1).")] = 0.5,
    sections: Annotated[int, Field(ge=3, le=50, description="'sections': number of sections.")] = 7,
    check_ratios: Annotated[
        list[Annotated[float, Field(ge=0, le=1)]],
        Field(max_length=20, description="Where the curve is checked (0..1): distance to the true tangent point (mm)."),
    ] = [0.0, 1.0],  # noqa: B006 - pydantic copies the default
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Curve on the hem B where a surface normal to A touches B, along the guide (A/B edge).

    For the hem support from the curves the designer picked use catia_flange_support: it joins several picked
    pieces into one guide first and takes one section on it. This tool works on one guide only.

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
