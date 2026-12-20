"""Measurement and topology listing (SPAWorkbench).

Array-returning measures (centre of gravity, points on curve, plane) go through
VBScript inside CATIA, because late-bound Python receives zeros for them.
"""

from __future__ import annotations

import math
from typing import Annotated, Any, Optional

from pydantic import Field

from ..core import refs
from ..core.com import describe_exception, unwrap
from ..core.errors import FeatureError
from ..core.session import TMP_SET_NAME, Session, iter_collection, safe_get, type_name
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
def catia_edge_faces(
    s: Session,
    edge: Annotated[str, Field(description="The edge or curve lying on the body, e.g. a selected edge name.")],
    scope: Scope = None,
) -> dict:
    """The faces on both sides of an edge (normally two), with face#N tokens.

    A face counts when it passes through the edge's mid point, so faces touching only at an end of the edge are left
    out (catia_adjacent_faces on a face includes those). Use it for "the two surfaces along the guide I picked",
    then catia_surface_curvature to tell the panel from the hem. Temporary elements are removed.
    """
    from .frame import _scratch
    from .gsd import catia_gsd_point_on_curve

    doc, part = s.part_doc()
    spa = s.spa(doc)
    tol = s.cfg.topo_tolerance
    suffix = f"@{scope}" if scope else ""
    out = []
    with _scratch(s) as tmp:
        mid = catia_gsd_point_on_curve(s, edge, 0.5, name="EdgeMid", geo_set=tmp)["name"]
        mid_m = spa.GetMeasurable(refs.resolve(s, doc, part, mid))
        for i, r in enumerate(refs.topology(s, doc, part, "face", scope, unique=True), start=1):
            try:
                if float(mid_m.GetMinimumDistance(r)) > tol:
                    continue
                out.append({"index": f"face#{i}{suffix}", **_measure_all(s, spa.GetMeasurable(r))})
            except Exception:  # noqa: BLE001 - unmeasurable sliver
                continue
    result: dict[str, Any] = {"edge": edge, "count": len(out), "faces": out}
    if len(out) != 2:
        result["warning"] = "Expected 2 faces along the edge: is the edge on this body (scope)?"
    return result


@tool("measure", tier="read")
def catia_adjacent_faces(
    s: Session,
    face: Annotated[str, Field(description="The face, e.g. a selected face name from catia_get_selection or face#N.")],
    scope: Scope = None,
    direction: Annotated[
        Optional[list[float]],
        Field(
            min_length=3,
            max_length=3,
            description="Keep only neighbours lying that way from the face, e.g. [0, 0, 1] for the ones above; "
            "the best aligned comes first.",
        ),
    ] = None,
    select: Annotated[bool, Field(description="Select the result in CATIA so the user sees it highlighted.")] = False,
) -> dict:
    """Faces of the same body that touch a face (share an edge or a corner), with face#N tokens.

    With direction, only the neighbours on that side (centre-to-centre within 60 degrees), best aligned first:
    "the face to the left of the one I picked". With select=true they are highlighted in CATIA for the user to check.

    Use it to find the faces connected to a face the user picked, e.g. to extract or join a continuous region.
    Each result has 'index' (face#N@scope, usable as a reference), 'area_mm2' and 'center_of_gravity'.
    Slow on large bodies (one distance per face). For tangent-continuous neighbours, catia_gsd_extract with
    propagation 'tangent' is the direct CATIA way.
    """
    doc, part = s.part_doc()
    src = refs.resolve(s, doc, part, face)
    spa = s.spa(doc)
    src_m = spa.GetMeasurable(src)
    own = refs._geom_signature(s, doc, "face", src, spa)
    tol = s.cfg.topo_tolerance
    suffix = f"@{scope}" if scope else ""
    out = []
    found = []
    for i, r in enumerate(refs.topology(s, doc, part, "face", scope, unique=True), start=1):
        try:
            if float(src_m.GetMinimumDistance(r)) > tol:
                continue
            m = spa.GetMeasurable(r)
            if unwrap(r) is unwrap(src) or (own is not None and refs._geom_signature(s, doc, "face", r, spa) == own):
                continue  # the face itself
            out.append({"index": f"face#{i}{suffix}", **_measure_all(s, m)})
            found.append(r)
        except Exception:  # noqa: BLE001 - unmeasurable sliver
            continue
    if direction is not None:
        n = math.sqrt(sum(x * x for x in direction))
        if n < 1e-12:
            raise FeatureError("direction must not be the zero vector.")
        d = [x / n for x in direction]
        c0 = _measure_all(s, src_m).get("center_of_gravity")
        scored = []
        for item, r in zip(out, found, strict=True):
            c = item.get("center_of_gravity")
            if not c0 or not c:
                continue
            v = [b - a for a, b in zip(c0, c, strict=True)]
            length = math.sqrt(sum(x * x for x in v)) or 1.0
            cos = sum(a * b for a, b in zip(v, d, strict=True)) / length
            if cos >= 0.5:
                scored.append((cos, {**item, "alignment": round(cos, 3)}, r))
        scored.sort(key=lambda x: -x[0])
        out, found = [x[1] for x in scored], [x[2] for x in scored]
    if select and found:
        sel = doc.Selection
        sel.Clear()
        for r in found:
            sel.Add(r)
    return {"face": face, "count": len(out), "faces": out, "selected": bool(select and found)}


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


# ------------------------------------------------------------------ design analysis
# feature type (CATIA TypeName, matched by prefix) -> what to read from it: result key -> attribute path
_FEATURE_PARAMS: dict[str, dict[str, str]] = {
    "Pad": {
        "sketch": "Sketch.Name",
        "length_mm": "FirstLimit.Dimension.Value",
        "second_length_mm": "SecondLimit.Dimension.Value",
        "limit_mode": "FirstLimit.LimitMode",
        "symmetric": "IsSymmetric",
    },
    "Pocket": {
        "sketch": "Sketch.Name",
        "depth_mm": "FirstLimit.Dimension.Value",
        "second_depth_mm": "SecondLimit.Dimension.Value",
        "limit_mode": "FirstLimit.LimitMode",
        "symmetric": "IsSymmetric",
    },
    "Hole": {
        "sketch": "Sketch.Name",
        "diameter_mm": "Diameter.Value",
        "depth_mm": "BottomLimit.Dimension.Value",
        "hole_type": "Type",
        "threaded": "ThreadingMode",
    },
    "Shaft": {"sketch": "Sketch.Name", "angle_deg": "FirstAngle.Value", "second_angle_deg": "SecondAngle.Value"},
    "Groove": {"sketch": "Sketch.Name", "angle_deg": "FirstAngle.Value", "second_angle_deg": "SecondAngle.Value"},
    "ConstRadEdgeFillet": {"radius_mm": "Radius.Value"},
    "EdgeFillet": {"radius_mm": "Radius.Value"},
    "Chamfer": {"length_mm": "Length1.Value", "angle_deg": "Angle.Value"},
    "Shell": {"inside_mm": "InternalThickness.Value", "outside_mm": "ExternalThickness.Value"},
    "Thickness": {"offset_mm": "Offset.Value"},
    "RectPattern": {
        "count_1": "FirstDirectionRepartition.InstancesCount.Value",
        "spacing_1_mm": "FirstDirectionRepartition.Spacing.Value",
        "count_2": "SecondDirectionRepartition.InstancesCount.Value",
        "spacing_2_mm": "SecondDirectionRepartition.Spacing.Value",
    },
    "CircPattern": {
        "count": "AngularRepartition.InstancesCount.Value",
        "angle_step_deg": "AngularRepartition.AngularSpacing.Value",
    },
    "Add": {"body": "Body.Name"},
    "Remove": {"body": "Body.Name"},
    "Assemble": {"body": "Body.Name"},
    "Intersect": {"body": "Body.Name"},
}


# Inputs of each kind of element, by Automation property: what it was built from (the order the elements can be
# created in follows these references). Types not listed are tried with the generic names.
_INPUTS: dict[str, tuple[str, ...]] = {
    "Pad": ("FirstLimit.LimitingElement", "SecondLimit.LimitingElement"),
    "Pocket": ("FirstLimit.LimitingElement", "SecondLimit.LimitingElement"),
    "RectPattern": ("ItemToCopy",),
    "CircPattern": ("ItemToCopy",),
    "HybridShapePointCoord": ("RefPoint", "RefAxisSystem"),
    "HybridShapePointOnCurve": ("Curve", "Point"),
    "HybridShapePointOnPlane": ("Plane", "Point"),
    "HybridShapePointOnSurface": ("Surface", "Point", "Direction"),
    "HybridShapePointCenter": ("Element",),
    "HybridShapePointBetween": ("FirstPoint", "SecondPoint"),
    "HybridShapeLinePtPt": ("PtOrigin", "PtExtremity", "Support"),
    "HybridShapeLinePtDir": ("FirstElem", "Dir", "Support"),
    "HybridShapeLineAngle": ("Curve", "Surface", "Point"),
    "HybridShapeLineNormal": ("Surface", "Point"),
    "HybridShapePlaneOffsetPt": ("Plane", "Point"),
    "HybridShapePlaneOffset": ("Plane",),
    "HybridShapePlane3Points": ("First", "Second", "Third"),
    "HybridShapePlane2Lines": ("First", "Second"),
    "HybridShapePlaneAngle": ("Plane", "RevolAxis"),
    "HybridShapePlaneNormal": ("Curve", "Point"),
    "HybridShapeCircleCtrRad": ("Center", "Support"),
    "HybridShapeExtrude": ("ExtrudedObject", "Direction"),
    "HybridShapeRevol": ("FirstElem", "Axis"),
    "HybridShapeOffset": ("Surface",),
    "HybridShapeSplit": ("ElemToCut", "CuttingElem"),
    "HybridShapeTrim": ("FirstElem", "SecondElem"),
    "HybridShapeProject": ("ElemToProject", "Support"),
    "HybridShapeIntersection": ("FirstElem", "SecondElem"),
    "HybridShapeTranslate": ("ElemToTranslate", "Direction"),
    "HybridShapeRotate": ("ElemToRotate", "Axis"),
    "HybridShapeSymmetry": ("ElemToSymmetry", "Reference"),
}
_GENERIC_INPUTS = ("FirstElem", "SecondElem", "Support", "Curve", "Point", "Plane", "Surface", "Axis")


def _ref_name(v: Any) -> str | None:
    """Name of the element a reference points to (``Part1\\Point.1`` -> ``Point.1``; sub-elements keep their text)."""
    if v is None:
        return None
    dn = safe_get(v, "DisplayName")
    if dn is None:  # a direction made from an element
        dn = safe_get(safe_get(v, "RefElement"), "DisplayName")
    if dn is None:
        return None
    dn = str(dn)
    return (dn if "(" in dn else dn.replace("/", "\\").split("\\")[-1])[:160] or None


def _uses(sh: Any, kind: str) -> list[dict[str, str]]:
    names = next((v for k, v in _INPUTS.items() if kind.startswith(k)), None)
    if names is None:
        names = _GENERIC_INPUTS if kind.startswith("HybridShape") else ()
    out = []
    for attr in names:
        ref = _ref_name(_path(sh, attr))
        if ref:
            out.append({"role": attr.split(".")[0], "element": ref})
    return out


def _creation_order(nodes: list[str], deps: dict[str, list[str]]) -> list[str]:
    """Tree order, but every element after the elements it uses (they must exist first)."""
    order: list[str] = []
    state: dict[str, int] = {}

    def visit(n: str) -> None:
        if state.get(n):
            return  # done, or a cycle (keep tree order)
        state[n] = 1
        for d in deps.get(n, []):
            if d in deps or d in nodes:
                visit(d)
        state[n] = 2
        order.append(n)

    for n in nodes:
        visit(n)
    return order


def _formulas(part: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    rels = safe_get(part, "Relations")
    if rels is None:
        return out
    for rel in iter_collection(rels):
        r: dict[str, Any] = {"name": str(safe_get(rel, "Name", "")), "type": type_name(rel)}
        expr = safe_get(rel, "Value")
        if expr is not None:
            r["expression"] = str(expr)[:500]
        for key, count, get in (
            ("inputs", "NbInParameters", "GetInParameter"),
            ("outputs", "NbOutParameters", "GetOutParameter"),
        ):
            n = _try(lambda rel=rel, count=count: int(getattr(rel, count)))
            if n:
                r[key] = [
                    str(_try(lambda i=i, rel=rel, get=get: getattr(rel, get)(i).Name) or "") for i in range(1, n + 1)
                ]
        out.append(r)
    return out


def _path(obj: Any, path: str) -> Any:
    for name in path.split("."):
        obj = safe_get(obj, name)
        if obj is None:
            return None
    return obj


def _plain(v: Any) -> Any:
    if isinstance(v, bool | int | str):
        return v
    try:
        return round(float(v), 6)
    except (TypeError, ValueError):
        return str(v)


def _feature(sh: Any) -> dict[str, Any]:
    kind = type_name(sh)
    out: dict[str, Any] = {"name": str(safe_get(sh, "Name", "")), "type": kind}
    spec = next((p for k, p in _FEATURE_PARAMS.items() if kind.startswith(k)), {})
    for key, path in spec.items():
        v = _path(sh, path)
        if v is not None:
            out[key] = _plain(v)
    uses = _uses(sh, kind)
    if uses:
        out["uses"] = uses
    return out


def _unit(v: Any) -> list[float] | None:
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v] if n > 1e-12 else None


def _cross(u: Any, v: Any) -> list[float]:
    return [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]


def _plane_of(data: Any) -> dict | None:
    """origin + two in-plane directions (9 numbers) -> origin and unit normal."""
    n = _unit(_cross(data[3:6], data[6:9]))
    return {"origin": [float(x) for x in data[0:3]], "normal": n} if n else None


def _same_plane(a: dict, b: dict) -> bool:
    dot = sum(x * y for x, y in zip(a["normal"], b["normal"], strict=True))
    gap = sum((x - y) * n for x, y, n in zip(a["origin"], b["origin"], b["normal"], strict=True))
    return abs(abs(dot) - 1.0) < 1e-6 and abs(gap) < 1e-3


def _reference_planes(s: Session, doc: Any, part: Any) -> list[tuple[str, dict]]:
    """Origin planes plus plane elements of the geometrical sets, as geometry for matching sketch supports."""
    out: list[tuple[str, dict]] = []
    origin = safe_get(part, "OriginElements")
    for attr, normal in (("PlaneXY", (0, 0, 1)), ("PlaneYZ", (1, 0, 0)), ("PlaneZX", (0, 1, 0))):
        name = _path(origin, f"{attr}.Name") if origin is not None else None
        out.append((str(name or attr[-2:].lower() + " plane"), {"origin": [0.0, 0.0, 0.0], "normal": list(normal)}))
    spa = _try(lambda: s.spa(doc))
    if spa is None:
        return out
    for hb in iter_collection(part.HybridBodies):
        for sh in list(iter_collection(hb.HybridShapes))[:200]:
            if "Plane" not in type_name(sh):
                continue
            data = _try(lambda sh=sh: s.vbs_array(spa.GetMeasurable(s.ref(part, sh)), "GetPlane", 9))
            plane = _plane_of(data) if data else None
            if plane:
                out.append((str(sh.Name), plane))
    return out


def _sketch_plane(s: Session, sk: Any, planes: list[tuple[str, dict]]) -> dict:
    """Where a sketch lies, from its absolute axis (origin, H, V); support = the plane element with that geometry."""
    data = _try(lambda: s.vbs_array(sk, "GetAbsoluteAxisData", 9))
    plane = _plane_of(data) if data else None
    if not plane:
        return {}
    out: dict[str, Any] = {"plane": _round({**plane, "h": list(data[3:6]), "v": list(data[6:9])})}
    out["support"] = next((name for name, p in planes if _same_plane(plane, p)), None)
    return out


@tool("measure", tier="read")
def catia_analyze_part(
    s: Session,
    max_features: Annotated[int, Field(ge=1, le=2000, description="Stop listing features after this many.")] = 300,
) -> dict:
    """Analyse the design of the active part in one call, for understanding how it was built (nothing is changed).

    Returns per body the features in tree order with their key values (pad length, pocket depth, hole diameter and
    depth, fillet radius, chamfer, shell thickness, pattern counts and spacing, the sketch each profile feature uses,
    the body of each boolean), each sketch with its geometry / constraint counts, the geometrical sets and their
    elements, user parameters, the number of relations, the main body's volume / area / centre of gravity, its
    bounding box, and feature counts by type. Combine with catia_get_selection(details=true) for the faces, edges
    and points the user picked, and catia_screenshot to see the shape.

    Relationships: ``uses`` on features and geometrical-set elements names the elements each one was built from
    (points of a line, plane of an offset, sketch of a pad, limit of an up-to pad, source of a pattern); ``formulas``
    lists the relations with their expression and parameters; ``dependencies`` collects all of them and
    ``creation_order`` is the tree order with every element after the elements it uses.

    Each sketch has ``plane`` (origin, normal, H and V directions of its absolute axis, part coordinates) and
    ``support``: the origin plane or plane element with the same geometry, or null when none matches (then the
    sketch most likely sits on a face of the solid; use ``plane`` to find it).
    """
    doc, part = s.part_doc()
    left = max_features
    skipped = 0  # features not listed (beyond max_features)
    counts: dict[str, int] = {}
    bodies = []
    planes = _reference_planes(s, doc, part)
    for body in iter_collection(part.Bodies):
        b: dict[str, Any] = {"name": str(body.Name), "features": [], "sketches": []}
        for sk in iter_collection(body.Sketches):
            b["sketches"].append(
                {
                    "name": str(safe_get(sk, "Name", "")),
                    "geometry": _plain(_path(sk, "GeometricElements.Count")),
                    "constraints": _plain(_path(sk, "Constraints.Count")),
                    **_sketch_plane(s, sk, planes),
                }
            )
        for sh in iter_collection(body.Shapes):
            f = _feature(sh)
            counts[f["type"]] = counts.get(f["type"], 0) + 1
            if left > 0:
                b["features"].append(f)
                left -= 1
            else:
                skipped += 1
        bodies.append(b)
    sets = []
    for hb in iter_collection(part.HybridBodies):
        if str(hb.Name) == TMP_SET_NAME:
            continue
        elements = []
        for i, sh in enumerate(iter_collection(hb.HybridShapes)):
            e: dict[str, Any] = {"name": str(sh.Name), "type": type_name(sh)}
            if i < 200:
                uses = _uses(sh, e["type"])
                if uses:
                    e["uses"] = uses
            elements.append(e)
        sets.append({"name": str(hb.Name), "elements": elements[:200], "total": len(elements)})
    params = []
    for p in iter_collection(part.Parameters):
        name = str(p.Name)
        if name.replace("/", "\\").count("\\") <= 1:
            value = _try(lambda p=p: p.ValueAsString()) or _plain(safe_get(p, "Value"))
            params.append({"name": name, "value": str(value)})
    tree: list[str] = []
    deps: dict[str, list[str]] = {}
    for b in bodies:
        tree += [sk["name"] for sk in b["sketches"]]
        for sk in b["sketches"]:
            if sk.get("support"):
                deps[sk["name"]] = [sk["support"]]
    for item in [f for b in bodies for f in b["features"]] + [e for st in sets for e in st["elements"]]:
        tree.append(item["name"])
        used = [u["element"] for u in item.get("uses", [])]
        used += [item[k] for k in ("sketch", "body") if isinstance(item.get(k), str)]
        if used:
            deps[item["name"]] = used
    formulas = _formulas(part)
    for f in formulas:
        for o in f.get("outputs", []):
            deps.setdefault(o, []).extend(f.get("inputs", []))
    out: dict[str, Any] = {
        "document": str(doc.Name),
        "part": str(part.Name),
        "main_body": str(part.MainBody.Name),
        "bodies": bodies,
        "geometrical_sets": sets,
        "user_parameters": params[:200],
        "relations": len(formulas),
        "formulas": formulas[:200],
        "dependencies": [{"element": k, "uses": v} for k, v in deps.items()][:500],
        "creation_order": _creation_order(tree, deps)[:500],
        "feature_counts": counts,
    }
    if skipped:
        out["truncated"] = f"{skipped} more features not listed (max_features={max_features}); raise max_features"
    main = _try(lambda: _measure_all(s, s.spa(doc).GetMeasurable(s.ref(part, part.MainBody))))
    if main:
        out["main_body_measure"] = main
    box = _try(lambda: catia_bounding_box(s, str(part.MainBody.Name)))
    if box:
        out["bounding_box"] = {k: box[k] for k in ("min", "max", "size")}
    return out
