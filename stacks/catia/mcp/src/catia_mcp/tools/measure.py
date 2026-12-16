"""Measurement and topology listing (SPAWorkbench).

Array-returning measures (centre of gravity, points on curve, plane) go through
VBScript inside CATIA, because late-bound Python receives zeros for them.
"""

from __future__ import annotations

import math
from typing import Annotated, Any, Optional

from pydantic import Field

from ..core import refs
from ..core.com import describe_exception
from ..core.errors import FeatureError
from ..core.session import Session, safe_get, type_name
from ..registry import tool
from ._types import Ref


def _round(v: Any, nd: int = 4) -> Any:
    if isinstance(v, float):
        return round(v, nd)
    if isinstance(v, (list, tuple)):
        return [_round(x, nd) for x in v]
    return v


def _try(fn: Any) -> Any:
    try:
        return fn()
    except Exception:  # noqa: BLE001 - property not applicable to this geometry
        return None


def _measure_all(s: Session, m: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    vol = _try(lambda: float(m.Volume))
    if vol:
        out["volume_mm3"] = vol * s.cfg.volume_scale
    area = _try(lambda: float(m.Area))
    if area:
        out["area_mm2"] = area * s.cfg.area_scale
    length = _try(lambda: float(m.Length))
    if length:
        out["length_mm"] = length
    radius = _try(lambda: float(m.Radius))
    if radius:
        out["radius_mm"] = radius
    cog = _try(lambda: s.vbs_array(m, "GetCOG", 3))
    if cog is not None:
        out["center_of_gravity"] = list(cog)
    if not {"volume_mm3", "area_mm2", "length_mm"} & out.keys():  # a point: its coordinates
        pt = _try(lambda: s.vbs_array(m, "GetPoint", 3))
        if pt is not None:
            out["point"] = list(pt)
    if "length_mm" in out:
        pts = _try(lambda: s.vbs_array(m, "GetPointsOnCurve", 9))
        if pts is not None:
            out["start"], out["mid"], out["end"] = list(pts[0:3]), list(pts[3:6]), list(pts[6:9])
    if "area_mm2" in out and "volume_mm3" not in out:
        plane = _try(lambda: s.vbs_array(m, "GetPlane", 9))
        if plane is not None:
            u, v = plane[3:6], plane[6:9]
            n = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
            norm = math.sqrt(sum(x * x for x in n)) or 1.0
            out["planar"] = True
            out["normal"] = [x / norm for x in n]
    return _round(out)


@tool("measure", tier="read")
def catia_measure(s: Session, target: Ref) -> dict:
    """Measure one element: volume, area, length, radius, centre of gravity, end points, plane normal, point xyz.

    Only the quantities that apply to the element are returned. Result fields: 'volume_mm3', 'area_mm2',
    'length_mm', 'radius_mm', 'center_of_gravity' [x, y, z]; for a curve 'start', 'mid', 'end' [x, y, z];
    for a planar face 'planar' and 'normal'; for a point 'point': its coordinates [x, y, z]
    (point coordinates / position).
    """
    doc, part = s.part_doc()
    r = refs.resolve(s, doc, part, target)
    out = _measure_all(s, s.spa(doc).GetMeasurable(r))
    # a centre of gravity alone says nothing: CATIA could not evaluate the element
    if not {"volume_mm3", "area_mm2", "length_mm", "radius_mm", "point"} & out.keys():
        raise FeatureError(
            f"Nothing measurable on {target!r}: it is empty, not updated (e.g. the macro stopped before Update), "
            "or not a geometric element.",
            hint="Call catia_update, then measure again; catia_get_tree shows the element's type.",
        )
    return {"target": target, **out}


@tool("measure", tier="read")
def catia_measure_body(
    s: Session,
    body: Annotated[Optional[str], Field(description="Body name. Default: the in-work body.")] = None,
    density_kg_m3: Annotated[Optional[float], Field(gt=0, description="Density for mass, e.g. 7850 for steel.")] = None,
) -> dict:
    """Volume, surface area, centre of gravity (and mass if a density is given) of a body.

    Returns 'body', 'volume_mm3', 'area_mm2', 'center_of_gravity' [x, y, z] and 'mass_kg' (with a density).
    """
    doc, part = s.part_doc()
    b = s.find(part, body) if body else s.work_body(part)
    m = s.spa(doc).GetMeasurable(s.ref(part, b))
    out = {"body": str(b.Name), **_measure_all(s, m)}
    if density_kg_m3 and "volume_mm3" in out:
        out["mass_kg"] = round(out["volume_mm3"] * 1e-9 * density_kg_m3, 6)
    return out


@tool("measure", tier="read")
def catia_measure_distance(s: Session, a: Ref, b: Ref) -> dict:
    """Minimum distance between two elements (mm)."""
    doc, part = s.part_doc()
    ra, rb = refs.resolve(s, doc, part, a), refs.resolve(s, doc, part, b)
    d = float(s.spa(doc).GetMeasurable(ra).GetMinimumDistance(rb))
    return {"a": a, "b": b, "distance_mm": round(d, 6)}


@tool("measure", tier="read")
def catia_measure_angle(s: Session, a: Ref, b: Ref) -> dict:
    """Angle between two elements (lines, planes, planar faces) in degrees."""
    doc, part = s.part_doc()
    ra, rb = refs.resolve(s, doc, part, a), refs.resolve(s, doc, part, b)
    ang = float(s.spa(doc).GetMeasurable(ra).GetAngleBetween(rb))
    return {"a": a, "b": b, "angle_deg": round(ang, 6)}


@tool("measure", tier="read")
def catia_list_points(
    s: Session,
    geo_set: Annotated[
        Optional[str], Field(description="Geometrical set name (its sub-sets included). Default: whole part.")
    ] = None,
    name_prefix: Annotated[Optional[str], Field(description="Only points whose name starts with this.")] = None,
    limit: Annotated[int, Field(ge=1, le=2000, description="Maximum number of points.")] = 500,
) -> dict:
    """Points of the part in tree order with their coordinates, to check many points in one call.

    Returns 'points' [{name, set, xyz}] plus the coordinate lists 'x', 'y', 'z' in the same order
    (e.g. path 'x' to check that X increases, 'count' for the number of points). Units: mm.
    """
    doc, part = s.part_doc()
    spa = s.spa(doc)
    found = []
    for path, obj, kind in s.iter_part_objects(part):
        if kind != "hybrid_shape" or "Point" not in type_name(obj):
            continue
        name = str(obj.Name)
        if name_prefix and not name.startswith(name_prefix):
            continue
        if geo_set and geo_set not in path.split("/"):
            continue
        found.append((path, obj, name))
    points = []
    for path, obj, name in found[:limit]:
        item: dict[str, Any] = {"name": name, "set": path}
        try:
            item["xyz"] = _round(list(s.vbs_array(spa.GetMeasurable(s.ref(part, obj)), "GetPoint", 3)))
        except Exception as exc:  # noqa: BLE001 - e.g. a point that failed to update
            item["error"] = describe_exception(exc)
        points.append(item)
    xyz = [p["xyz"] for p in points if "xyz" in p]
    return {
        "count": len(found),
        "points": points,
        "x": [p[0] for p in xyz],
        "y": [p[1] for p in xyz],
        "z": [p[2] for p in xyz],
    }


Scope = Annotated[Optional[str], Field(description="Body or feature name. Default: the in-work body.")]
Limit = Annotated[int, Field(ge=1, le=2000, description="Maximum number of items to measure.")]


@tool("measure", tier="read")
def catia_list_edges(s: Session, scope: Scope = None, limit: Limit = 200) -> dict:
    """Edges of a body with length, end points and a stable 'token' (edge@midpoint) for other tools.

    Use the token (or 'edge#N') in catia_fillet / catia_chamfer / patterns.
    Returns 'scope', 'total' and 'edges' [{index, token, length_mm, start, mid, end, radius_mm (arcs)}].
    """
    doc, part = s.part_doc()
    all_refs = refs.topology(s, doc, part, "edge", scope, unique=True)
    spa = s.spa(doc)
    suffix = f"@{scope}" if scope else ""
    items = []
    for i, r in enumerate(all_refs[:limit], start=1):
        item: dict[str, Any] = {"index": f"edge#{i}{suffix}"}
        try:
            m = spa.GetMeasurable(r)
            item["length_mm"] = round(float(m.Length), 4)
            pts = s.vbs_array(m, "GetPointsOnCurve", 9)
            item["start"], item["mid"], item["end"] = (_round(list(pts[k : k + 3])) for k in (0, 3, 6))
            item["token"] = f"edge@{refs.format_point(pts[3:6])}{suffix}"
            radius = _try(lambda m=m: float(m.Radius))
            if radius:
                item["radius_mm"] = round(radius, 4)
        except Exception as exc:  # noqa: BLE001
            item["error"] = describe_exception(exc)
        items.append(item)
    return {"scope": scope or str(s.work_body(part).Name), "total": len(all_refs), "edges": items}


@tool("measure", tier="read")
def catia_list_faces(s: Session, scope: Scope = None, limit: Limit = 200) -> dict:
    """Faces of a body with area, centre, normal (planar faces) and an index token 'face#N'.

    For a proximity token use a point you know lies on the face: 'face@X,Y,Z'.
    The centre of a planar face is a good candidate when the face is convex.
    Returns 'scope', 'total' and 'faces' [{index, area_mm2, center_of_gravity, planar, normal (planar faces)}].
    """
    doc, part = s.part_doc()
    all_refs = refs.topology(s, doc, part, "face", scope, unique=True)
    spa = s.spa(doc)
    suffix = f"@{scope}" if scope else ""
    items = []
    for i, r in enumerate(all_refs[:limit], start=1):
        item: dict[str, Any] = {"index": f"face#{i}{suffix}"}
        try:
            m = spa.GetMeasurable(r)
            item.update(_measure_all(s, m))
        except Exception as exc:  # noqa: BLE001
            item["error"] = describe_exception(exc)
        items.append(item)
    return {"scope": scope or str(safe_get(s.work_body(part), "Name", "")), "total": len(all_refs), "faces": items}


@tool("measure", tier="read")
def catia_bounding_box(s: Session, scope: Scope = None) -> dict:
    """Axis-aligned bounding box of a body (part coordinates), from the end and mid points of its edges.

    Exact for bodies bounded by planes; a curved face may bulge slightly beyond its edges.
    Returns 'min' [x, y, z], 'max' [x, y, z], 'size' [dx, dy, dz] (mm) and 'edges' (edges sampled).
    """
    doc, part = s.part_doc()
    all_refs = refs.topology(s, doc, part, "edge", scope, unique=True)
    if not all_refs:
        raise FeatureError("The body has no edges: it is empty or bounded by closed surfaces only.")
    spa = s.spa(doc)
    lo, hi = [math.inf] * 3, [-math.inf] * 3
    for r in all_refs[:5000]:
        pts = s.vbs_array(spa.GetMeasurable(r), "GetPointsOnCurve", 9)
        for k in (0, 3, 6):
            for i in range(3):
                lo[i] = min(lo[i], pts[k + i])
                hi[i] = max(hi[i], pts[k + i])
    return {
        "scope": scope or str(safe_get(s.work_body(part), "Name", "")),
        "min": _round(lo),
        "max": _round(hi),
        "size": _round([hi[i] - lo[i] for i in range(3)]),
        "edges": len(all_refs),
    }
