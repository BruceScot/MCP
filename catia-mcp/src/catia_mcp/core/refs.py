"""Geometry reference tokens.

Tools never ask the model for CATIA BRep names (unstable across edits and
releases). Instead geometry is designated with short tokens:

  xy | yz | zx               origin planes (independent of the UI language)
  edge@X,Y,Z[@Scope]         the edge passing through / nearest to point X,Y,Z (mm)
  face@X,Y,Z[@Scope]         the face containing point X,Y,Z
  edge#N[@Scope]             N-th edge of Scope, as numbered by catia_list_edges
  face#N[@Scope]             N-th face of Scope, as numbered by catia_list_faces
  <tree name>                any named object: Pad.1, Plane.1, Sketch.2, Point.3

Scope is a body or feature name and defaults to the in-work body. Proximity
tokens survive later edits (as long as the geometry is still there); index
tokens are cheaper but are renumbered by any change to the model.
A proximity token resolves only if exactly one candidate lies within the
tolerance (CATIA_MCP_TOPO_TOL, default 0.05 mm); otherwise it fails loudly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .errors import ReferenceError_
from .session import Session, iter_collection

TOKEN_HELP = (
    "Geometry reference: 'xy'|'yz'|'zx' (origin planes), a tree name ('Pad.1', 'Plane.2'), "
    "'face@X,Y,Z' / 'edge@X,Y,Z' (the face/edge through that point, mm), or "
    "'face#N' / 'edge#N' (numbering from catia_list_faces / catia_list_edges). "
    "Append '@Scope' (body or feature name) to search a specific body."
)

_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_PROX = re.compile(rf"^(edge|face)@\s*({_NUM})\s*,\s*({_NUM})\s*,\s*({_NUM})\s*(?:@(.+))?$", re.I)
_INDEX = re.compile(r"^(edge|face)#\s*(\d+)\s*(?:@(.+))?$", re.I)
ORIGIN_PLANES = {"xy": "PlaneXY", "yz": "PlaneYZ", "zx": "PlaneZX", "xz": "PlaneZX"}

_SEARCH = {
    "edge": ("Topology.CGMEdge,sel", "Topology.Edge,sel"),
    "face": ("Topology.CGMFace,sel", "Topology.Face,sel"),
}


@dataclass(frozen=True)
class Token:
    kind: str  # origin | name | proximity | index
    topo: str | None = None  # edge | face
    point: tuple[float, float, float] | None = None
    index: int | None = None
    scope: str | None = None
    name: str | None = None


def parse(token: str) -> Token:
    t = token.strip()
    if not t:
        raise ReferenceError_("Empty geometry reference.", hint=TOKEN_HELP)
    low = t.lower()
    for suffix in (" plane", "_plane"):
        if low.endswith(suffix) and low[: -len(suffix)] in ORIGIN_PLANES:
            low = low[: -len(suffix)]
    if low in ORIGIN_PLANES:
        return Token("origin", name=ORIGIN_PLANES[low])
    m = _PROX.match(t)
    if m:
        pt = (float(m.group(2)), float(m.group(3)), float(m.group(4)))
        return Token("proximity", topo=m.group(1).lower(), point=pt, scope=(m.group(5) or "").strip() or None)
    m = _INDEX.match(t)
    if m:
        idx = int(m.group(2))
        if idx < 1:
            raise ReferenceError_(f"{token!r}: numbering starts at 1.")
        return Token("index", topo=m.group(1).lower(), index=idx, scope=(m.group(3) or "").strip() or None)
    if t.lower().startswith(("edge@", "face@", "edge#", "face#")):
        raise ReferenceError_(f"Malformed reference {token!r}.", hint=TOKEN_HELP)
    return Token("name", name=t)


def format_point(p: tuple[float, ...]) -> str:
    return ",".join(f"{v:.4f}".rstrip("0").rstrip(".") or "0" for v in p)


def _scope_obj(s: Session, part: Any, scope: str | None) -> Any:
    return s.find(part, scope) if scope else s.work_body(part)


def topology(s: Session, doc: Any, part: Any, topo: str, scope: str | None) -> list[Any]:
    """References to every edge/face of the scope, in CATIA's search order."""
    obj = _scope_obj(s, part, scope)
    sel = doc.Selection
    refs: list[Any] = []
    try:
        for query in _SEARCH[topo]:
            sel.Clear()
            sel.Add(obj)
            try:
                sel.Search(query)
            except Exception:  # noqa: BLE001 - try the next spelling
                continue
            n = int(sel.Count)
            if n:
                refs = [sel.Item(i).Reference for i in range(1, n + 1)]
                break
    finally:
        sel.Clear()
    return refs


def resolve(s: Session, doc: Any, part: Any, token: str) -> Any:
    """Turn a token into a CATIA Reference."""
    tok = parse(token)
    if tok.kind == "origin":
        return s.ref(part, getattr(part.OriginElements, tok.name))
    if tok.kind == "name":
        return s.ref(part, s.find(part, tok.name))
    if tok.kind == "index":
        refs = topology(s, doc, part, tok.topo, tok.scope)
        if tok.index > len(refs):
            raise ReferenceError_(
                f"{token!r}: the scope has only {len(refs)} {tok.topo}s.",
                hint=f"Numbering changes after every edit; re-run catia_list_{tok.topo}s.",
            )
        return refs[tok.index - 1]
    return _resolve_proximity(s, doc, part, tok, token)


def _resolve_proximity(s: Session, doc: Any, part: Any, tok: Token, token: str) -> Any:
    tol = s.cfg.topo_tolerance
    with s.temp_points(doc, part, [tok.point]) as (pt_ref,):
        refs = topology(s, doc, part, tok.topo, tok.scope)
        if not refs:
            raise ReferenceError_(f"{token!r}: the scope has no {tok.topo}s (is the body empty?).")
        spa = s.spa(doc)
        point_m = spa.GetMeasurable(pt_ref)
        scored = []
        for r in refs:
            try:
                scored.append((float(point_m.GetMinimumDistance(r)), r))
            except Exception:  # noqa: BLE001 - unmeasurable sliver, skip
                continue
    if not scored:
        raise ReferenceError_(f"{token!r}: no {tok.topo} could be measured.")
    scored.sort(key=lambda x: x[0])
    hits = [r for d, r in scored if d <= tol]
    if not hits:
        raise ReferenceError_(
            f"{token!r}: no {tok.topo} within {tol} mm of {format_point(tok.point)} "
            f"(nearest is {scored[0][0]:.4f} mm away).",
            hint=f"Use a point that lies ON the {tok.topo} (e.g. a midpoint from catia_list_{tok.topo}s).",
        )
    if len(hits) > 1:
        raise ReferenceError_(
            f"{token!r}: {len(hits)} {tok.topo}s pass within {tol} mm of the point - ambiguous.",
            hint="Pick a point inside the face / away from the edge's end points.",
        )
    return hits[0]


def resolve_many(s: Session, doc: Any, part: Any, tokens: list[str]) -> list[Any]:
    if not tokens:
        raise ReferenceError_("At least one geometry reference is required.", hint=TOKEN_HELP)
    return [resolve(s, doc, part, t) for t in tokens]


def count(coll: Any) -> int:
    return sum(1 for _ in iter_collection(coll))
