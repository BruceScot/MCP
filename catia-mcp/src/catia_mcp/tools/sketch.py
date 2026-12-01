"""Sketcher: create sketches and draw connected profiles in one call.

Profiles are drawn with *shared end points*: consecutive lines/arcs whose ends
coincide (within 1e-6 mm) are attached to the same Point2D, so CATIA sees a
topologically closed contour instead of segments that merely touch.
"""

from __future__ import annotations

import math
from typing import Annotated, Any, Literal, Optional, Union

from pydantic import BaseModel, Field

from ..core import refs
from ..core.features import FeatureBuilder
from ..core.session import Session
from ..registry import tool
from ._types import NewName


class _El(BaseModel):
    construction: bool = Field(False, description="Construction geometry (not part of the profile).")


class LineEl(_El):
    type: Literal["line"]
    x1: float
    y1: float
    x2: float
    y2: float


class CircleEl(_El):
    type: Literal["circle"]
    cx: float
    cy: float
    r: float = Field(gt=0)


class ArcEl(_El):
    type: Literal["arc"]
    cx: float
    cy: float
    r: float = Field(gt=0)
    start_angle: float = Field(description="Degrees, counter-clockwise from +H.")
    end_angle: float = Field(description="Degrees, counter-clockwise from +H.")


class RectangleEl(_El):
    type: Literal["rectangle"]
    x: float = Field(description="Corner H coordinate, or centre if centered=true.")
    y: float = Field(description="Corner V coordinate, or centre if centered=true.")
    width: float = Field(gt=0)
    height: float = Field(gt=0)
    centered: bool = False


class PolylineEl(_El):
    type: Literal["polyline"]
    points: list[Annotated[list[float], Field(min_length=2, max_length=2)]] = Field(min_length=2)
    closed: bool = True


class PointEl(_El):
    type: Literal["point"]
    x: float
    y: float


Element = Annotated[Union[LineEl, CircleEl, ArcEl, RectangleEl, PolylineEl, PointEl], Field(discriminator="type")]
Elements = Annotated[
    list[Element],
    Field(
        description="Geometry in sketch coordinates (mm, local H/V axes). Types: line, circle, arc, "
        "rectangle, polyline (closed by default), point."
    ),
]


class _Drawer:
    def __init__(self, f2d: Any):
        self.f2d = f2d
        self.points: dict[tuple[float, float], Any] = {}
        self.count = 0

    def _pt(self, x: float, y: float) -> Any:
        key = (round(x, 6), round(y, 6))
        p = self.points.get(key)
        if p is None:
            p = self.f2d.CreatePoint(x, y)
            self.points[key] = p
        return p

    def _finish(self, geom: Any, construction: bool) -> None:
        if construction:
            geom.Construction = True
        self.count += 1

    def line(self, x1: float, y1: float, x2: float, y2: float, construction: bool = False) -> None:
        if math.isclose(x1, x2, abs_tol=1e-9) and math.isclose(y1, y2, abs_tol=1e-9):
            raise ValueError(f"degenerate line at ({x1}, {y1})")
        ln = self.f2d.CreateLine(x1, y1, x2, y2)
        ln.StartPoint = self._pt(x1, y1)
        ln.EndPoint = self._pt(x2, y2)
        self._finish(ln, construction)

    def draw(self, el: Any) -> None:
        c = el.construction
        if isinstance(el, LineEl):
            self.line(el.x1, el.y1, el.x2, el.y2, c)
        elif isinstance(el, CircleEl):
            self._finish(self.f2d.CreateClosedCircle(el.cx, el.cy, el.r), c)
        elif isinstance(el, ArcEl):
            a0, a1 = math.radians(el.start_angle), math.radians(el.end_angle)
            if math.isclose(a0 % (2 * math.pi), a1 % (2 * math.pi), abs_tol=1e-9):
                raise ValueError("arc start_angle == end_angle; use a circle")
            arc = self.f2d.CreateCircle(el.cx, el.cy, el.r, a0, a1)
            arc.StartPoint = self._pt(el.cx + el.r * math.cos(a0), el.cy + el.r * math.sin(a0))
            arc.EndPoint = self._pt(el.cx + el.r * math.cos(a1), el.cy + el.r * math.sin(a1))
            self._finish(arc, c)
        elif isinstance(el, RectangleEl):
            x0 = el.x - el.width / 2 if el.centered else el.x
            y0 = el.y - el.height / 2 if el.centered else el.y
            pts = [(x0, y0), (x0 + el.width, y0), (x0 + el.width, y0 + el.height), (x0, y0 + el.height)]
            self._poly(pts, True, c)
        elif isinstance(el, PolylineEl):
            self._poly([(p[0], p[1]) for p in el.points], el.closed, c)
        elif isinstance(el, PointEl):
            self._finish(self.f2d.CreatePoint(el.x, el.y), c)

    def _poly(self, pts: list[tuple[float, float]], closed: bool, construction: bool) -> None:
        if closed and len(pts) < 3:
            raise ValueError("a closed polyline needs at least 3 points")
        if closed and pts[0] == pts[-1]:
            pts = pts[:-1]
        seq = pts + [pts[0]] if closed else pts
        for (x1, y1), (x2, y2) in zip(seq, seq[1:], strict=False):
            self.line(x1, y1, x2, y2, construction)


def _draw_elements(sketch: Any, elements: list[Any]) -> int:
    f2d = sketch.OpenEdition()
    try:
        d = _Drawer(f2d)
        for el in elements:
            d.draw(el)
        return d.count
    finally:
        sketch.CloseEdition()


@tool("sketch", tier="write")
def catia_create_sketch(
    s: Session,
    support: Annotated[
        str,
        Field(
            description="Sketch plane: 'xy'|'yz'|'zx', a plane name ('Plane.1') or a planar face token "
            "('face@X,Y,Z'). On faces CATIA chooses the local axes; prefer an offset plane for precise work."
        ),
    ] = "xy",
    elements: Optional[Elements] = None,
    name: NewName = None,
) -> dict:
    """Create a sketch in the in-work body, optionally drawing its geometry in the same call.

    Example elements: [{"type":"rectangle","x":0,"y":0,"width":80,"height":50,"centered":true},
    {"type":"circle","cx":0,"cy":0,"r":10}]
    """
    doc, part = s.part_doc()
    support_ref = refs.resolve(s, doc, part, support)
    body = s.work_body(part)
    with FeatureBuilder(s, doc, part, label="Sketch", name=name, solid=False) as fb:
        sk = fb.track(body.Sketches.Add(support_ref))
        n = _draw_elements(sk, elements or [])
        return fb.commit(support=support, elements_drawn=n, body=str(body.Name))


@tool("sketch", tier="write")
def catia_sketch_add(
    s: Session,
    sketch: Annotated[str, Field(description="Existing sketch name, e.g. 'Sketch.1'.")],
    elements: Elements,
) -> dict:
    """Add geometry to an existing sketch (opens and closes the sketch edition)."""
    doc, part = s.part_doc()
    sk = s.find(part, sketch)
    n = _draw_elements(sk, elements)
    part.UpdateObject(sk)
    return {"ok": True, "sketch": str(sk.Name), "elements_drawn": n}


@tool("sketch", tier="read")
def catia_sketch_info(s: Session, sketch: Annotated[str, Field(description="Sketch name.")]) -> dict:
    """List a sketch's geometry (name and type of each element)."""
    _, part = s.part_doc()
    sk = s.find(part, sketch)
    from ..core.session import iter_collection, type_name

    items = [{"name": str(g.Name), "type": type_name(g)} for g in iter_collection(sk.GeometricElements)]
    return {"sketch": str(sk.Name), "elements": items, "count": len(items)}
