"""Sketcher engine: geometry with ids, geometric/dimensional constraints, DOF analysis.

Geometry
    Profiles are drawn with *shared end points*: consecutive lines/arcs whose
    ends coincide (within 1e-6 mm) are attached to the same Point2D, so CATIA
    sees a topologically closed contour (no coincidence constraint needed).
    Every element may carry an ``id``; the call returns, per id, the CATIA
    names of the element and of its parts (end points, sides, corners...).

Sketch element references (``SkRef``), used by constraints:
    H | V | O                 the sketch's absolute H axis, V axis, origin
    <id>                      an element drawn in the same call (line, circle, arc, point)
    <id>.<part>               a part of it: line .start/.end, circle .center,
                              arc .center/.start/.end, rectangle .bottom/.right/.top/.left
                              and corners .p1 (bottom-left) .p2 .p3 .p4 (counter-clockwise),
                              polyline .seg1.. and .p1..,
                              slot .side1/.side2 (lines), .arc1/.arc2, .c1/.c2 (arc centres)
    <CATIA name>              any element already in the sketch: 'Line.3', 'Point.7'
    <CATIA name>.start|.end|.center   end/centre point of such an element

Degrees of freedom
    CATIA V5 automation does not expose the sketch solver status, so the DOF
    is *estimated* from the geometry and the constraints (points 2, free lines 4,
    circles radius 1 + centre 2, arc end points 1 each; each constraint removes
    what its type removes for the element kinds involved). Redundant
    constraints are not detected by the count; CATIA reports them through the
    constraint status, which is returned as well. When the estimate cannot be
    computed reliably it is reported as unknown, never guessed.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal, Optional, Union

from pydantic import BaseModel, Field, field_validator

from . import enums
from .com import describe_exception
from .errors import FeatureError, ReferenceError_, ValidationError_
from .session import Session, iter_collection, safe_get, type_name

_ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


# ---------------------------------------------------------------- request models
class _El(BaseModel):
    id: Optional[str] = Field(
        None, description="Your identifier for this element, used by constraints in the same call (e.g. 'base')."
    )
    construction: bool = Field(False, description="Construction geometry (not part of the profile).")

    @field_validator("id")
    @classmethod
    def _check_id(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not _ID.match(v):
            raise ValueError("id must be letters, digits or '_' (no dots), starting with a letter")
        return v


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
    shape_constraints: bool = Field(
        True, description="Add horizontal (bottom/top) and vertical (left/right) constraints, like CATIA's tool."
    )


class PolylineEl(_El):
    type: Literal["polyline"]
    points: list[Annotated[list[float], Field(min_length=2, max_length=2)]] = Field(min_length=2)
    closed: bool = True


class SlotEl(_El):
    """Obround / elongated hole: two half circles joined by two tangent lines."""

    type: Literal["slot"]
    x1: float = Field(description="Centre of the first end arc (H).")
    y1: float = Field(description="Centre of the first end arc (V).")
    x2: float = Field(description="Centre of the second end arc (H).")
    y2: float = Field(description="Centre of the second end arc (V).")
    r: float = Field(gt=0, description="End radius (half the slot width).")
    shape_constraints: bool = Field(True, description="Add the four line/arc tangencies, like CATIA's tool.")


class PointEl(_El):
    type: Literal["point"]
    x: float
    y: float


class SplineEl(_El):
    """Spline through control points (in order)."""

    type: Literal["spline"]
    points: list[Annotated[list[float], Field(min_length=2, max_length=2)]] = Field(min_length=2)


Element = Annotated[
    Union[LineEl, CircleEl, ArcEl, RectangleEl, PolylineEl, SlotEl, PointEl, SplineEl], Field(discriminator="type")
]

CstType = Literal[
    "coincident",
    "horizontal",
    "vertical",
    "parallel",
    "perpendicular",
    "tangent",
    "concentric",
    "symmetric",
    "midpoint",
    "fix",
    "distance",
    "length",
    "radius",
    "diameter",
    "angle",
]


class Constraint(BaseModel):
    type: CstType
    elements: list[str] = Field(
        min_length=1,
        max_length=3,
        description="Sketch references: ids from this call ('base', 'base.start', 'rect.top', 'rect.p1'), "
        "existing CATIA names ('Line.3', 'Circle.2.center'), or 'H', 'V', 'O' (sketch axes / origin).",
    )
    value: Optional[float] = Field(
        None, description="distance/length/radius/diameter in mm, angle in degrees (dimensional types only)."
    )
    driven: bool = Field(False, description="Reference (driven) dimension: measured, does not drive geometry.")
    name: Optional[str] = Field(None, description="Constraint name, e.g. 'Width'. Its parameter can then be edited.")


# type -> (CATIA constraint type, allowed element counts, value required)
_CST_SPEC: dict[str, tuple[int, tuple[int, ...], bool]] = {
    "fix": (enums.CST_REFERENCE, (1,), False),
    "horizontal": (enums.CST_HORIZONTAL, (1,), False),
    "vertical": (enums.CST_VERTICAL, (1,), False),
    "length": (enums.CST_LENGTH, (1,), True),
    "radius": (enums.CST_RADIUS, (1,), True),
    "diameter": (enums.CST_RADIUS, (1,), True),
    "coincident": (enums.CST_ON, (2,), False),
    "concentric": (enums.CST_CONCENTRIC, (2,), False),
    "tangent": (enums.CST_TANGENT, (2,), False),
    "parallel": (enums.CST_PARALLEL, (2,), False),
    "perpendicular": (enums.CST_PERPENDICULAR, (2,), False),
    "midpoint": (enums.CST_MIDPOINT, (2,), False),
    "distance": (enums.CST_DISTANCE, (2,), True),
    "angle": (enums.CST_ANGLE, (2,), True),
    "symmetric": (enums.CST_SYMMETRY, (3,), False),
}
_POSITIVE = {"length", "radius", "diameter"}


def check_constraints(constraints: list[Constraint]) -> None:
    """Semantic validation, before CATIA is touched."""
    names: set[str] = set()
    for i, c in enumerate(constraints, start=1):
        _, counts, needs_value = _CST_SPEC[c.type]
        where = f"constraint {i} ({c.type})"
        if len(c.elements) not in counts:
            raise ValidationError_(f"{where} takes {counts[0]} element(s), got {len(c.elements)}.")
        if needs_value and c.value is None:
            raise ValidationError_(f"{where} needs a value.")
        if not needs_value and c.value is not None:
            raise ValidationError_(f"{where} is geometric and takes no value.")
        if c.type in _POSITIVE and c.value is not None and c.value <= 0:
            raise ValidationError_(f"{where}: value must be > 0.")
        if c.type == "distance" and c.value is not None and c.value < 0:
            raise ValidationError_(f"{where}: distance must be >= 0.")
        if c.driven and not needs_value:
            raise ValidationError_(f"{where}: only dimensional constraints can be driven.")
        if c.name:
            if c.name in names:
                raise ValidationError_(f"{where}: duplicate constraint name {c.name!r}.")
            names.add(c.name)


def check_elements(elements: list[Any]) -> None:
    ids = [e.id for e in elements if e.id]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        raise ValidationError_(f"Duplicate element ids: {sorted(dup)}.")
    for i in ids:
        if i.upper() in ("H", "V", "O"):
            raise ValidationError_(f"Element id {i!r} is reserved for the sketch axes.")
    for e in elements:
        if isinstance(e, SlotEl) and math.hypot(e.x2 - e.x1, e.y2 - e.y1) < 1e-9:
            raise ValidationError_("Slot arc centres coincide; use a circle.")


# ---------------------------------------------------------------- drawing
@dataclass
class Drawn:
    """What one call created: id -> {part: COM object} ('_' = the element itself)."""

    ids: dict[str, dict[str, Any]] = field(default_factory=dict)
    count: int = 0
    rectangles: list[dict[str, Any]] = field(default_factory=list)
    slots: list[dict[str, Any]] = field(default_factory=list)

    def names(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for ident, parts in self.ids.items():
            entry: dict[str, Any] = {}
            if "_" in parts:
                entry["name"] = str(parts["_"].Name)
            for key, obj in parts.items():
                if key != "_":
                    entry.setdefault("parts", {})[key] = str(obj.Name)
            out[ident] = entry
        return out


class Drawer:
    def __init__(self, f2d: Any):
        self.f2d = f2d
        self.points: dict[tuple[float, float], Any] = {}
        self.out = Drawn()
        self.created: list[Any] = []

    def _pt(self, x: float, y: float) -> Any:
        key = (round(x, 6), round(y, 6))
        p = self.points.get(key)
        if p is None:
            p = self.f2d.CreatePoint(x, y)
            self.points[key] = p
            self.created.append(p)
        return p

    def _finish(self, geom: Any, construction: bool) -> None:
        if not any(geom is c for c in self.created):
            self.created.append(geom)
        if construction:
            geom.Construction = True
        self.out.count += 1

    def _line(self, x1: float, y1: float, x2: float, y2: float, construction: bool) -> dict[str, Any]:
        if math.isclose(x1, x2, abs_tol=1e-9) and math.isclose(y1, y2, abs_tol=1e-9):
            raise ValidationError_(f"Degenerate line at ({x1}, {y1}).")
        ln = self.f2d.CreateLine(x1, y1, x2, y2)
        a, b = self._pt(x1, y1), self._pt(x2, y2)
        ln.StartPoint = a
        ln.EndPoint = b
        self._finish(ln, construction)
        return {"_": ln, "start": a, "end": b}

    def draw(self, el: Any) -> None:
        c = el.construction
        parts: dict[str, Any]
        if isinstance(el, LineEl):
            parts = self._line(el.x1, el.y1, el.x2, el.y2, c)
        elif isinstance(el, CircleEl):
            circ = self.f2d.CreateClosedCircle(el.cx, el.cy, el.r)
            center = self._pt(el.cx, el.cy)
            circ.CenterPoint = center
            self._finish(circ, c)
            parts = {"_": circ, "center": center}
        elif isinstance(el, ArcEl):
            parts = self._arc(el.cx, el.cy, el.r, math.radians(el.start_angle), math.radians(el.end_angle), c)
        elif isinstance(el, SlotEl):
            parts = self._slot(el)
        elif isinstance(el, RectangleEl):
            x0 = el.x - el.width / 2 if el.centered else el.x
            y0 = el.y - el.height / 2 if el.centered else el.y
            pts = [(x0, y0), (x0 + el.width, y0), (x0 + el.width, y0 + el.height), (x0, y0 + el.height)]
            segs = self._poly(pts, True, c)
            parts = {"bottom": segs[0]["_"], "right": segs[1]["_"], "top": segs[2]["_"], "left": segs[3]["_"]}
            for i, s in enumerate(segs, start=1):
                parts[f"p{i}"] = s["start"]
            if el.shape_constraints:
                self.out.rectangles.append(parts)
        elif isinstance(el, PolylineEl):
            segs = self._poly([(p[0], p[1]) for p in el.points], el.closed, c)
            parts = {}
            for i, s in enumerate(segs, start=1):
                parts[f"seg{i}"] = s["_"]
                parts[f"p{i}"] = s["start"]
            if not el.closed:
                parts[f"p{len(segs) + 1}"] = segs[-1]["end"]
        elif isinstance(el, PointEl):
            p = self.f2d.CreatePoint(el.x, el.y)
            self._finish(p, c)
            parts = {"_": p}
        elif isinstance(el, SplineEl):
            ctl = [self.f2d.CreateControlPoint(x, y) for x, y in el.points]
            sp = self.f2d.CreateSpline(ctl)
            self._finish(sp, c)
            parts = {"_": sp}
        else:  # pragma: no cover - guarded by the discriminated union
            raise ValidationError_(f"Unknown element {el!r}")
        if el.id:
            self.out.ids[el.id] = parts

    def _arc(self, cx: float, cy: float, r: float, a0: float, a1: float, construction: bool) -> dict[str, Any]:
        """Counter-clockwise arc from angle a0 to a1 (radians), end points shared with touching elements."""
        if math.isclose(a0 % (2 * math.pi), a1 % (2 * math.pi), abs_tol=1e-9):
            raise ValidationError_("Arc start_angle == end_angle; use a circle.")
        arc = self.f2d.CreateCircle(cx, cy, r, a0, a1)
        center = self._pt(cx, cy)
        start = self._pt(cx + r * math.cos(a0), cy + r * math.sin(a0))
        end = self._pt(cx + r * math.cos(a1), cy + r * math.sin(a1))
        arc.CenterPoint = center
        arc.StartPoint = start
        arc.EndPoint = end
        self._finish(arc, construction)
        return {"_": arc, "center": center, "start": start, "end": end}

    def _slot(self, el: SlotEl) -> dict[str, Any]:
        u = math.atan2(el.y2 - el.y1, el.x2 - el.x1)  # slot axis; side1 is on its left (+90 deg), side2 on its right
        nx, ny = -math.sin(u) * el.r, math.cos(u) * el.r
        c = el.construction
        side1 = self._line(el.x1 + nx, el.y1 + ny, el.x2 + nx, el.y2 + ny, c)
        arc2 = self._arc(el.x2, el.y2, el.r, u - math.pi / 2, u + math.pi / 2, c)  # outer half at the second end
        side2 = self._line(el.x2 - nx, el.y2 - ny, el.x1 - nx, el.y1 - ny, c)
        arc1 = self._arc(el.x1, el.y1, el.r, u + math.pi / 2, u + 3 * math.pi / 2, c)
        parts = {"side1": side1["_"], "side2": side2["_"], "arc1": arc1["_"], "arc2": arc2["_"]}
        parts |= {"c1": arc1["center"], "c2": arc2["center"]}
        if el.shape_constraints:
            self.out.slots.append(parts)
        return parts

    def _poly(self, pts: list[tuple[float, float]], closed: bool, construction: bool) -> list[dict[str, Any]]:
        if closed and len(pts) < 3:
            raise ValidationError_("A closed polyline needs at least 3 points.")
        if closed and pts[0] == pts[-1]:
            pts = pts[:-1]
        seq = pts + [pts[0]] if closed else pts
        return [self._line(x1, y1, x2, y2, construction) for (x1, y1), (x2, y2) in zip(seq, seq[1:], strict=False)]


# ---------------------------------------------------------------- element references
_SUB_ATTR = {"start": "StartPoint", "end": "EndPoint", "center": "CenterPoint"}


def resolve_element(sk: Any, drawn: Drawn | None, token: str) -> Any:
    t = token.strip()
    up = t.upper()
    axis = sk.AbsoluteAxis
    if up == "H":
        return axis.HorizontalReference
    if up == "V":
        return axis.VerticalReference
    if up in ("O", "ORIGIN"):
        return axis.Origin
    ids = drawn.ids if drawn else {}
    if t in ids:
        if "_" not in ids[t]:
            raise ReferenceError_(f"{t!r} is a compound element; name a part of it.", hint=f"Parts: {sorted(ids[t])}")
        return ids[t]["_"]
    if "." in t:
        base, sub = t.rsplit(".", 1)
        if base in ids:
            if sub not in ids[base]:
                raise ReferenceError_(
                    f"{base!r} has no part {sub!r}.", hint=f"Parts: {sorted(k for k in ids[base] if k != '_')}"
                )
            return ids[base][sub]
    geo = sk.GeometricElements
    try:
        return geo.Item(t)
    except Exception:  # noqa: BLE001 - maybe Name.start / Name.center
        pass
    if "." in t:
        base, sub = t.rsplit(".", 1)
        if sub in _SUB_ATTR:
            try:
                owner = geo.Item(base)
            except Exception as exc:  # noqa: BLE001
                raise ReferenceError_(f"No sketch element {base!r} in {sk.Name}.") from exc
            pt = safe_get(owner, _SUB_ATTR[sub])
            if pt is None:
                raise ReferenceError_(f"{base!r} has no {sub} point.")
            return pt
    raise ReferenceError_(
        f"No sketch element {t!r} in {sk.Name}.",
        hint="Use an id from this call, a CATIA name from catia_sketch_info, or H / V / O.",
    )


# ---------------------------------------------------------------- constraints
def add_constraints(s: Session, part: Any, sk: Any, constraints: list[Constraint], drawn: Drawn | None) -> list[Any]:
    """Create constraints (sketch must be in edition). All-or-nothing: on error the
    constraints created by this call are removed and a FeatureError names the culprit."""
    coll = sk.Constraints
    created: list[Any] = []
    for i, c in enumerate(constraints, start=1):
        ctype, _, _ = _CST_SPEC[c.type]
        try:
            objs = [resolve_element(sk, drawn, e) for e in c.elements]
            refs = [part.CreateReferenceFromObject(o) for o in objs]
            if len(refs) == 1:
                k = coll.AddMonoEltCst(ctype, refs[0])
            elif len(refs) == 2:
                k = coll.AddBiEltCst(ctype, refs[0], refs[1])
            else:
                k = coll.AddTriEltCst(ctype, refs[0], refs[1], refs[2])
            created.append(k)
            if c.value is not None:
                k.Dimension.Value = c.value / 2 if c.type == "diameter" else c.value
            if c.driven:
                k.Mode = enums.CST_MODE_DRIVEN
            if c.name:
                k.Name = c.name
        except Exception as exc:  # noqa: BLE001
            remove_constraints(s, sk, created)
            detail = str(exc) if isinstance(exc, (ReferenceError_, ValidationError_)) else describe_exception(exc)
            raise FeatureError(
                f"Constraint {i} ({c.type} {c.elements}) failed: {detail}. No constraint of this call was kept.",
                hint="Check the element kinds (e.g. 'length' needs a line, 'radius' a circle/arc).",
            ) from exc
    return created


def add_shape_constraints(part: Any, sk: Any, drawn: Drawn) -> list[Any]:
    """The constraints CATIA's own rectangle / elongated hole tools add."""
    coll = sk.Constraints
    out = []
    ref = part.CreateReferenceFromObject
    for slot in drawn.slots:
        for line in ("side1", "side2"):
            for arc in ("arc1", "arc2"):
                out.append(coll.AddBiEltCst(enums.CST_TANGENT, ref(slot[line]), ref(slot[arc])))
    for rect in drawn.rectangles:
        for side, ctype in (
            ("bottom", enums.CST_HORIZONTAL),
            ("top", enums.CST_HORIZONTAL),
            ("left", enums.CST_VERTICAL),
            ("right", enums.CST_VERTICAL),
        ):
            out.append(coll.AddMonoEltCst(ctype, part.CreateReferenceFromObject(rect[side])))
    return out


def remove_constraints(s: Session, sk: Any, constraints: list[Any]) -> None:
    coll = sk.Constraints
    for k in reversed(constraints):
        try:
            coll.Remove(str(k.Name))
        except Exception:  # noqa: BLE001 - fall back to a selection delete
            try:
                s.delete(_document_of(sk), k)
            except Exception:  # noqa: BLE001
                pass


def _document_of(obj: Any) -> Any:
    cur = obj
    for _ in range(12):
        if safe_get(cur, "Selection") is not None:
            return cur
        cur = safe_get(cur, "Parent")
        if cur is None:
            break
    raise RuntimeError("document not found")


def describe_constraint(k: Any) -> dict[str, Any]:
    ctype = safe_get(k, "Type")
    info: dict[str, Any] = {
        "name": str(safe_get(k, "Name", "?")),
        "type": enums.CST_TYPE_NAMES.get(int(ctype), f"type{ctype}") if ctype is not None else "?",
    }
    dim = safe_get(k, "Dimension")
    if dim is not None:
        val = safe_get(dim, "Value")
        if val is not None:
            info["value"] = round(float(val), 6)
            pname = safe_get(dim, "Name")
            if pname:
                info["parameter"] = str(pname)
        mode = safe_get(k, "Mode")
        if mode is not None:
            info["driven"] = int(mode) == enums.CST_MODE_DRIVEN
    status = safe_get(k, "Status")
    if status is not None:
        info["status"] = int(status)
    return info


# ---------------------------------------------------------------- DOF estimate
def _kind(obj: Any) -> str | None:
    t = type_name(obj)
    if t == "Point2D":
        return "P"
    if t == "Line2D":
        return "L"
    if t == "Circle2D":
        return "C"
    return None


def _ends(obj: Any) -> int:
    return sum(1 for a in ("StartPoint", "EndPoint") if safe_get(obj, a) is not None)


def _own_dof(obj: Any, kind: str) -> int:
    """DOF of the element itself, its owned points counted separately as Point2D."""
    if kind == "P":
        return 2
    if kind == "L":
        return 4 - 2 * _ends(obj)
    center = 0 if safe_get(obj, "CenterPoint") is not None else 2
    return 1 + center - _ends(obj)  # arc end points slide on the circle: 1 DOF each


def _total_dof(obj: Any, kind: str) -> int:
    """DOF removed by fixing the element (itself plus its owned points)."""
    if kind == "P":
        return 2
    if kind == "L":
        return 4
    return 3 + _ends(obj)


def _removed(ctype: int, kinds: list[str], objs: list[Any]) -> int | None:
    one = {
        enums.CST_DISTANCE,
        enums.CST_TANGENT,
        enums.CST_LENGTH,
        enums.CST_ANGLE,
        enums.CST_PARALLEL,
        enums.CST_HORIZONTAL,
        enums.CST_PERPENDICULAR,
        enums.CST_VERTICAL,
        enums.CST_RADIUS,
    }
    if ctype in one:
        return 1
    if ctype == enums.CST_REFERENCE and len(kinds) == 1:
        return _total_dof(objs[0], kinds[0])
    if ctype == enums.CST_ON and len(kinds) == 2:
        ks = sorted(kinds)
        if ks == ["P", "P"] or ks == ["L", "L"]:
            return 2
        if "P" in ks:
            return 1
        return None
    if ctype in (enums.CST_CONCENTRIC, enums.CST_MIDPOINT):
        return 2
    if ctype == enums.CST_SYMMETRY and len(kinds) == 3 and kinds[0] == kinds[1] == "P":
        return 2
    return None


def _last_segment(name: str) -> str:
    return re.split(r"[\\/]", str(name))[-1].strip()


def analyse(s: Session, sk: Any) -> dict[str, Any]:
    """Element/constraint listing plus the DOF estimate of a sketch."""
    elements = list(iter_collection(sk.GeometricElements))
    by_name: dict[str, tuple[Any, str | None]] = {}
    geometry_dof = 0
    unknown: list[str] = []
    for e in elements:
        k = _kind(e)
        by_name[str(e.Name)] = (e, k)
        if k is None:
            if type_name(e) not in ("Axis2D", "AbsoluteAxis"):
                unknown.append(f"element {e.Name} ({type_name(e)})")
            continue
        geometry_dof += _own_dof(e, k)
    axis = sk.AbsoluteAxis
    for attr, k in (("HorizontalReference", "L"), ("VerticalReference", "L"), ("Origin", "P")):
        ax = safe_get(axis, attr)
        if ax is not None:
            by_name.setdefault(str(ax.Name), (ax, k))  # axes are fixed: no DOF of their own

    constraints = []
    removed = 0
    for k in iter_collection(sk.Constraints):
        info = describe_constraint(k)
        ctype = safe_get(k, "Type")
        names: list[str] = []
        for idx in (1, 2, 3):
            try:
                ref = k.GetConstraintElement(idx)
            except Exception:  # noqa: BLE001 - fewer elements
                break
            if ref is None:
                break
            names.append(_last_segment(safe_get(ref, "DisplayName", "") or ""))
        if names:
            info["elements"] = names
        constraints.append(info)
        if info.get("driven"):
            continue
        resolved = [by_name.get(n) for n in names]
        if ctype is None or not names or any(r is None or r[1] is None for r in resolved):
            unknown.append(f"constraint {info['name']}")
            continue
        r = _removed(int(ctype), [x[1] for x in resolved], [x[0] for x in resolved])  # type: ignore[index]
        if r is None:
            unknown.append(f"constraint {info['name']}")
            continue
        removed += r
    bad = [c for c in constraints if c.get("status", enums.CST_STATUS_OK) != enums.CST_STATUS_OK]
    result: dict[str, Any] = {"constraints": constraints}
    if unknown:
        result["dof_estimate"] = None
        result["dof_note"] = "Could not classify: " + ", ".join(unknown[:10])
    else:
        dof = geometry_dof - removed
        result["dof_estimate"] = dof
        result["constraint_state"] = (
            "fully constrained" if dof == 0 else "under-constrained" if dof > 0 else "over-constrained (redundant?)"
        )
    if bad:
        result["problem_constraints"] = [c["name"] for c in bad]
    return result
