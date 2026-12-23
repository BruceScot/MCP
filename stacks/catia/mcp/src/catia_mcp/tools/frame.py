"""Checking fixture: the frame of lettering (solids) on a curved panel (tailgate).

The frame lies in the tangent plane of the panel at the letters' centre and is projected back onto the panel along
its normal there:

- centre c: the letters' centres of gravity (mean), projected onto the panel; n: the panel normal at c;
- frame direction u: the tangent of a reference curve of the panel (e.g. a character line running along Y) at the
  point nearest c, made perpendicular to n; v = n x u;
- extents: for each of +u, -u, +v, -v the furthest point of every letter, from the minimum distance between the
  letter and a plane far away along that direction (exact for whole solids, whatever element is the extreme:
  vertex, edge or face; nothing is sampled);
- the rectangle in the tangent plane is projected along n onto the panel: four curves, named by side.

The letters must be in the part being edited, with the panel (in an assembly: copy them in first with
catia_copy_to_component).
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any, Optional, Union

from pydantic import Field

from ..core import refs
from ..core.errors import FeatureError, ValidationError_
from ..core.session import TMP_SET_NAME, Session, iter_collection, safe_get
from ..core.sketcher import PolylineEl
from ..registry import tool
from ._types import Ref
from .gsd import (
    GeoSet,
    catia_gsd_intersection,
    catia_gsd_line,
    catia_gsd_line_pt_dir,
    catia_gsd_point,
    catia_gsd_project,
)
from .gsd_toolbars import (
    catia_gsd_extract,
    catia_gsd_line_normal,
    catia_gsd_line_tangent,
    catia_gsd_plane_equation,
)
from .sketch import catia_create_sketch, catia_sketch_add
from .support import _cross, _delete, _dist, _hide, _line_dir, _plane_normal, _unit, _xyz

CONSTRUCTION = "FrameConstruction"
_FAR = 5000.0  # mm beyond the centre: the measuring planes are outside any lettering

Solids = Annotated[
    list[Ref],
    Field(min_length=1, max_length=100, description="The letter solids (bodies), e.g. ['Letter_A', 'Letter_B']."),
]
Panel = Annotated[Ref, Field(description="The panel surface the letters sit on (tailgate outer surface).")]
Normal = Annotated[
    Optional[Union[Annotated[list[float], Field(min_length=3, max_length=3)], str]],
    Field(
        description="Direction normal to the letters (a line, a plane or [dx,dy,dz]). Given: the frame plane is "
        "built through the letters' centre normal to it first and the panel is not used for the frame."
    ),
]
Reference = Annotated[
    Union[Annotated[list[float], Field(min_length=3, max_length=3)], str],
    Field(
        description="Frame direction: a curve of the panel running along the letters (its tangent near the "
        "letters is used), a line, or a vector [dx,dy,dz]. Made perpendicular to the panel normal."
    ),
]

_log = logging.getLogger(__name__)


def _cog(s: Session, name: str) -> list[float]:
    doc, part = s.part_doc()
    return list(s.vbs_array(s.spa(doc).GetMeasurable(refs.resolve(s, doc, part, name)), "GetCOG", 3))


def _dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


@contextmanager
def _scratch(s: Session) -> Iterator[str]:
    """A geometrical set for temporary elements, removed afterwards (the in-work object is restored)."""
    doc, part = s.part_doc()
    in_work = safe_get(part, "InWorkObject")

    def clear() -> None:
        # listed first: deleting while walking the collection shifts the indexes
        for hb in [h for h in iter_collection(part.HybridBodies) if str(h.Name) == TMP_SET_NAME]:
            try:
                s.delete(doc, hb)
            except Exception:  # noqa: BLE001 - only scratch: hide it and free the name
                try:
                    s.hide(doc, hb)
                    hb.Name = f"{TMP_SET_NAME}old{len(list(iter_collection(part.HybridBodies)))}"
                except Exception:  # noqa: BLE001
                    pass

    depth = getattr(s, "_scratch_depth", 0)  # nested (letters extent inside a frame): only the outermost clears
    if depth == 0:
        clear()  # left over by an earlier call that could not clean up: its names would clash ('Curv1_Bnd')
    s._scratch_depth = depth + 1
    try:
        yield TMP_SET_NAME
    finally:
        s._scratch_depth = depth
        if depth == 0:
            clear()
        if in_work is not None:
            try:
                part.InWorkObject = in_work
            except Exception:  # noqa: BLE001
                pass


def _bodies(s: Session, solids: list[str]) -> list[str]:
    """A feature inside a body stands for its body (assistant log 12-20: projecting 'Solid.1' of Body.3 failed)."""
    _, part = s.part_doc()
    bodies = list(iter_collection(part.Bodies))
    names = {str(b.Name) for b in bodies}
    out = []
    for x in solids:
        owner = None
        if x not in names:
            owner = next((str(b.Name) for b in bodies for f in iter_collection(b.Shapes) if str(f.Name) == x), None)
        y = owner or x
        if y not in out:
            out.append(y)
    return out


def _direction(s: Session, normal: Any) -> list[float]:
    """A vector [dx,dy,dz], a line / curve (start to end) or a plane (its normal)."""
    if isinstance(normal, list):
        return _unit([float(x) for x in normal])
    try:
        return _line_dir(s, normal)
    except Exception:  # noqa: BLE001 - not a curve: a plane
        try:
            return _plane_normal(s, normal)
        except Exception as exc:  # noqa: BLE001
            raise FeatureError(
                f"No direction from {str(normal)[:60]}.", hint="Pick a line or a plane, or give [dx,dy,dz]."
            ) from exc


def _axes(
    s: Session, solids: list[str], panel: str, reference: Any, tag: str, geo_set: str, normal: Any = None
) -> dict[str, Any]:
    """Centre, normal n, frame directions u, v (unit vectors) and the construction names.

    Without 'normal': the letters' centre projected onto the panel and the panel normal there. With it (the
    direction normal to the letters, task 43/44), designer 12-23: that direction alone sets the plane's orientation
    (the panel normal is not used); the plane goes through the point where the line through the letters' centre
    along it meets the panel (through the letters' centre without a panel, or when the line misses it); the run
    is the reference's start and end projected onto that plane."""
    cogs = [_cog(s, x) for x in solids]
    c0 = [sum(p[i] for p in cogs) / len(cogs) for i in range(3)]
    raw = catia_gsd_point(s, *c0, name=f"{tag}_Cog", geo_set=geo_set)["name"]
    hit = None
    if normal is not None:
        n = _direction(s, normal)
        if panel:
            try:
                # infinite (task 51): a finite line can stop short of the panel
                line = catia_gsd_line_pt_dir(s, raw, n, 1000.0, 1000.0, name=f"{tag}_N", geo_set=geo_set, infinite=True)
                axis = line["name"]
                hit = catia_gsd_intersection(s, axis, panel, name=f"{tag}_Center", geo_set=geo_set)["name"]
            except Exception as exc:  # noqa: BLE001 - kept in the tree for the designer; the plane through the centre
                _log.info("the text normal does not meet the panel: %s", exc)
                hit = None
        on = _xyz(s, hit) if hit else c0
        plane = catia_gsd_plane_equation(s, *n, _dot(n, on), name=f"{tag}_Plane0", geo_set=geo_set)["name"]
        centre, normal_line = hit or raw, plane
    else:
        centre = catia_gsd_project(s, raw, panel, name=f"{tag}_Center", geo_set=geo_set)["name"]
        normal_line = catia_gsd_line_normal(s, panel, centre, 50.0, name=f"{tag}_N", geo_set=geo_set)["name"]
        n = _line_dir(s, normal_line)
    if isinstance(reference, list):
        t = [float(x) for x in reference]
    elif normal is not None:
        t = _run_on_plane(s, reference, n, c0 if hit is None else _xyz(s, hit), tag, geo_set)
    else:
        t = _run_direction(s, centre, reference, tag, geo_set)
    k = _dot(t, n)
    try:
        u = _unit([t[i] - k * n[i] for i in range(3)])
    except FeatureError as exc:
        raise FeatureError(
            "The reference direction is along the panel normal: choose a curve or line running along the letters."
        ) from exc
    c = c0 if normal is not None and hit is None else _xyz(s, centre)
    return {"centre": centre, "c": c, "n": n, "u": u, "v": _unit(_cross(n, u)), "normal_line": normal_line}


def _run_on_plane(s: Session, reference: str, n: list[float], on: list[float], tag: str, geo_set: str) -> list[float]:
    """Designer 12-23: the run's start and end projected onto the frame plane; the line between them is the long side
    (no projection onto the run itself, which failed when the run did not reach past the letters: task 64)."""
    try:
        doc, part = s.part_doc()
        p = list(s.vbs_array(s.spa(doc).GetMeasurable(refs.resolve(s, doc, part, reference)), "GetPointsOnCurve", 9))
    except Exception as exc:  # noqa: BLE001
        raise FeatureError(
            f"No start and end on the run reference {reference[:60]} ({exc}).",
            hint="Pick a curve or line along the letters, or give a vector [dx,dy,dz].",
        ) from exc
    ends = []
    for k, q in ((1, p[0:3]), (2, p[6:9])):
        d = _dot([q[i] - on[i] for i in range(3)], n)
        ends.append([q[i] - d * n[i] for i in range(3)])
        catia_gsd_point(s, *ends[-1], name=f"{tag}_Run{k}", geo_set=geo_set)  # process data, kept hidden
    t = [ends[1][i] - ends[0][i] for i in range(3)]
    if sum(x * x for x in t) ** 0.5 < 1e-6:
        raise FeatureError(
            "The run reference is along the text normal: choose a curve or line running along the letters."
        )
    return t


def _run_direction(s: Session, centre: str, reference: str, tag: str, geo_set: str) -> list[float]:
    """Direction of the run at the point of 'reference' nearest the centre. Task 40: an edge of the solid as the run
    did not take the projected point; then a curve extracted from it, then its start-to-end direction."""
    straight = _straight_dir(s, reference)
    if straight is not None:  # task 51: a straight run needs no projection (which failed on a solid's edge)
        return straight
    tried = []
    for how in ("edge", "extract"):
        curve = reference
        try:
            if how == "extract":
                curve = catia_gsd_extract(s, reference, name=f"{tag}_RefC", geo_set=geo_set)["name"]
            near = catia_gsd_project(s, centre, curve, name=f"{tag}_RefPt", geo_set=geo_set)["name"]
            tangent = catia_gsd_line_tangent(s, curve, near, 50.0, name=f"{tag}_RefT", geo_set=geo_set)["name"]
            return _line_dir(s, tangent)
        except Exception as exc:  # noqa: BLE001 - CATIA refuses this way: the next
            tried.append(f"{how}: {str(exc).splitlines()[0]}")
            for n in (f"{tag}_RefT", f"{tag}_RefPt"):
                try:
                    _delete(s, n)
                except Exception:  # noqa: BLE001 - not built
                    pass
    try:
        return _line_dir(s, reference)
    except Exception as exc:  # noqa: BLE001
        raise FeatureError(
            f"No direction from the run reference {reference[:60]} ({'; '.join(tried)}; {exc}).",
            hint="Pick a curve or line along the letters, or give a vector [dx,dy,dz].",
        ) from exc


def _straight_dir(s: Session, name: str) -> list[float] | None:
    """Start-to-end direction of a straight curve or edge (its middle point on the chord), else None."""
    try:
        doc, part = s.part_doc()
        p = list(s.vbs_array(s.spa(doc).GetMeasurable(refs.resolve(s, doc, part, name)), "GetPointsOnCurve", 9))
    except Exception:  # noqa: BLE001 - not a curve
        return None
    chord = [p[6 + i] - p[i] for i in range(3)]
    length = sum(x * x for x in chord) ** 0.5
    if length < 1e-6:
        return None
    t = [x / length for x in chord]
    rel = [p[3 + i] - p[i] for i in range(3)]
    k = _dot(rel, t)
    off = sum((rel[i] - k * t[i]) ** 2 for i in range(3)) ** 0.5
    return t if off <= 1e-3 * length else None


def _reach(s: Session, solids: list[str], c: list[float], d: list[float], geo_set: str, tag: str) -> float:
    """How far the letters reach from c along d (mm): far plane d.x = d.c + FAR, minus its distance to them."""
    plane = catia_gsd_plane_equation(s, *d, _dot(d, c) + _FAR, name=f"{tag}", geo_set=geo_set)["name"]
    try:
        return max(_FAR - _dist(s, plane, x) for x in solids)
    finally:
        _delete(s, plane)


def _extent(s: Session, solids: list[str], ax: dict[str, Any], tag: str) -> dict[str, float]:
    c, u, v = ax["c"], ax["u"], ax["v"]
    neg = [[-x for x in u], [-x for x in v]]
    with _scratch(s) as tmp:
        return {
            "u_min": -_reach(s, solids, c, neg[0], tmp, f"{tag}_Pu0"),
            "u_max": _reach(s, solids, c, u, tmp, f"{tag}_Pu1"),
            "v_min": -_reach(s, solids, c, neg[1], tmp, f"{tag}_Pv0"),
            "v_max": _reach(s, solids, c, v, tmp, f"{tag}_Pv1"),
        }


def _report(ax: dict[str, Any], ext: dict[str, float]) -> dict[str, Any]:
    r = lambda v: [round(x, 6) for x in v]  # noqa: E731
    return {
        "centre": r(ax["c"]),
        "normal": r(ax["n"]),
        "u": r(ax["u"]),
        "v": r(ax["v"]),
        "extent_mm": {k: round(x, 4) for k, x in ext.items()},
        "size_mm": [round(ext["u_max"] - ext["u_min"], 4), round(ext["v_max"] - ext["v_min"], 4)],
    }


@tool("measure", tier="read")
def catia_letters_extent(s: Session, solids: Solids, panel: Panel, reference: Reference, normal: Normal = None) -> dict:
    """Extent of lettering solids on a panel, in the panel's tangent plane at the letters' centre (read only).

    Returns the centre on the panel, the panel normal there, the frame directions u (along 'reference') and
    v = normal x u, and how far the letters reach from the centre along -u/+u/-v/+v ('extent_mm', exact for the
    whole solids) with the frame size. Temporary elements are removed. Build the frame with catia_projected_frame.
    """
    solids = _bodies(s, solids)
    with _scratch(s) as tmp:
        ax = _axes(s, solids, panel, reference, "LtrExt", tmp, normal)
        return {**_report(ax, _extent(s, solids, ax, "LtrExt")), "solids": solids}


@tool("gsd", tier="write")
def catia_projected_frame(
    s: Session,
    solids: Solids,
    panel: Panel,
    reference: Reference,
    margin: Annotated[float, Field(ge=0, description="Added on every side of the frame (mm).")] = 0.0,
    name: Annotated[str, Field(min_length=1, max_length=40, description="Prefix of the frame curves.")] = "Frame",
    normal: Normal = None,
    geo_set: GeoSet = None,
) -> dict:
    """Smallest frame around lettering solids on a panel (tailgate), projected onto the panel: four curves.

    The rectangle lies in the panel's tangent plane at the letters' centre, oriented along 'reference' (u) and
    normal x u (v), and holds the whole solids (+ margin); each side is projected onto the panel along the normal.
    Curves: <name>_U1 / <name>_U2 (along u, at the -v / +v side), <name>_V1 / <name>_V2 (along v, at the -u / +u
    side). Kept in 'FrameConstruction': <name>_Center, the normal line <name>_N and the axis lines <name>_U /
    <name>_V (use them as directions, e.g. catia_gsd_translate(element='Frame_V1', direction='Frame_U', distance=-5)).
    """
    g = CONSTRUCTION
    solids = _bodies(s, solids)
    _not_built(s, name, ["U1", "U2", "V1", "V2", "Cog"])
    ax = _axes(s, solids, panel, reference, name, g, normal)
    ext = _extent(s, solids, ax, name)
    c, u, v, n = ax["c"], ax["u"], ax["v"], ax["n"]
    lo_u, hi_u = ext["u_min"] - margin, ext["u_max"] + margin
    lo_v, hi_v = ext["v_min"] - margin, ext["v_max"] + margin

    def at(a: float, b: float) -> list[float]:
        return [c[i] + a * u[i] + b * v[i] for i in range(3)]

    def point(xyz: list[float], label: str) -> str:
        return catia_gsd_point(s, *xyz, name=f"{name}_{label}", geo_set=g)["name"]

    corners = {k: point(at(a, b), k) for k, (a, b) in
               {"P1": (lo_u, lo_v), "P2": (hi_u, lo_v), "P3": (hi_u, hi_v), "P4": (lo_u, hi_v)}.items()}  # fmt: skip
    axes = {
        "U": catia_gsd_line(s, point(at(0, 0), "O"), point(at(1, 0), "OU"), name=f"{name}_U", geo_set=g)["name"],
        "V": catia_gsd_line(s, f"{name}_O", point(at(0, 1), "OV"), name=f"{name}_V", geo_set=g)["name"],
    }
    sides = {"U1": ("P1", "P2"), "V2": ("P2", "P3"), "U2": ("P4", "P3"), "V1": ("P1", "P4")}
    curves = {}
    for side, (a, b) in sides.items():
        line = catia_gsd_line(s, corners[a], corners[b], name=f"{name}_{side}_Plane", geo_set=g)["name"]
        out = catia_gsd_project(s, line, panel, direction=n, name=f"{name}_{side}", geo_set=geo_set)
        curves[side] = out["name"]
    _hide(s, g)  # process data (centre, normal, corners, axis lines) stays, hidden
    return {
        "ok": True,
        "curves": curves,
        "geometrical_set": out.get("geometrical_set"),
        "construction": {"centre": ax["centre"], "normal": ax["normal_line"], "axes": axes, "corners": corners},
        "margin_mm": margin,
        **_report(ax, ext),
    }


def _not_built(s: Session, name: str, labels: list[str]) -> None:
    """Assistant log 12-20: the frame was built, the model called again and failed on 'Logo_Cog already exists'."""
    _, part = s.part_doc()
    have = {n for _, obj, _ in s.iter_part_objects(part) for n in [str(safe_get(obj, "Name", ""))]}
    clash = [f"{name}_{x}" for x in labels if f"{name}_{x}" in have]
    if clash:
        raise ValidationError_(
            f"A frame named '{name}' already exists ({', '.join(clash)}).",
            hint="It was built already: use it, or pass another name (e.g. 'Logo2').",
        )


def _keep_old_frame(s: Session, name: str) -> Optional[str]:
    """Designer 12-23: a rerun keeps the earlier frame, renamed <name>_Old<k>_... and hidden; nothing is deleted."""
    doc, part = s.part_doc()
    wanted = {f"{name}_{x}" for x in ("Sketch1", "Sketch2", "Sketch3", "Plane")}
    old = [o for _, o, _ in s.iter_part_objects(part) if str(safe_get(o, "Name", "")) in wanted]
    if not old:
        return None
    k = 1
    while s.name_taken(part, f"{name}_Old{k}_Sketch1") or s.name_taken(part, f"{name}_Old{k}_Plane"):
        k += 1
    prefix = f"{name}_Old{k}"
    for o in old:
        o.Name = prefix + str(o.Name)[len(name) :]
    s.hide(doc, old)
    return prefix


@tool("sketch", tier="write")
def catia_frame_sketch(
    s: Session,
    solids: Solids,
    panel: Panel,
    reference: Reference,
    margin: Annotated[float, Field(ge=0, description="Added on every side of the frame in sketch 1 (mm).")] = 0.0,
    offset: Annotated[
        float, Field(ge=0, description="Sketch 2 is sketch 1 enlarged by this on every side (mm); 0: no sketch 2.")
    ] = 5.0,
    offset2: Annotated[
        Optional[float],
        Field(ge=0, description="Sketch 3 is sketch 2 enlarged by this on every side (mm); null or 0: no sketch 3."),
    ] = None,
    name: Annotated[str, Field(min_length=1, max_length=40, description="Prefix: <name>_Sketch1/2/3.")] = (
        "FrameSketch"
    ),
    normal: Normal = None,
) -> dict:
    """The lettering frame as closed rectangles in sketches, in the plane (not projected onto the panel).

    Same frame as catia_projected_frame (panel tangent plane at the letters' centre, sides along 'reference' and
    normal x reference, holding the whole solids): sketch 1 <name>_Sketch1 is that frame (+ margin), sketch 2
    <name>_Sketch2 the same rectangle enlarged by 'offset' (default 5) on every side. If 'offset2' is given (> 0),
    sketch 3 <name>_Sketch3 is sketch 2 enlarged by 'offset2' more on every side; without it there is no sketch 3.
    All are in the in-work body, on one plane <name>_Plane through the centre normal to the panel (kept hidden in
    'FrameConstruction'). Returns the sketches, the plane, the size and the corners [x,y,z] of each; read back with
    catia_sketch_info. With 'normal' (the direction normal to the letters) the plane is built first, through the
    letters' centre normal to it, and the panel is not needed for the sketches (preferred: tasks 43/44).
    A frame already built under the same name is kept: renamed <name>_Old<k>_... and hidden ('kept_old').
    """
    g = CONSTRUCTION
    solids = _bodies(s, solids)
    kept_old = _keep_old_frame(s, name)
    if offset2 is not None and offset2 > 0 and offset <= 0:
        raise ValidationError_("offset2 needs sketch 2: offset must be greater than 0 when offset2 is given.")
    with _scratch(s) as tmp:
        ax = _axes(s, solids, panel, reference, f"{name}_A", tmp, normal)
        ext = _extent(s, solids, ax, name)
    c, u, v, n = ax["c"], ax["u"], ax["v"], ax["n"]
    plane = catia_gsd_plane_equation(s, *n, _dot(n, c), name=f"{name}_Plane", geo_set=g)["name"]
    _, part = s.part_doc()
    sketches = []
    margins = [margin]
    if offset > 0:
        margins.append(margin + offset)
        if offset2 is not None and offset2 > 0:
            margins.append(margin + offset + offset2)
    for k, m in enumerate(margins, start=1):
        lo_u, hi_u, lo_v, hi_v = ext["u_min"] - m, ext["u_max"] + m, ext["v_min"] - m, ext["v_max"] + m
        pts3 = [[c[i] + a * u[i] + b * v[i] for i in range(3)] for a, b in
                ((lo_u, lo_v), (hi_u, lo_v), (hi_u, hi_v), (lo_u, hi_v))]  # fmt: skip
        sk = catia_create_sketch(s, support=plane, name=f"{name}_Sketch{k}")["name"]
        a = list(s.vbs_array(s.find(part, sk), "GetAbsoluteAxisData", 9))
        pts = [[_dot(rel, a[3:6]), _dot(rel, a[6:9])] for rel in ([p[i] - a[i] for i in range(3)] for p in pts3)]
        catia_sketch_add(s, sk, elements=[PolylineEl(type="polyline", id="frame", points=pts, closed=True)])
        sketches.append({"sketch": sk, "margin_mm": m, "corners": [[round(x, 4) for x in p] for p in pts3]})
    _hide(s, g)
    return {
        "ok": True,
        **({"kept_old": kept_old} if kept_old else {}),
        "sketch": sketches[0]["sketch"],
        "sketches": sketches,
        "plane": plane,
        "margin_mm": margin,
        "offset_mm": offset,
        "offset2_mm": offset2,
        "corners": sketches[0]["corners"],
        **_report(ax, ext),
    }
