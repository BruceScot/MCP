"""Checking fixture: surface curvature (flange or panel), cut by an axis plane, circles on a surface.

- curvature: points around the boundary (and inside) of each surface and the surface normal there; for every pair
  of points, the radius of the arc that turns one normal into the other over their distance
  (R = d / (2 sin(angle / 2))). A flange (hem roll) has a small radius, the outer panel a large one;
- cut by an axis: split by the plane through the axis-system origin normal to one of its axes, keeping the side the
  user gives (else the side of the element's centre of gravity) - checked on the result's centre of gravity, flipped
  if CATIA kept the other side;
- circles: centres along the outer contour of the surface (a curve parallel to it, inside the surface at the edge
  distance + radius), spaced by diameter + gap; each centre is checked (distance to every boundary, holes included,
  minus the radius; distance to the other circles). All circles can go in one sketch on a plane normal to the
  direction the user gives, or (catia_circle_sketches) each circle gets its own sketch on a plane through its
  centre normal to that direction.
"""

from __future__ import annotations

import bisect
import logging
import math
import re
from collections import Counter
from typing import Annotated, Any, Literal, Optional, Union

from pydantic import Field

from ..core import containers, refs
from ..core.errors import FeatureError, ValidationError_
from ..core.features import keep_failed
from ..core.session import Session, iter_collection, safe_get
from ..core.sketcher import CircleEl
from ..registry import tool
from ._types import NewName, Ref, Toward
from .frame import _FAR, _axes, _cog, _dot, _scratch
from .gsd import (
    GeoSet,
    _build,
    _touch_mm,
    catia_gsd_edit,
    catia_gsd_join,
    catia_gsd_point,
    catia_gsd_point_on_curve,
    catia_gsd_project,
    catia_gsd_split,
)
from .gsd_toolbars import (
    catia_gsd_boundary,
    catia_gsd_extract,
    catia_gsd_extrapolate,
    catia_gsd_extremum,
    catia_gsd_line_normal,
    catia_gsd_near,
    catia_gsd_parallel_curve,
    catia_gsd_plane_equation,
    catia_gsd_plane_tangent,
    catia_gsd_point_on_surface,
)
from .measure import catia_list_faces
from .sketch import catia_create_sketch, catia_sketch_add
from .support import CONSTRUCTION as TANGENT_CONSTRUCTION
from .support import (
    _default_set,
    _delete,
    _dist,
    _hide,
    _line_dir,
    _parallel_through,
    _plane_normal,
    _set_sketch_axis,
    _tag,
    _tangent_point,
    _xyz,
)

log = logging.getLogger(__name__)

CUT_CONSTRUCTION = "CutConstruction"
CIRCLE_CONSTRUCTION = "CircleConstruction"
CIRCLE_CHECK = "CircleCheck"  # catia_circle_centres: its points are kept here, hidden (designer 12-23)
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


# ================================================================== faces on both sides of a guide
Guides = Annotated[
    list[Ref],
    Field(
        min_length=1,
        max_length=20,
        description="The guide: one edge / curve, or several that run on from each other (any order).",
    ),
]
Samples = Annotated[int, Field(ge=1, le=20, description="Points checked on each guide piece.")]
Scope = Annotated[
    Optional[str],
    Field(description="Body owning the faces; default the body the picked edge belongs to, else the in-work body."),
]
_BRP = re.compile(r"Brp:\(([^;()]+)")
ADJUST_GUIDE = "请调整引导线：它应在外板与翻边的交界上，每处两侧各一个面。"


def _owner_body(s: Session, part: Any, guides: list[str]) -> str | None:
    """The body holding the feature a picked edge comes from (site 12-20: the edge was on PartBody's ThickSurface.1
    while Body.3 was in work, and the search found nothing there)."""
    for g in guides:
        m = _BRP.search(g)
        if not m:
            continue
        for body in iter_collection(part.Bodies):
            if any(str(sh.Name) == m.group(1) for sh in iter_collection(safe_get(body, "Shapes"))):
                return str(body.Name)
    return None


def _area(s: Session, ref: Any) -> float:
    doc, _ = s.part_doc()
    return float(s.spa(doc).GetMeasurable(ref).Area) * s.cfg.area_scale


def _perimeter(s: Session, ref: Any) -> float:
    doc, _ = s.part_doc()
    try:
        return float(s.spa(doc).GetMeasurable(ref).Perimeter)
    except Exception:  # noqa: BLE001 - not measurable: the length of the guide is used
        return 0.0


def _length(s: Session, curve: str) -> float:
    doc, part = s.part_doc()
    return float(s.spa(doc).GetMeasurable(refs.resolve(s, doc, part, curve)).Length)


def _widths(s: Session, faces: dict[str, Any], rows: list[dict[str, Any]], per_guide: dict[str, int]) -> dict[str, Any]:
    """Per face its area, perimeter, the length of guide it lies along and its width (mm), measured without building
    anything: a flange (hem strip) is narrow, the panel wide. per_guide: points taken on each guide.

    2 x area / perimeter, which tells the sides on V5R34 SP3; area / length of the guide only when that cannot tell
    them: a face much longer than the guide beside it comes out far too wide (site 12-28: 1217 / 1814 mm for the eleven
    guides that had worked with the perimeter). Same as Kbe.FlangeSides."""
    share = {g: _length(s, g) / n for g, n in per_guide.items()}
    along: dict[str, float] = {}
    for row in rows:
        for t in row["faces"]:
            along[t] = along.get(t, 0.0) + share[row["guide"]]
    out: dict[str, Any] = {}
    for t, mm in along.items():
        out[t] = {"area_mm2": _area(s, faces[t]), "perimeter_mm": _perimeter(s, faces[t]), "along_guide_mm": mm}
    around = {t: 2 * v["area_mm2"] / v["perimeter_mm"] for t, v in out.items() if v["perimeter_mm"] > 0}
    beside = {t: v["area_mm2"] / max(v["along_guide_mm"], 1e-9) for t, v in out.items()}

    def told(width: dict[str, float]) -> bool:
        if len(width) < len(out):
            return False
        pairs = [[width[t] for t in row["faces"]] for row in rows]
        return all(len(p) < 2 or max(p) >= 3 * min(p) for p in pairs)

    use = around if told(around) or (len(around) == len(out) and not told(beside)) else beside
    for t, v in out.items():
        v["width_mm"] = use[t]
    return out


def _faces_along(
    s: Session, guides: list[str], samples: int, scope: str | None, g: str
) -> tuple[list[dict[str, Any]], dict[str, Any], str | None]:
    """At points spread along each guide piece, the faces passing through the point (normally two).

    Only the faces touching the guides are checked at the points (one distance per face of the body first, then a few
    per point): site 12-20, a car panel body of a few hundred faces timed out when every point was checked against all.
    Returns the rows, face token -> reference, and the scope used."""
    doc, part = s.part_doc()
    spa = s.spa(doc)
    tol = s.cfg.topo_tolerance
    scope = scope or _owner_body(s, part, guides)
    suffix = f"@{scope}" if scope else ""
    curves = [spa.GetMeasurable(refs.resolve(s, doc, part, x)) for x in guides]
    faces = {
        f"face#{i}{suffix}": r for i, r in enumerate(refs.topology(s, doc, part, "face", scope, unique=True), start=1)
    }
    if not faces:
        raise FeatureError(f"No faces found in {scope or 'the in-work body'}.")
    near, why = _touching(curves, faces, tol)  # why: some guide could not be measured against any face
    points: list[tuple[str, float, str, Any]] = []
    middle = []  # of a picked edge its middle point: the same two faces all along
    for gi, guide in enumerate(guides, 1):
        n = samples
        if not _picked_edge(guide):  # a joined / cut curve (task 40): three points miss pieces of it
            try:
                n = max(samples, min(40, int(float(spa.GetMeasurable(refs.resolve(s, doc, part, guide)).Length) / 20)))
            except Exception:  # noqa: BLE001 - unmeasurable: the default count
                n = samples
        for k in range(1, n + 1):
            ratio = k / (n + 1)
            p = catia_gsd_point_on_curve(s, guide, ratio, name=f"Along{gi}_{k}", geo_set=g)["name"]
            m = spa.GetMeasurable(refs.resolve(s, doc, part, p))
            points.append((guide, ratio, p, m))
            if not _picked_edge(guide) or k == (n + 1) // 2:
                middle.append(m)
    if why:
        # V5R34 SP6 (assistant logs 12-27): GetMinimumDistance fails from a picked edge to any face, but works from a
        # point to a face. SP3 measures the edge and never comes here.
        by_points, why = _touching(middle, faces, tol)
        near = {t: r for t, r in faces.items() if t in near or t in by_points}
        if why and not near and scope and (named := _faces_by_name(s, guides)):
            # last resort: the names of edges picked on a solid tell the two faces. Not the first choice: the faces
            # taken by name gave wrong widths where the searched ones had worked (SP6 task 4, 12-27; SP3, site 12-28)
            rows = [
                {"guide": g_, "ratio": round(ratio, 3), "point": p, "faces": refs.edge_face_names(g_)}
                for g_, ratio, p, _ in points
            ]
            return rows, named, scope
        if why and not near:
            raise FeatureError(
                f"CATIA cannot measure distances: none of the {len(faces)} faces of {scope or 'the in-work body'} "
                f"could be measured from the guide or from points on it ({why}).",
                hint="这不是引导线选错。",
            )
    rows = []
    for guide, ratio, p, m in points:
        hits = list(_touching([m], near, tol)[0])
        rows.append({"guide": guide, "ratio": round(ratio, 3), "point": p, "faces": hits})
    return rows, near, scope


def _faces_by_name(s: Session, guides: list[str]) -> dict[str, Any]:
    """Face name -> reference for the two faces beside each guide, read from the names of the picked edges. Empty when
    a guide is not a picked edge or CATIA does not know a name: the faces are then searched."""
    doc, part = s.part_doc()
    out: dict[str, Any] = {}
    for guide in guides:
        names = refs.edge_face_names(guide)
        if len(set(names)) != 2:
            return {}
        for n in names:
            if n not in out:
                try:
                    r = refs.resolve(s, doc, part, n)
                    if float(s.spa(doc).GetMeasurable(r).Area) <= 0:
                        return {}
                except Exception:  # noqa: BLE001 - search the body instead
                    return {}
                out[n] = r
    return out


def _touching(sources: list[Any], faces: dict[str, Any], tol: float) -> tuple[dict[str, Any], str]:
    """(faces touching one of the measurables, CATIA's error when one of them could not be measured to any face)."""
    near: dict[str, Any] = {}
    failed: dict[int, str] = {}
    measured: set[int] = set()
    for token, r in faces.items():
        for k, m in enumerate(sources):
            try:
                d = float(m.GetMinimumDistance(r))
            except Exception as exc:  # noqa: BLE001 - unmeasurable sliver
                failed[k] = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
                continue
            measured.add(k)
            if d <= tol:
                near[token] = r
                break
    return near, next((why for k, why in failed.items() if k not in measured), "")


def _middle_on(s: Session, edge: Any, element: Any, tol: float) -> bool:
    """Whether the middle of an edge lies on an element: used when CATIA refuses to measure the edge itself (SP6)."""
    doc, part = s.part_doc()
    try:
        ends = s.vbs_array(s.spa(doc).GetMeasurable(edge), "GetPointsOnCurve", 9)
        with s.temp_points(doc, part, [tuple(float(x) for x in ends[3:6])]) as (p,):
            return float(s.spa(doc).GetMeasurable(p).GetMinimumDistance(element)) <= tol
    except Exception:  # noqa: BLE001
        return False


CutPoint = Union[Annotated[list[float], Field(min_length=3, max_length=3)], str]


def _cut_flange(
    s: Session, guide: str, flange: str, axis: str, point: Any, name: str, cons: str, out_set: str
) -> tuple[str, str, float, str]:
    """Cut the guide and the flange by the plane normal to the axis through the point (the user's Z / Y cut)."""
    k = {"Y": 1, "Z": 2}[axis]
    at = float(point[k]) if isinstance(point, list) else _xyz(s, point)[k]
    normal = [0.0, 0.0, 0.0]
    normal[k] = 1.0
    # an output (in the result set, visible): the next step cuts the panel surface with it too
    plane = catia_gsd_plane_equation(s, *normal, at, name=f"{name}_CP{axis}", geo_set=out_set)["name"]
    mid = catia_gsd_point_on_curve(s, guide, 0.5, name=f"{name}_Mid{axis}", geo_set=cons)["name"]
    try:
        g = catia_gsd_split(s, guide, plane, keep_touching=mid, name=f"{name}_G{axis}", geo_set=cons)["name"]
    except Exception as exc:  # noqa: BLE001
        raise FeatureError(
            f"The {axis} = {at:.3f} plane does not cut the guide: {str(exc).splitlines()[0]}",
            hint="The cut point must lie within the guide's range along that axis.",
        ) from exc
    mid2 = catia_gsd_point_on_curve(s, g, 0.5, name=f"{name}_Mid{axis}2", geo_set=cons)["name"]
    f = catia_gsd_split(s, flange, plane, keep_touching=mid2, name=f"{name}_F{axis}", geo_set=cons)["name"]
    return g, f, round(at, 4), plane


def _picked_edge(guide: str) -> bool:
    return guide.startswith(("Selection_", "edge#", "edge@")) or "Edge:(" in guide


def _not_two(rows: list[dict[str, Any]]) -> list[str]:
    """Places with fewer than two faces. More than two: the point is on a joint of the guide, skipped (_two_sided)."""
    return [f"{r['guide'][:40]} at {r['ratio']}: {len(r['faces'])} faces" for r in rows if len(r["faces"]) < 2]


def _two_sided(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in rows if len(r["faces"]) == 2]


def _rows_out(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in r.items() if k != "point"} for r in rows]


@tool("measure", tier="read")
def catia_edge_faces(s: Session, edges: Guides, samples: Samples = 3, scope: Scope = None) -> dict:
    """The faces on both sides of a guide (an edge, or several edges running on from each other).

    For edges picked on a solid the two faces are read from the edge names (returned as face names, usable as
    references); otherwise they are searched and returned as face#N tokens.
    At 'samples' points along each piece, the faces passing through the point; each side may have several faces
    along the guide. Faces touching the guide only at an end are left out (catia_adjacent_faces on a face includes
    those). A point with other than two faces means the guide is not on the boundary between two faces: adjust it.
    Use catia_flange_sides to extract and merge each side. Temporary points are removed.
    """
    with _scratch(s) as tmp:
        rows, _, scope = _faces_along(s, edges, samples, scope, tmp)
    faces = list(dict.fromkeys(f for r in rows for f in r["faces"]))
    out: dict[str, Any] = {"scope": scope, "faces": faces, "count": len(faces), "samples": _rows_out(rows)}
    if bad := _not_two(rows):
        out["warning"] = f"Not on the boundary between two faces at {bad}. " + ADJUST_GUIDE
    return out


def _extract_ref(s: Session, ref: Any, name: str, geo_set: str) -> str:
    """Extract (no propagation) of a reference already resolved: a face token would search the body again."""

    def make(d: Any, p: Any, f: Any) -> Any:
        ex = f.AddNewExtract(ref)
        ex.PropagationType = 3  # none: panel and flange are usually tangent
        return ex

    return _build(s, "Extract", name, geo_set, make)["name"]


def _merged(s: Session, items: list[Any], label: str, name: str, geo_set: str, cons: str) -> str:
    """Extract each item (a reference, no propagation); several are joined into one element."""
    if len(items) == 1:
        return _extract_ref(s, items[0], f"{name}_{label}", geo_set)
    pieces = [_extract_ref(s, x, f"{name}_{label}{k}", cons) for k, x in enumerate(items, 1)]
    try:
        return catia_gsd_join(s, pieces, name=f"{name}_{label}", geo_set=geo_set)["name"]
    except Exception as exc:  # noqa: BLE001
        hint = "所选的几段引导线应首尾相连。" if label == "Guide" else ADJUST_GUIDE
        reason = str(exc).splitlines()[0]
        raise FeatureError(f"The {label.lower()} pieces do not join: {reason}", hint=hint) from exc


def _outer_faces(s: Session, strip: str, guide: str, scope: str | None, known: list[str]) -> dict[str, Any]:
    """The faces across the outward edges of the strip beside the guide (designer 12-28: the flange goes on there), one
    layer. An edge ending at an end of the guide leads along the flange, not outwards. Found with the middle point of
    each edge (point to face: the measure every CATIA release accepts). Same as Kbe.OuterFaces."""
    if not all(t.startswith("face#") for t in known):
        return {}  # the faces were told by name: CATIA measures no distances here
    doc, part = s.part_doc()
    spa, tol = s.spa(doc), s.cfg.topo_tolerance

    def points_of(ref: Any) -> list[tuple[float, ...]]:
        p = s.vbs_array(spa.GetMeasurable(ref), "GetPointsOnCurve", 9)
        return [tuple(float(x) for x in p[i : i + 3]) for i in (0, 3, 6)]

    first, _, last = points_of(refs.resolve(s, doc, part, guide))
    middles = []
    for e in refs.topology(s, doc, part, "edge", strip, unique=True):
        try:
            a, mid, b = points_of(e)
        except Exception:  # noqa: BLE001 - unmeasurable sliver
            continue
        if all(math.dist(x, y) >= 0.01 for x in (a, b) for y in (first, last)):
            middles.append(mid)
    suffix = f"@{scope}" if scope else ""
    strip_m = spa.GetMeasurable(refs.resolve(s, doc, part, strip))
    near = {}
    for i, r in enumerate(refs.topology(s, doc, part, "face", scope, unique=True), start=1):
        if (token := f"face#{i}{suffix}") in known:
            continue
        try:
            if float(strip_m.GetMinimumDistance(r)) > tol:
                continue
        except Exception:  # noqa: BLE001 - refused: decided at the points
            pass
        near[token] = r
    if not middles or not near:
        return {}
    with s.temp_points(doc, part, middles) as points:
        return _touching([spa.GetMeasurable(p) for p in points], near, tol)[0]


@tool("gsd", tier="write")
def catia_flange_sides(
    s: Session,
    guides: Guides,
    samples: Samples = 3,
    scope: Scope = None,
    name: Annotated[str, Field(min_length=1, description="Prefix of the results.")] = "Flange",
    geo_set: Annotated[str, Field(min_length=1, description="Geometrical set for the results.")] = "FlangeSupport",
) -> dict:
    """Guide copy, panel and flange surfaces from the guide the designer picked (hem support of a checking fixture).

    - the guide pieces are extracted and joined (several pieces must run on from each other) -> <name>_Guide;
    - the faces on both sides along the guide (as catia_edge_faces) are told apart by width (2 x area / perimeter,
      or area / length of the guide when that cannot tell them; measured, nothing built): at every point the
      narrower face is the flange (hem strip),
      the other the panel; the flange also takes the next faces outwards across the strip's outer edges (one layer,
      'outer_faces'; without them, or when they do not join, only the strip with a 'warning'); each side's faces are
      extracted (no propagation) and joined -> <name>_Panel, <name>_Flange;
    - 'panel_boundary' lists the edges of <name>_Panel along the guide (edge#N@<name>_Panel), for Extrapolate.

    Builds only the three results (and hidden pieces of a merged side in <name>_Construction); the points used to
    find the faces are temporary. Stops with a request to adjust the guide when a point does not have exactly two
    faces, the two faces there are of similar width (less than 3 times apart), or a face would be on both sides.
    """
    doc, part = s.part_doc()
    for suffix in ("_Guide", "_Panel", "_Flange"):
        try:
            s.find(part, f"{name}{suffix}")
        except Exception:  # noqa: BLE001 - not there: fine
            continue
        raise ValidationError_(f"'{name}{suffix}' already exists.", hint="Use another name prefix.")
    with _scratch(s) as tmp:
        rows, near, scope = _faces_along(s, guides, samples, scope, tmp)
        if bad := _not_two(rows):
            raise FeatureError(f"The guide is not on the boundary between two faces at {bad}.", hint=ADJUST_GUIDE)
        per_guide = Counter(r["guide"] for r in rows)
        rows = _two_sided(rows)
        if not rows:
            raise FeatureError("No place along the guide has one face on each side.", hint=ADJUST_GUIDE)
        tokens = list(dict.fromkeys(f for r in rows for f in r["faces"]))
        sizes = _widths(s, near, rows, per_guide)
        width = {t: v["width_mm"] for t, v in sizes.items()}
        side: dict[str, str] = {}
        for row in rows:
            a, b = row["faces"]
            flange, panel = (a, b) if width[a] < width[b] else (b, a)
            if width[panel] < 3 * width[flange]:
                raise FeatureError(
                    f"The two faces at {row['guide'][:40]} {row['ratio']} are of similar width "
                    f"({width[flange]:.1f} / {width[panel]:.1f} mm; area {sizes[flange]['area_mm2']:.1f} / "
                    f"{sizes[panel]['area_mm2']:.1f} mm2): which is the flange is not clear.",
                    hint=ADJUST_GUIDE,
                )
            for t, v in ((flange, "flange"), (panel, "panel")):
                if side.setdefault(t, v) != v:
                    msg = f"{t} is on the panel side at one point and the flange side at another."
                    raise FeatureError(msg, hint=ADJUST_GUIDE)
            row["flange"], row["panel"] = flange, panel
        cons = f"{name}_Construction"
        guide = _merged(s, [refs.resolve(s, doc, part, x) for x in guides], "Guide", name, geo_set, cons)
        panel_faces = [t for t in tokens if side[t] == "panel"]
        flange_faces = [t for t in tokens if side[t] == "flange"]
        panel = _merged(s, [near[t] for t in panel_faces], "Panel", name, geo_set, cons)
        strip, outer, alone = None, {}, "no face lies beyond the faces beside the guide"
        try:
            strip = _merged(s, [near[t] for t in flange_faces], "Strip", name, cons, cons)
            outer = _outer_faces(s, strip, guide, scope, tokens)
            if outer:
                pieces = [_extract_ref(s, r, f"{name}_Outer{k}", cons) for k, r in enumerate(outer.values(), 1)]
                flange = catia_gsd_join(s, [strip, *pieces], name=f"{name}_Flange", geo_set=geo_set)["name"]
        except Exception as exc:  # noqa: BLE001 - the strip alone, as before 12-28
            outer, alone = {}, f"the next faces outwards could not be added ({str(exc).splitlines()[0]})"
        if not outer:
            strip = None
            flange = _merged(s, [near[t] for t in flange_faces], "Flange", name, geo_set, cons)
        spa = s.spa(doc)
        tol = s.cfg.topo_tolerance
        guide_ref = refs.resolve(s, doc, part, guide)
        guide_m = spa.GetMeasurable(guide_ref)
        mids = [spa.GetMeasurable(refs.resolve(s, doc, part, r["point"])) for r in rows]
        boundary = []
        for i, e in enumerate(refs.topology(s, doc, part, "edge", panel, unique=True), start=1):
            try:  # on the guide, and along it (not just touching it at a corner)
                if float(guide_m.GetMinimumDistance(e)) <= tol and any(
                    float(m.GetMinimumDistance(e)) <= tol for m in mids
                ):
                    boundary.append(f"edge#{i}@{panel}")
            except Exception:  # noqa: BLE001
                if _middle_on(s, e, guide_ref, tol):
                    boundary.append(f"edge#{i}@{panel}")
    _hide(s, cons)
    out: dict[str, Any] = {
        "guide_copy": guide,
        "panel": panel,
        "flange": flange,
        "scope": scope,
        "panel_faces": [{"face": t} | {k: round(v, 1) for k, v in sizes[t].items()} for t in panel_faces],
        "flange_faces": [{"face": t} | {k: round(v, 1) for k, v in sizes[t].items()} for t in flange_faces],
        "outer_faces": list(outer),
        "strip": strip,
        "samples": _rows_out(rows),
        "panel_boundary": boundary,
    }
    if not outer:
        out["warning"] = f"The flange is only the faces beside the guide: {alone}."
    if len(boundary) != 1:
        out["note"] = (
            f"{len(boundary)} panel edges along the guide: for catia_gsd_extrapolate use one of them per piece, "
            f"or try boundary={guide}."
        )
    return out


def _edges_along(s: Session, surface: str, curve: str, away_from: str) -> list[str]:
    """Edge tokens of 'surface' lying on 'curve' and not touching 'away_from' (the short edges at the ends do)."""
    doc, part = s.part_doc()
    tol = s.cfg.topo_tolerance
    spa = s.spa(doc)
    on, off = (refs.resolve(s, doc, part, x) for x in (curve, away_from))
    out = []
    for i, e in enumerate(refs.topology(s, doc, part, "edge", surface, unique=True), start=1):
        try:
            m = spa.GetMeasurable(e)
            if float(m.GetMinimumDistance(on)) <= tol and float(m.GetMinimumDistance(off)) > tol:
                out.append(f"edge#{i}@{surface}")
        except Exception:  # noqa: BLE001
            if _middle_on(s, e, on, tol):
                out.append(f"edge#{i}@{surface}")
    return out


def _delete_quietly(s: Session, name: str) -> None:
    try:
        _delete(s, name)
    except Exception:  # noqa: BLE001 - not there
        pass


def _set_aside(s: Session, name: str, new: str) -> None:
    """A kept failed attempt is renamed (the next attempt takes the name) and hidden; nothing is deleted."""
    try:
        doc, part = s.part_doc()
        obj = s.find(part, name)
    except Exception:  # noqa: BLE001 - nothing was kept
        return
    obj.Name = new
    s.hide(doc, [obj])


def _extrapolate_along(s: Session, cut: str, edges: list[str], surface: str, length: float, name: str,
                       cons: str) -> tuple[list[str], str]:  # fmt: skip
    """One extrapolation along the whole cut (task 36: one edge per flange face; extrapolating them one by one left
    short pieces CATIA could not update). The cut is the parallel curve, so it is the boundary; else the edges joined
    into one curve; only then edge by edge (_D1..)."""
    tried = []
    for how in ("parallel", "joined"):
        try:
            boundary = cut
            if how == "joined":
                if len(edges) < 2:
                    continue
                boundary = catia_gsd_join(s, edges, name=f"{name}_Edge", geo_set=cons)["name"]
            with keep_failed(s):  # designer 12-23: a refused attempt stays (deactivated) to see why
                d = catia_gsd_extrapolate(s, boundary, surface, length, name=name, geo_set=cons)["name"]
            return [d], how
        except Exception as exc:  # noqa: BLE001 - CATIA refuses this boundary: the next way
            tried.append(f"{how}: {str(exc).splitlines()[0]}")
            _set_aside(s, name, f"{name}_Failed_{how}")
    log.info("flange support: one extrapolation refused (%s), edge by edge", "; ".join(tried))
    return [
        catia_gsd_extrapolate(s, e, surface, length, name=f"{name}{k}", geo_set=cons)["name"]
        for k, e in enumerate(edges, 1)
    ], "edges"


@tool("gsd", tier="write")
def catia_flange_support(
    s: Session,
    guides: Guides,
    length: Annotated[float, Field(gt=0, description="Extrapolation length beyond the tangent curve (mm).")],
    ratio: Annotated[float, Field(ge=0, le=1, description="Where on the joined guide the section is taken.")] = 0.5,
    samples: Samples = 3,
    scope: Scope = None,
    name: Annotated[
        str,
        Field(
            min_length=1,
            max_length=30,
            description="Name of the support surface; process data is named <name>_X, <name>_Pra...",
        ),
    ] = "Flange",
    geo_set: Annotated[str, Field(min_length=1, description="Geometrical set for the results.")] = "FlangeSupport",
    cut_z_point: Annotated[
        Optional[CutPoint], Field(description="Z cut: a point (or [x,y,z]); the guide and the flange are cut at its Z.")
    ] = None,
    cut_y_point: Annotated[
        Optional[CutPoint], Field(description="Y cut: a point (or [x,y,z]); cut at its Y, after the Z cut.")
    ] = None,
) -> dict:
    """Hem support surface of a checking fixture in one call (recipe 翻边支撑), from the picked guide.

    Use: panel A and hem B are found beside the guide (one curve or several that run on, joined into one; B takes
    the next faces outwards too, one layer); the
    tangent point X on B at 'ratio', the parallel curve <name>_Pra of the guide through X, B split there and
    extrapolated by 'length', all joined. With cut points: planes <name>_CPZ / <name>_CPY normal to Z, then Y, cut
    the guide and B first.
    Not for: the whole panel surface (the result is only a narrow strip at the hem); not one call per guide piece.
    Output: name (the surface), cuts (the cut planes) and keep_point (on the side they kept): cut the panel surface
    with catia_gsd_split(cutting=each plane, keep_touching=keep_point). 'deviation_mm': Pra to X; 'check': true
    tangent point to Pra at both guide ends (0 = exact there).
    Placed in: the surface and cut planes in KBE_Geo (visible); process data in KBE_Process (hidden).
    Errors: guides not connected, not one face on each side or faces of similar width, cut point outside the guide:
    ask the user to adjust the guide or the point; what was built is kept.
    Same method as Kbe.FlangeSupport.
    """
    doc, part = s.part_doc()
    try:
        s.find(part, name)
    except Exception:  # noqa: BLE001 - not there: fine
        pass
    else:
        raise ValidationError_(f"'{name}' already exists.", hint="Use another name.")
    sides = catia_flange_sides(s, guides, samples=samples, scope=scope, name=name, geo_set=geo_set)
    guide, panel, flange = sides["guide_copy"], sides["panel"], sides["flange"]
    cons = f"{name}_Construction"
    cuts = []
    for axis, point in (("Z", cut_z_point), ("Y", cut_y_point)):
        if point is not None:
            guide, flange, at, plane = _cut_flange(s, guide, flange, axis, point, name, cons, geo_set)
            cuts.append({"axis": axis, "at": at, "plane": plane, "guide": guide, "flange": flange})
    # the side every cut kept: the panel is cut the same way later (designer 12-25), keep_touching=keep_point
    keep = catia_gsd_point_on_curve(s, guide, 0.5, name=f"{name}_Keep", geo_set=cons)["name"] if cuts else None
    tag = _tag(s)
    tp = _tangent_point(s, guide, panel, flange, ratio, tag, sides["strip"])
    pra = _parallel_through(s, guide, flange, tp["point"], f"{name}_Pra", cons)
    c = catia_gsd_split(s, flange, pra["name"], keep_touching=panel, name=f"{name}_C", geo_set=cons)
    edges = _edges_along(s, c["name"], pra["name"], panel)
    if not edges:
        raise FeatureError(
            f"No edge of {c['name']} lies along {pra['name']}.",
            hint="Check the split (catia_gsd_inspect); the tangent point may be at the end of the flange arc.",
        )
    ext, extrapolated_by = _extrapolate_along(s, pra["name"], edges, c["name"], length, f"{name}_D", cons)
    result = catia_gsd_join(s, [*ext, c["name"]], name=name, geo_set=geo_set)["name"]
    check = []
    for k, r in enumerate((0.0, 1.0), 1):
        try:
            t = _tangent_point(s, guide, panel, flange, r, f"{tag}E{k}", sides["strip"])
            check.append({"ratio": r, "distance_mm": round(_dist(s, pra["name"], t["point"]), 4)})
        except Exception as exc:  # noqa: BLE001 - an end at a corner: no section there
            check.append({"ratio": r, "error": str(exc).splitlines()[0]})
    for hidden in (guide, panel, flange, cons, TANGENT_CONSTRUCTION):
        _hide(s, hidden)
    out: dict[str, Any] = {
        "ok": True,
        "result": result,
        "guide_copy": guide,
        "guide_pieces": len(guides),
        "panel": panel,
        "flange": flange,
        "outer_faces": sides["outer_faces"],
        "tangent_point": tp["point"],
        "tangent_construction": tp.get("construction"),
        "parallel": pra["name"],
        "deviation_mm": pra["deviation_mm"],
        "trimmed": c["name"],
        "flipped": c.get("flipped"),
        "edges": edges,
        "extrapolations": ext,
        "extrapolated_by": extrapolated_by,
        "check": check,
    }
    if cuts:
        out["cuts"] = cuts
        out["keep_point"] = keep
    warnings = [w for w in (sides.get("warning"), tp.get("warning"), c.get("warning")) if w]
    if tp.get("construction") == "extremum":
        warnings.append("The tangent point used the fallback (extremum of the section), not the reflect line.")
    if extrapolated_by == "edges":
        warnings.append("No single extrapolation: extrapolated edge by edge, then joined.")
    if pra["deviation_mm"] > 0.01:
        warnings.append(f"{pra['name']} misses the tangent point by {pra['deviation_mm']} mm.")
    if warnings:
        out["warnings"] = warnings
    return out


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
InnerBoundaries = Annotated[
    Optional[list[Ref]],
    Field(
        max_length=20,
        description="Closed curves lying on the surface (project them first, e.g. a lettering frame) used as inner "
        "boundaries: holes are cut by them, circles keep edge_min / edge_preferred from them as from the edge, and "
        "centres inside them are rejected (status inside_inner_boundary).",
    ),
]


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


def _row_samples(s: Session, row: str, start: str, m: int, tag: str, g: str) -> list[list[float]]:
    """m + 1 points at ratio j/m along the row from 'start' (kept, hidden, as process data); [] when CATIA refuses."""
    pts = []
    for j in range(m + 1):
        name = f"{tag}_S{j}"
        try:
            catia_gsd_point_on_curve(s, row, j / m, reference_point=start, name=name, geo_set=g)
            pts.append(_xyz(s, name))
        except FeatureError as exc:
            log.info("row sample %s: %s", name, exc)
            return []
    return pts


def _even_ratios(pts: list[list[float]], pitch: float) -> list[float] | None:
    """Ratios of n points on a closed row (sampled as the polyline 'pts', first = last = the start) whose
    straight distances to the next point - the last one back to the start included - are all equal and at least
    'pitch', n as large as fits. Spacing by arc length leaves corners short (chord < arc) and their circles get
    rejected; equal chords keep the gaps even. None for an open row or too few samples."""
    if len(pts) < 4:
        return None
    cum = [0.0]
    for a, b in zip(pts, pts[1:], strict=False):
        cum.append(cum[-1] + _len(_sub(b, a)))
    total = cum[-1]
    if total <= 0 or _len(_sub(pts[-1], pts[0])) > max(0.01, 1e-4 * total):
        return None

    def at(t: float) -> list[float]:
        k = min(len(pts) - 2, max(0, bisect.bisect_right(cum, t) - 1))
        seg = cum[k + 1] - cum[k]
        u = 0.0 if seg <= 0 else (t - cum[k]) / seg
        return [a + (b - a) * u for a, b in zip(pts[k], pts[k + 1], strict=True)]

    def step(t: float, d: float) -> float | None:
        """The first parameter after t whose point is d away (straight) from the point at t."""
        q, p0 = at(t), at(t)
        for k in range(max(0, bisect.bisect_right(cum, t) - 1), len(pts) - 1):
            t0 = max(t, cum[k])
            a, w = _sub(p0, q), _sub(pts[k + 1], p0)
            aa, ab, ww = _dot(a, a), _dot(a, w), _dot(w, w)
            if ww > 0 and (disc := ab * ab - ww * (aa - d * d)) >= 0:
                u = (-ab + math.sqrt(disc)) / ww  # leaving the sphere of radius d around q
                if 0 <= u <= 1:
                    return t0 + u * (cum[k + 1] - t0)
            p0 = pts[k + 1]
        return None

    def walk(n: int, d: float) -> list[float] | None:
        """n parameters spaced d apart, or None when they do not fit with the closing distance >= d."""
        ts = [0.0]
        for _ in range(n - 1):
            t = step(ts[-1], d)
            if t is None:
                return None
            ts.append(t)
        return ts if n == 1 or _len(_sub(at(ts[-1]), pts[0])) >= d - 1e-9 else None

    n = max(1, math.floor(total / pitch))
    while n > 1 and walk(n, pitch) is None:
        n -= 1
    if n == 1:
        return [0.0]
    lo, hi = pitch, total / n + pitch
    for _ in range(50):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if walk(n, mid) is not None else (lo, mid)
    ts = walk(n, lo) or walk(n, pitch)
    if not ts:
        return None
    m = len(pts) - 1  # sample j is at ratio j/m of the real curve: map back through the sample index

    def ratio(t: float) -> float:
        k = min(m - 1, max(0, bisect.bisect_right(cum, t) - 1))
        seg = cum[k + 1] - cum[k]
        return (k + (0.0 if seg <= 0 else (t - cum[k]) / seg)) / m

    return [ratio(t) for t in ts]


def _curve_ends(s: Session, name: str) -> tuple[list[float], list[float]] | None:
    doc, part = s.part_doc()
    try:
        p = list(s.vbs_array(s.spa(doc).GetMeasurable(refs.resolve(s, doc, part, name)), "GetPointsOnCurve", 9))
    except Exception:  # noqa: BLE001 - not readable as a curve
        return None
    return p[0:3], p[6:9]


def _check_inner(s: Session, surface: str, outer: str, curve: str) -> None:
    """An inner boundary must be closed, lie on the surface and keep clear of its outer edge."""
    ends = _curve_ends(s, curve)
    if ends is not None and _len(_sub(ends[0], ends[1])) > 0.01:
        raise ValidationError_(
            f"Inner boundary {curve} is not closed (its ends are {_len(_sub(ends[0], ends[1])):.3f} mm apart).",
            hint="Join its pieces into one closed curve.",
        )
    off = _dist(s, curve, surface)
    if off > 0.01:
        raise ValidationError_(
            f"Inner boundary {curve} is not on the surface ({off:.3f} mm away).",
            hint="Project it onto the surface first (catia_gsd_project).",
        )
    if _dist(s, curve, outer) < 0.01:
        raise ValidationError_(
            f"Inner boundary {curve} touches the outer edge of the surface.",
            hint="An inner boundary must lie inside the surface; use 'contour' for the outer one.",
        )


def _cut_holes(s: Session, surface: str, inner: list[str], tag: str, g: str) -> str:
    """Designer 12-23: a whole surface and closed curves on it. Each curve is checked (closed, on the surface, clear
    of the outer edge), then trims a hole; the piece still touching the original outer boundary is kept. The
    trimmed surfaces stay in the set (process data)."""
    outer = catia_gsd_boundary(s, surface, name=f"{tag}_Outer0", geo_set=g)["name"]
    for curve in inner:
        _check_inner(s, surface, outer, curve)
    for k, curve in enumerate(inner, 1):
        try:
            surface = catia_gsd_split(
                s, surface, curve, keep_touching=outer, name=f"{tag}_Holed{k}", geo_set=g
            )["name"]  # fmt: skip
        except FeatureError as exc:
            raise FeatureError(
                f"Inner boundary {curve} does not cut {surface}: it must be a closed curve on the surface (project "
                "it first) inside it, not touching the outer edge."
            ) from exc
    return surface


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
    spacing_tolerance: float = 0.0,
    inner: list[str] | None = None,
) -> tuple[dict[str, Any], list[dict], list[dict]]:
    """(axes at the surface centre, accepted, rejected); each centre {'point','xyz','edge_gap_mm',...}."""
    r = diameter / 2
    pref = edge_min if edge_preferred is None else max(edge_preferred, edge_min)
    if _set_exists(s, surface):  # task 61: the geometrical set was still selected
        raise ValidationError_(
            f"{surface} is a geometrical set, not a surface.", hint="Pick the surface (or a face of the solid)."
        )
    surface = _as_surface(s, surface, tag, g)
    if inner:
        surface = _cut_holes(s, surface, inner, tag, g)
    boundary = catia_gsd_boundary(s, surface, name=f"{tag}_Bnd", geo_set=g)["name"]
    ax = _surface_axes(s, surface, boundary, tag, g)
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
        length = _length(s, row)
        n = max(1, math.floor(length / (diameter + gap)))
        start = catia_gsd_project(s, ax["centre"], row, name=f"{tag}_K0", geo_set=g)["name"]
        cands.append((start, None))
        m = min(160, max(48, math.ceil(3 * length / (diameter + gap))))
        ratios = _even_ratios(_row_samples(s, row, start, m, tag, g), diameter + gap) or [i / n for i in range(n)]
        for i, t in enumerate(ratios[1:], 1):
            p = catia_gsd_point_on_curve(s, row, t, reference_point=start, name=f"{tag}_K{i}", geo_set=g)
            cands.append((p["name"], None))
    rows = []
    for point, raw in cands:
        edge = _dist(s, point, boundary) - r  # to every boundary (holes included) minus the radius
        status = "too_close_to_edge" if edge < edge_min else "below_preferred_edge" if edge < pref - 1e-3 else "ok"
        row = {"point": point, "raw": raw, "xyz": _xyz(s, point), "edge_gap_mm": round(edge, 4)}
        if inner:  # checked on its own too (designer 12-23): the circle against each inner boundary
            gap_in = min(_dist(s, point, c) for c in inner) - r
            row["inner_gap_mm"] = round(gap_in, 4)
            if _dist(s, point, surface) > 0.01:
                status = "inside_inner_boundary"
            elif gap_in < edge_min:
                status = "too_close_to_inner_boundary"
        row["status"] = status
        rows.append(row)
    accepted: list[dict] = []
    bad = ("too_close_to_edge", "inside_inner_boundary", "too_close_to_inner_boundary")
    rejected = [x for x in rows if x["status"] in bad]
    for row in (x for x in rows if x["status"] not in bad):
        near = min((_len(_sub(row["xyz"], a["xyz"])) - diameter for a in accepted), default=None)
        row["nearest_gap_mm"] = None if near is None else round(near, 4)
        if near is not None and near < gap - spacing_tolerance:
            row["status"] = "too_close_to_circle"
            rejected.append(row)
        elif len(accepted) >= max_count:
            row["status"] = "over_max_count"
            rejected.append(row)
        else:
            accepted.append(row)
    return ax, accepted, rejected


def _set_exists(s: Session, g: str) -> bool:
    _, part = s.part_doc()
    return any(str(h.Name) == g for h in containers.geo_sets(part))


def _run_tag(s: Session, g: str, base: str) -> str:
    """A prefix not used yet in set g: element names must be unique in the part and earlier runs are kept."""
    _, part = s.part_doc()
    hb = next((h for h in containers.geo_sets(part) if str(h.Name) == g), None)
    n = int(safe_get(hb.HybridShapes, "Count", 0) or 0) if hb is not None else 0
    return f"{base}{n + 1}"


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
    spacing_tolerance: Annotated[
        float,
        Field(ge=0, description="Allow circles to be up to this much closer than 'gap' (mm); 0 = strict."),
    ] = 10.0,
    inner_boundaries: InnerBoundaries = None,
) -> dict:
    """Centres for circles on a surface, computed and checked, no circle built: look at positions and reasons first.

    Use: without 'centres' one row along the outer contour, edge_preferred (else edge_min) + radius inside it, at equal
    distances of at least diameter + gap; 'inner_boundaries' are closed curves on the surface treated as holes. To
    adjust, pass the [x,y,z] you keep as 'centres'.
    Not for: building the circles (catia_circle_sketches does the same check itself).
    Output: per point edge_gap_mm (radius already subtracted), nearest_gap_mm, status ok / below_preferred_edge (kept)
    / too_close_to_edge / too_close_to_circle / over_max_count / inside_inner_boundary.
    Placed in: check points in KBE_Process, hidden, rejected ones included.
    Errors: an inner boundary that is open, off the surface or touching the outer edge: stops with the reason.
    Same method as Kbe.CircleCentres.
    """
    g = CIRCLE_CHECK
    tag = _run_tag(s, g, "Hc")
    try:
        with keep_failed(s):  # designer 12-23: the points and any element CATIA refused stay, to see the process
            _, acc, rej = _place(
                s, surface, diameter, gap, edge_min, edge_preferred, centres, contour, max_count, tag, g,
                spacing_tolerance=spacing_tolerance, inner=inner_boundaries,
            )  # fmt: skip
    finally:
        _hide(s, g)
    return {
        "count": len(acc),
        "process_set": g,
        "centres": [_public(x) for x in acc],
        "rejected": [_public(x) for x in rej],
    }


def _sketch_axis(s: Session, sketch: str) -> list[float]:
    _, part = s.part_doc()
    return list(s.vbs_array(s.find(part, sketch), "GetAbsoluteAxisData", 9))


def _surface_axes(s: Session, surface: str, boundary: str, tag: str, g: str) -> dict[str, Any]:
    """Centre, normal n and in-surface directions u, v of a surface: its centre of gravity projected onto it; when that
    does not project (task 57: a hollow or strongly curved surface, the centre of gravity off it), the nearest point
    of its boundary and the surface normal there. Only directions are taken from the user's line, never a hit."""
    for k, ref in enumerate(([1.0, 0.0, 0.0], [0.0, 1.0, 0.0])):
        try:
            return _axes(s, [surface], surface, ref, f"{tag}{'' if k == 0 else 'b'}", g)
        except FeatureError as exc:  # X along the normal, or the centre does not project
            log.info("surface centre by projection failed: %s", exc)
    raw = catia_gsd_point(s, *_cog(s, surface), name=f"{tag}_CogB", geo_set=g)["name"]
    on = catia_gsd_project(s, raw, boundary, name=f"{tag}_CenterB", geo_set=g)["name"]
    line = catia_gsd_line_normal(s, surface, on, 50.0, name=f"{tag}_NB", geo_set=g)["name"]
    n = _line_dir(s, line)
    for t in ([1.0, 0.0, 0.0], [0.0, 1.0, 0.0]):
        k = _dot(t, n)
        u = [t[i] - k * n[i] for i in range(3)]
        if _len(u) > 1e-6:
            break
    u = [x / _len(u) for x in u]
    v = [n[1] * u[2] - n[2] * u[1], n[2] * u[0] - n[0] * u[2], n[0] * u[1] - n[1] * u[0]]
    return {"centre": on, "c": _xyz(s, on), "n": n, "u": u, "v": v, "normal_line": line}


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
    inner_boundaries: InnerBoundaries = None,
) -> dict:
    """Circles of a diameter on a surface (which may have holes), in one sketch.

    Centre points first (as catia_circle_centres: a row along the outer contour, or the given centres), each
    checked against the boundary (holes included: distance minus radius >= edge_min) and the other circles
    (gap); then one sketch <name>_Sketch on a plane through the surface centre normal to 'direction' (default the
    surface normal there), with a circle at each kept centre (seen along the direction). The centre points and
    the plane stay in 'CircleConstruction', hidden; rejected centres are listed with the reason.
    """
    g = CIRCLE_CONSTRUCTION
    ax, acc, rej = _place(
        s, surface, diameter, gap, edge_min, edge_preferred, centres, contour, max_count, name, g,
        inner=inner_boundaries,
    )  # fmt: skip
    if not acc:
        _hide(s, g)
        raise FeatureError(
            f"No circle fits: {len(rej)} centres rejected.",
            hint="Lower edge_min / gap, or give centres; catia_circle_centres lists the reasons.",
        )
    d = ax["n"] if direction is None else _direction_of(s, direction)
    plane = catia_gsd_plane_equation(s, *d, _dot(d, ax["c"]), name=f"{name}_Plane", geo_set=g)["name"]
    sk = catia_create_sketch(s, support=plane, name=f"{name}_Sketch")["name"]
    a = _set_sketch_axis(s, sk, ax["c"], d)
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


def _circle_group(s: Session, label: str) -> tuple[list[Any], Any | None]:
    """The sketches and construction set of an earlier circle-sketches call with this name prefix."""
    _, part = s.part_doc()
    sets = list(containers.geo_sets(part))
    pattern = re.compile(rf"^{re.escape(label)}_Sketch\d+$")
    owners = [b.Sketches for b in iter_collection(part.Bodies)] + [hb.HybridSketches for hb in sets]
    sketches = [sk for coll in owners for sk in iter_collection(coll) if pattern.match(str(sk.Name))]
    construction = next((hb for hb in sets if str(hb.Name) == f"{label}_Construction"), None)
    return sketches, construction


def _keep_old(s: Session, label: str, sketches: list[Any], construction: Any) -> str:
    """Rename an earlier circle set to <label>_Old<k>_... and hide it (designer 12-23: nothing is deleted)."""
    doc, part = s.part_doc()
    k = 1
    while s.name_taken(part, f"{label}_Old{k}_Construction") or s.name_taken(part, f"{label}_Old{k}_Sketch1"):
        k += 1
    prefix = f"{label}_Old{k}"
    for sk in sketches:
        sk.Name = prefix + str(sk.Name)[len(label) :]
    if construction is not None:
        construction.Name = f"{prefix}_Construction"
    shown = sketches + ([construction] if construction is not None else [])
    if shown:
        s.hide(doc, shown)
    return prefix


@tool("gsd", tier="write")
def catia_circle_sketches(
    s: Session,
    surface: Surface,
    radius: Annotated[float, Field(gt=0, description="Circle radius (mm).")],
    spacing: Annotated[float, Field(ge=0, description="Suggested clear spacing between circles (edge to edge, mm).")],
    direction: Annotated[
        Optional[Union[Annotated[list[float], Field(min_length=3, max_length=3)], str]],
        Field(
            description="Only says which side is outward ([dx,dy,dz], a line, or a plane's normal): the surface "
            "normal at each centre is taken on its side. Not given: the normal of CATIA's tangent plane (reported)."
        ),
    ] = None,
    offset: Annotated[
        float,
        Field(
            description="Move each centre off the surface along the surface normal there (mm, outward; 0 = on "
            "the surface; negative = inward)."
        ),
    ] = 0.0,
    edge_min: EdgeMin = 1.0,
    edge_preferred: EdgePreferred = None,
    spacing_tolerance: Annotated[
        float,
        Field(ge=0, description="Allow circles to be up to this much closer than 'spacing' (mm); 0 = strict."),
    ] = 10.0,
    centres: Centres = None,
    contour: Contour = None,
    max_count: MaxCount = 50,
    name: Annotated[str, Field(min_length=1, max_length=30, description="Name prefix.")] = "Circle",
    replace: Annotated[
        bool,
        Field(
            description="Build anew under the same name: the earlier sketches are renamed <name>_Old<k>_... and hidden."
        ),
    ] = False,
    inner_boundaries: InnerBoundaries = None,
) -> dict:
    """Circles on a surface, each in its own sketch, on a plane normal to the surface normal there (designer 12-25).

    Use: centres as in catia_circle_centres, or your own 'centres'; 'offset' moves each centre outward along the
    surface normal (0 = on the surface). 'spacing' is edge to edge and may fall short by 'spacing_tolerance'.
    Not for: all circles in one sketch (catia_circles_on_surface).
    Output: sketches <name>_Sketch1..N with their centre and normal; rejected centres with the reason.
    Other side: turn 'direction' round, or give a negative offset.
    Placed in: the sketches in KBE_Sketch, visible; centres and planes in KBE_Process/<name>_Construction, hidden.
    'replace' renames an earlier result <name>_Old<k>_... and hides it.
    Errors: no circle fits: lower edge_min / spacing. Others as catia_circle_centres.
    Same method as Kbe.CircleSketches.
    """
    label = name
    old_sketches, old_construction = _circle_group(s, label)
    kept_old = None
    if not old_sketches:  # tasks 61 / 62: a set without sketches holds a query's process data; it is reused
        old_construction = None
    if old_sketches:
        if not replace:
            raise ValidationError_(
                f"Circle sketches named '{label}' already exist.",
                hint="Use another name prefix, or pass replace=true (the earlier set is kept, renamed and hidden).",
            )
        kept_old = _keep_old(s, label, old_sketches, old_construction)
    g = f"{label}_Construction"
    # element names are unique in the part: after a replace the kept old elements still hold the plain prefix, and
    # a reused set may already hold elements named with it
    tag = f"{kept_old}_New" if kept_old is not None else label if not _set_exists(s, g) else _run_tag(s, g, label)
    with keep_failed(s):  # designer 12-23: the process stays visible, its errors included
        _, acc, rej = _place(
            s, surface, 2 * radius, spacing, edge_min, edge_preferred, centres, contour, max_count, tag, g,
            spacing_tolerance=spacing_tolerance, inner=inner_boundaries,
        )  # fmt: skip
    if not acc:
        _hide(s, g)
        raise FeatureError(
            f"No circle fits: {len(rej)} centres rejected.",
            hint="Lower edge_min / spacing, increase spacing_tolerance, or give centres; catia_circle_centres lists "
            "the reasons.",
        )
    side = None if direction is None else _direction_of(s, direction)
    made = []
    for i, row in enumerate(acc, 1):
        # designer 12-25: the sketch plane is normal to the surface normal at the centre; the centre moves along it
        tangent = f"{tag}_Plane{i}" if offset == 0 else f"{tag}_Tangent{i}"
        catia_gsd_plane_tangent(s, surface, row["point"], name=tangent, geo_set=g)
        d = _plane_normal(s, tangent)
        if side is not None and _dot(d, side) < 0:
            d = [-x for x in d]
        c = [row["xyz"][k] + offset * d[k] for k in range(3)]
        plane = tangent
        if offset != 0:
            catia_gsd_point(s, *c, name=f"{tag}_Centre{i}", geo_set=g)
            plane = catia_gsd_plane_equation(s, *d, _dot(d, c), name=f"{tag}_Plane{i}", geo_set=g)["name"]
        sk = catia_create_sketch(s, support=plane, name=f"{label}_Sketch{i}")["name"]
        a = _set_sketch_axis(s, sk, c, d)  # the sketch origin is the centre itself
        rel = _sub(c, a[0:3])
        catia_sketch_add(
            s, sk,
            elements=[CircleEl(type="circle", id="circle", cx=_dot(rel, a[3:6]), cy=_dot(rel, a[6:9]), r=radius)],
        )  # fmt: skip
        made.append(
            {
                "sketch": sk,
                "plane": plane,
                "centre": [round(x, 4) for x in c],
                "on_surface": [round(x, 4) for x in row["xyz"]],
                "normal": [round(x, 6) for x in d],
                "edge_gap_mm": row["edge_gap_mm"],
            }
        )
    _hide(s, g)  # process data (centres, contour row, planes) stays, hidden
    return {
        "ok": True,
        "count": len(made),
        "sketches": made,
        "sketch": made[0]["sketch"],
        "outward": None if side is None else [round(x, 6) for x in side],
        "offset_mm": offset,
        "radius_mm": radius,
        "spacing_mm": spacing,
        "spacing_tolerance_mm": spacing_tolerance,
        "centres": [_public(x) for x in acc],
        "rejected": [_public(x) for x in rej],
        "construction": g,
        "kept_old": kept_old,
    }


OutsidePoint = Annotated[
    Toward,
    Field(
        description="A point off the surface / off the cutting element (e.g. 'Point.5'); any other element (a body "
        "such as 'Body.3', a solid) stands for its centre of gravity, a list (e.g. all the text solids) for their mean."
    ),
]


def _point_or_cog(s: Session, name: str | list[str]) -> list[float]:
    """Position of a point, else the centre of gravity of the element (a body is measured as a whole; assistant
    log 12-26: "keep the side where the text solids are"); of several, the mean. Same rule as Kbe.PointOrCog."""
    if isinstance(name, list):
        at = [_point_or_cog(s, n) for n in name]
        return [sum(c) / len(at) for c in zip(*at, strict=True)]
    try:
        return _xyz(s, name)
    except Exception:  # noqa: BLE001 - not a point
        pass
    doc, part = s.part_doc()
    try:
        ref = refs.resolve_measured(s, doc, part, name)
    except Exception:  # noqa: BLE001 - a body is found by name
        ref = part.CreateReferenceFromObject(s.find(part, name))
    return list(s.vbs_array(s.spa(doc).GetMeasurable(ref), "GetCOG", 3))


@tool("gsd", tier="write")
def catia_surface_normal_toward(
    s: Session,
    surface: Annotated[Ref, Field(description="The surface whose side is asked.")],
    outside_point: Annotated[Ref, Field(description="A point off the surface (e.g. 'Point.5').")],
    name: Annotated[str, Field(min_length=1, max_length=30, description="Name prefix.")] = "NormalToward",
    geo_set: GeoSet = None,
) -> dict:
    """Which way a surface faces, from a point off it (designer 12-25): the point is projected onto the surface
    (<name>_Foot), the tangent plane there (<name>_Tangent) gives the normal, turned to the point's side. Both
    elements stay, hidden. Use the normal as the 'outward' direction of later steps (e.g. catia_circle_sketches).
    Fails when the point lies on the surface or does not project onto it."""
    foot = catia_gsd_project(s, outside_point, surface, name=f"{name}_Foot", geo_set=geo_set)["name"]
    tangent = catia_gsd_plane_tangent(s, surface, foot, name=f"{name}_Tangent", geo_set=geo_set)["name"]
    n = _plane_normal(s, tangent)
    o, f = _xyz(s, outside_point), _xyz(s, foot)
    h = _dot(n, _sub(o, f))
    _hide(s, foot)
    _hide(s, tangent)
    if abs(h) < 1e-3:
        raise FeatureError(
            f"{outside_point} lies on {surface} ({abs(h):.4f} mm): no side to tell.", hint="Give a point off it."
        )
    if h < 0:
        n = [-x for x in n]
    return {
        "ok": True,
        "normal": [round(x, 6) for x in n],
        "foot": [round(x, 4) for x in f],
        "distance_mm": round(abs(h), 4),
        "foot_point": foot,
        "tangent_plane": tangent,
    }


def _plane_ref(s: Session, ref: Any) -> list[float] | None:
    """Origin and unit normal of a planar element given as a reference, or None when it is not planar."""
    doc, _ = s.part_doc()
    try:
        v = s.vbs_array(s.spa(doc).GetMeasurable(ref), "GetPlane", 9)
    except Exception:  # noqa: BLE001 - not a plane
        return None
    n = [v[4] * v[8] - v[5] * v[7], v[5] * v[6] - v[3] * v[8], v[3] * v[7] - v[4] * v[6]]
    length = math.sqrt(sum(x * x for x in n)) or 1.0
    return list(v[0:3]) + [x / length for x in n]


def _keep_side(s: Session, sn: str, cutting: str, plane: list[float] | None, outside: str | list[str]) -> dict:
    """Keep the side of split sn where the point (or element's centre of gravity) outside lies: with a planar cutter
    the kept part's centre of gravity must be on the point's side of the plane, otherwise the side nearer to the
    point is kept. Flipped in place. Shared by catia_gsd_split_keep_side and catia_orient_toward (designer 12-26:
    one keep-side rule). Same method as Kbe.SplitKeepingSideOf / Kbe.OrientToward."""
    o = _point_or_cog(s, outside)
    if plane is not None:

        def side(q: list[float]) -> float:
            return _dot(_sub(q, plane[0:3]), plane[3:6])

        ho = side(o)
        if abs(ho) < 1e-3:
            raise FeatureError(f"{outside} lies on the plane {cutting}.", hint="Give a point off the plane.")
        flipped = side(_cog(s, sn)) * ho < 0
        if flipped:
            catia_gsd_edit(s, sn, flip=True)
            if side(_cog(s, sn)) * ho <= 0:
                raise FeatureError(
                    f"Neither side of {sn} is on the side of {outside}.",
                    hint="Check the cutting plane and the point.",
                )
        return {"basis": "plane", "flipped": flipped}
    first = _touch_mm(s, sn, outside)
    catia_gsd_edit(s, sn, flip=True)
    second = _touch_mm(s, sn, outside)
    if abs(first - second) <= 0.01:
        raise FeatureError(
            f"Both sides of {sn} are {first:.3f} mm from {outside}.",
            hint="The cutter is not a plane: give a point clearly nearer to one side.",
        )
    flipped = second < first
    if not flipped:
        catia_gsd_edit(s, sn, flip=True)
    return {"basis": "distance", "flipped": flipped, "distance_mm": round(min(first, second), 4)}


def _plane_of(s: Session, name: str) -> list[float] | None:
    """Origin and unit normal of a plane, or None when the element is not planar."""
    doc, part = s.part_doc()
    try:
        v = s.vbs_array(s.spa(doc).GetMeasurable(refs.resolve(s, doc, part, name)), "GetPlane", 9)
    except Exception:  # noqa: BLE001 - not a plane
        return None
    return list(v[0:3]) + _plane_normal(s, name)


@tool("gsd", tier="write")
def catia_gsd_split_keep_side(
    s: Session,
    element: Annotated[Ref, Field(description="Curve or surface to split.")],
    cutting: Annotated[Ref, Field(description="Cutting element (a plane, curve or surface).")],
    outside_point: OutsidePoint,
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Split a curve or surface and keep the side where a reference element lies, touching or not (designer 12-25).

    Use: outside_point is a point, or a body / solid (its centre of gravity), or a list (their mean, e.g. all text
    solids). Planar cutter: the kept part's centre of gravity must be on that side of the plane; else the nearer
    side is kept.
    Not for: the part that must stay connected to an element (catia_gsd_split with keep_touching); solids
    (catia_split_solid with toward).
    Output: name, flipped, basis (which rule decided).
    Other side: a wrong side is flipped in place; for the other side give a point there.
    Placed in: KBE_Geo, visible.
    Errors: the point lies on the cutting plane, or both sides are equally near: ask for a point clearly on one side.
    Same method as Kbe.SplitKeepingSideOf.
    """
    out = catia_gsd_split(s, element, cutting, name=name, geo_set=geo_set)
    return dict(out, **_keep_side(s, out["name"], cutting, _plane_of(s, cutting), outside_point))


@tool("gsd", tier="write")
def catia_point_on_element(
    s: Session,
    element: Annotated[
        Ref, Field(description="A solid (body or a feature in it), surface, face, plane, curve, line or point.")
    ],
    name: Annotated[str, Field(min_length=1, max_length=30, description="Name of the new point.")] = "AnyPoint",
    geo_set: GeoSet = None,
) -> dict:
    """A point on any element (designer 12-25), chosen by its kind: a curve or line - its middle; a surface or
    plane - its middle point; a face of a solid - extracted first (<name>_Face, hidden), then its middle; a solid -
    its largest face extracted (<name>_Face, hidden), then its middle; a point - a point at the same place. The
    point is on the element's skin, not inside a solid. 'how' says which rule was used."""
    doc, part = s.part_doc()
    m = s.spa(doc).GetMeasurable(refs.resolve(s, doc, part, element))

    def read(attr: str) -> float:
        try:
            return float(getattr(m, attr))
        except Exception:  # noqa: BLE001 - not this kind of element
            return 0.0

    up = [0.0, 0.0, 1.0]
    if read("Volume") > 0:
        obj = s.find(part, element)
        body = (
            obj if safe_get(obj, "Shapes", None) is not None else safe_get(safe_get(obj, "Parent", None), "Parent", obj)
        )
        faces = catia_list_faces(s, scope=str(body.Name))["faces"]
        if not faces:
            raise FeatureError(f"{element} has no face to put a point on.")
        best = max(faces, key=lambda f: f.get("area_mm2") or 0)
        face = catia_gsd_extract(s, best["index"], name=f"{name}_Face", geo_set=geo_set)["name"]
        _hide(s, face)
        pt = catia_gsd_point_on_surface(s, face, up, 0, name=name, geo_set=geo_set)["name"]
        how = f"solid: middle of its largest face ({best['index']}, {len(faces)} faces), extracted as {face}"
    elif read("Area") > 0:
        surface = element
        if _is_face(element):
            surface = catia_gsd_extract(s, element, name=f"{name}_Face", geo_set=geo_set)["name"]
            _hide(s, surface)
        pt = catia_gsd_point_on_surface(s, surface, up, 0, name=name, geo_set=geo_set)["name"]
        how = "surface: its middle point" + (f" (face extracted as {surface})" if surface != element else "")
    elif read("Length") > 0:
        pt = catia_gsd_point_on_curve(s, element, 0.5, name=name, geo_set=geo_set)["name"]
        how = "curve: its middle"
    else:
        try:
            xyz = _xyz(s, element)
        except Exception as e:  # noqa: BLE001
            raise ValidationError_(f"{element} is not a solid, surface, curve or point: {e}") from e
        pt = catia_gsd_point(s, *xyz, name=name, geo_set=geo_set)["name"]
        how = "point: a point at the same place"
    return {"ok": True, "name": pt, "how": how, "xyz": [round(x, 4) for x in _xyz(s, pt)]}
