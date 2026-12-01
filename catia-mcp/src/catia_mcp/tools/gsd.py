"""Generative Shape Design: wireframe and surfaces in geometrical sets."""

from __future__ import annotations

from typing import Annotated, Any, Optional, Union

from pydantic import Field

from ..core import refs
from ..core.errors import ValidationError_
from ..core.features import FeatureBuilder
from ..core.session import TMP_SET_NAME, Session, iter_collection, safe_get
from ..registry import tool
from ._types import Angle, NewName, Ref, RefList

GeoSet = Annotated[
    Optional[str],
    Field(description="Target geometrical set (created if missing). Default: the in-work set, else the first set."),
]


def _target_set(s: Session, part: Any, geo_set: str | None) -> Any:
    if geo_set:
        for hb in iter_collection(part.HybridBodies):
            if str(hb.Name) == geo_set:
                return hb
        hb = part.HybridBodies.Add()
        hb.Name = geo_set
        return hb
    in_work = safe_get(part, "InWorkObject")
    if in_work is not None and safe_get(in_work, "HybridShapes") is not None and safe_get(in_work, "Shapes") is None:
        return in_work
    for hb in iter_collection(part.HybridBodies):
        if str(hb.Name) != TMP_SET_NAME:
            return hb
    return part.HybridBodies.Add()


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
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Extruded surface from a profile along a direction (default: +Z)."""

    def make(d: Any, p: Any, f: Any) -> Any:
        dirn = _direction(s, d, p, f, direction if direction is not None else [0.0, 0.0, 1.0])
        return f.AddNewExtrude(refs.resolve(s, d, p, profile), length1, length2, dirn)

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


@tool("gsd", tier="write")
def catia_gsd_join(
    s: Session,
    elements: Annotated[RefList, Field(min_length=2, description="Curves or surfaces to join.")],
    name: NewName = None,
    geo_set: GeoSet = None,
) -> dict:
    """Join curves or surfaces into one element."""

    def make(d: Any, p: Any, f: Any) -> Any:
        r = refs.resolve_many(s, d, p, elements)
        j = f.AddNewJoin(r[0], r[1])
        for extra in r[2:]:
            j.AddElement(extra)
        return j

    return _build(s, "Join", name, geo_set, make, count=len(elements))


@tool("gsd", tier="write")
def catia_gsd_fill(
    s: Session,
    boundaries: Annotated[RefList, Field(description="Closed chain of boundary curves, in order.")],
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
def catia_new_geometrical_set(s: Session, name: Annotated[str, Field(min_length=1)]) -> dict:
    """Create a geometrical set and make it the in-work object."""
    _, part = s.part_doc()
    if s.name_taken(part, name):
        raise ValidationError_(f"{name!r} already exists.")
    hb = part.HybridBodies.Add()
    hb.Name = name
    part.InWorkObject = hb
    return {"ok": True, "name": str(hb.Name)}
