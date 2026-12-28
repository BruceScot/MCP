"""Geometry reference tokens.

Tools never ask the model for CATIA BRep names (unstable across edits and
releases). Instead geometry is designated with short tokens:

  xy | yz | zx               origin planes (independent of the UI language)
  edge@X,Y,Z[@Scope]         the edge passing through / nearest to point X,Y,Z (mm)
  face@X,Y,Z[@Scope]         the face containing point X,Y,Z
  edge#N[@Scope]             N-th edge of Scope, as numbered by catia_list_edges
  face#N[@Scope]             N-th face of Scope, as numbered by catia_list_faces
  <tree name>                any named object: Pad.1, Plane.1, Sketch.2, Point.3
  Selection_RSur:(Face:(...)) a face / edge / vertex name as catia_get_selection reports it (what the user
                             picked by hand); also the bare form RSur:(...), REdge:(...)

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

from .com import describe_exception
from .errors import FeatureError, ReferenceError_
from .session import Session, iter_collection

TOKEN_HELP = (
    "Geometry reference: 'xy'|'yz'|'zx' (origin planes), a tree name ('Pad.1', 'Plane.2'), "
    "'face@X,Y,Z' / 'edge@X,Y,Z' (the face/edge through that point, mm), or "
    "'face#N' / 'edge#N' (numbering from catia_list_faces / catia_list_edges). "
    "Append '@Scope' (body or feature name) to search a specific body. "
    "A face / edge the user selected can be passed by the name catia_get_selection gives "
    "('Selection_RSur:(Face:(...))...')."
)

_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_PROX = re.compile(rf"^(edge|face)@\s*({_NUM})\s*,\s*({_NUM})\s*,\s*({_NUM})\s*(?:@(.+))?$", re.I)
_BREP = re.compile(r"^(?:Selection_)?[A-Za-z]+:\(.*Brp:\(", re.S)
_BREP_FEATURE = re.compile(r"Brp:\(([^;()]+);")
_INDEX = re.compile(r"^(edge|face)#\s*(\d+)\s*(?:@(.+))?$", re.I)
ORIGIN_PLANES = {"xy": "PlaneXY", "yz": "PlaneYZ", "zx": "PlaneZX", "xz": "PlaneZX"}

_SEARCH = {
    "edge": ("Topology.CGMEdge,sel", "Topology.Edge,sel"),
    "face": ("Topology.CGMFace,sel", "Topology.Face,sel"),
}


@dataclass(frozen=True)
class Token:
    kind: str  # origin | name | proximity | index | brep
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
    if _BREP.match(t):
        return Token("brep", name=t)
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


def _geom_signature(s: Session, doc: Any, topo: str, ref: Any, spa: Any) -> tuple | None:
    """Geometry fingerprint of one edge/face, or None when it cannot be measured.

    CATIA's selection search can return the same edge/face more than once (a pad
    whose start face is coplanar with its support plane yields two coincident
    copies of every bottom edge). Two copies share length/area and position, so
    the fingerprint collapses them while keeping genuinely different geometry
    apart.
    """
    try:
        m = spa.GetMeasurable(ref)
        if topo == "edge":
            pts = s.vbs_array(m, "GetPointsOnCurve", 9)
            return ("edge", round(float(m.Length), 3), tuple(round(float(p), 3) for p in pts[3:6]))
        cog = s.vbs_array(m, "GetCOG", 3)
        return ("face", round(float(m.Area), 3), tuple(round(float(p), 3) for p in cog))
    except Exception:  # noqa: BLE001 - unmeasurable sliver: never dedupe it away
        return None


def dedupe(s: Session, doc: Any, topo: str, candidates: list[Any], spa: Any = None) -> list[Any]:
    """Drop repeated references to the same geometric edge/face."""
    if len(candidates) < 2:
        return candidates
    spa = spa if spa is not None else s.spa(doc)
    seen: set[tuple] = set()
    out: list[Any] = []
    for r in candidates:
        key = _geom_signature(s, doc, topo, r, spa)
        if key is not None:
            if key in seen:
                continue
            seen.add(key)
        out.append(r)
    return out


def topology(s: Session, doc: Any, part: Any, topo: str, scope: str | None, unique: bool = False) -> list[Any]:
    """References to every edge/face of the scope, in CATIA's search order.

    ``unique`` collapses the coincident duplicates CATIA reports for some
    bodies, so numbering matches what the user sees in catia_list_edges/faces.
    """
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
    return dedupe(s, doc, topo, refs) if unique else refs


def resolve(s: Session, doc: Any, part: Any, token: str) -> Any:
    """Turn a token into a CATIA Reference (the first of its coincident copies)."""
    return resolve_groups(s, doc, part, [token])[0][0]


def solid_owner(part: Any, name: str) -> str:
    """The body holding the solid feature of that name, else the name itself. Measuring the feature 'Solid.1' of Body.3
    gave the volume and centre of gravity of PartBody (assistant logs 12-26 / 12-27); the body measures right."""
    bodies = list(iter_collection(part.Bodies))
    if name in {str(b.Name) for b in bodies}:
        return name
    return next((str(b.Name) for b in bodies for f in iter_collection(b.Shapes) if str(f.Name) == name), name)


def resolve_measured(s: Session, doc: Any, part: Any, token: str) -> Any:
    """Like resolve, for measuring: a solid feature stands for its body (solid_owner)."""
    return resolve(s, doc, part, solid_owner(part, token))


def min_distance(s: Session, doc: Any, a: Any, b: Any, what: str = "the two elements") -> float:
    """Smallest distance (mm) between two references. CATIA may refuse one direction and take the other (V5R34 SP6,
    12-27: edge to face fails, point to face works): the other one is tried too. Same as Kbe.MeasureInPart."""
    spa = s.spa(doc)
    try:
        return float(spa.GetMeasurable(a).GetMinimumDistance(b))
    except Exception as exc:  # noqa: BLE001 - tried the other way round
        why = describe_exception(exc)
    try:
        return float(spa.GetMeasurable(b).GetMinimumDistance(a))
    except Exception as exc:  # noqa: BLE001
        raise FeatureError(f"CATIA cannot measure the distance between {what}, in either direction: {why}") from exc


def resolve_groups(s: Session, doc: Any, part: Any, tokens: list[str]) -> list[list[Any]]:
    """Resolve each token to ``[reference, *coincident duplicates]``.

    CATIA can expose the same edge/face more than once (a pad whose start face
    is coplanar with its sketch support leaves two copies of every edge on it),
    and the shape factory rejects some of those copies. Feature tools retry with
    the next entry instead of failing on a valid selection.
    """
    out: list[list[Any]] = []
    for token in tokens:
        tok = parse(token)
        if tok.kind == "origin":
            out.append([s.ref(part, getattr(part.OriginElements, tok.name))])
        elif tok.kind == "name":
            out.append([s.ref(part, s.find(part, tok.name))])
        elif tok.kind == "brep":
            out.append([_brep_ref(s, part, tok.name)])
        elif tok.kind == "index":
            refs_all = topology(s, doc, part, tok.topo, tok.scope, unique=True)
            if tok.index > len(refs_all):
                raise ReferenceError_(
                    f"{token!r}: the scope has only {len(refs_all)} {tok.topo}s.",
                    hint=f"Numbering changes after every edit; re-run catia_list_{tok.topo}s.",
                )
            out.append([refs_all[tok.index - 1]])
        else:
            out.append(_proximity_group(s, doc, part, tok, token))
    return out


def _brep_ref(s: Session, part: Any, name: str) -> Any:
    """Reference from a BRep name: the face / edge the user selected by hand.

    The selection reports 'Selection_<topo>;<selecting feature>;Z0;G...)' (site logs 12-19). In a part edited
    inside an assembly the factories reject a reference made from that string as is (AddNewReflectLine /
    AddNewIntersection / AddNewCurvePar "unexpected error"), while the feature names work. So, in order:
    1. the whole feature when the selection is all of it (a line, plane, reflect line, one-face extract...);
    2. the part form CATIA itself stores ('...;WithPermanentBody;...;MFBRepVersion_CXR29)') with that feature;
    3. the selection string as is.
    """
    label = name[len("Selection_") :] if name.startswith("Selection_") else name
    m = _SELECTING.search(label)
    if m:
        selecting = _feature(s, part, m.group(1))
        if selecting is not None and _whole_feature(label, m.group(1)):
            return part.CreateReferenceFromObject(selecting)
        bm = _BREP_FEATURE.search(label) or re.search(r"Brp:\(([^;()]+)\)", label)
        feature = selecting or (_feature(s, part, bm.group(1)) if bm else None)  # e.g. ThickSurface.1_ResultOUT
        if feature is not None:
            try:
                return part.CreateReferenceFromBRepName(label[: m.start()] + _PART_TAIL, feature)
            except Exception:  # noqa: BLE001 - try the selection form
                pass
    try:
        return part.CreateReferenceFromName(name)
    except Exception as first:  # noqa: BLE001
        bm = _BREP_FEATURE.search(label)
        try:
            if bm:
                return part.CreateReferenceFromBRepName(label, s.find(part, bm.group(1)))
        except Exception:  # noqa: BLE001
            pass
        raise ReferenceError_(
            f"Selected element {name[:80]!r}... is not in the part being edited: {first}",
            hint="In an assembly, edit the component first (catia_edit_component), "
            "or use face#N from catia_list_faces.",
        ) from None


_SELECTING = re.compile(r";([^;()]+);Z\d+;G\d+\)$")
_PART_TAIL = ";WithPermanentBody;WithoutBuildError;WithSelectingFeatureSupport;MFBRepVersion_CXR29)"


def _feature(s: Session, part: Any, internal: str) -> Any:
    """Feature by its internal name (GSMLine.73), else by the tree name it usually has (Line.73)."""
    for n in (internal, internal[3:] if internal.startswith("GSM") else None):
        if n:
            try:
                return s.find(part, n)
            except Exception:  # noqa: BLE001
                continue
    return None


def _whole_feature(label: str, internal: str) -> bool:
    """The selected face / edge is the feature's own geometry: 'Brp:(GSMPlane.12)' or 'Brp:(GSMLine.73)'."""
    if re.search(r"Brp:\(" + re.escape(internal) + r"[;)]", label):
        return True
    # a one-face feature (e.g. an extract of one face): a face of its input, selected through the feature
    return label.startswith("RSur:") and internal.startswith("GSMExtract")


def edge_face_names(edge: str) -> list[str]:
    """The two faces beside a picked edge, named as CATIA names a picked face, from the edge's own name:
    'Selection_REdge:(Edge:(Face:(A);Face:(B);None:(...);Cf14:());GSMBiDim.1;Z0;G10454)'
    -> 'Selection_RSur:(Face:(A);GSMBiDim.1;Z0;G10454)' and the same with B."""
    head = "Selection_REdge:(Edge:("
    tail = _SELECTING.search(edge)
    out: list[str] = []
    if not tail or not edge.startswith(head):
        return out
    at = len(head)
    while edge.startswith("Face:(", at):
        depth, end = 0, at + 5
        while end < len(edge):
            depth += {"(": 1, ")": -1}.get(edge[end], 0)
            if depth == 0:
                break
            end += 1
        else:
            break
        out.append(f"Selection_RSur:({edge[at : end + 1]}{tail.group(0)}")
        at = end + 2  # past ");"
    return out


def _proximity_group(s: Session, doc: Any, part: Any, tok: Token, token: str) -> list[Any]:
    tol = s.cfg.topo_tolerance
    with s.temp_points(doc, part, [tok.point]) as (pt_ref,):
        refs_all = topology(s, doc, part, tok.topo, tok.scope)
        if not refs_all:
            raise ReferenceError_(f"{token!r}: the scope has no {tok.topo}s (is the body empty?).")
        spa = s.spa(doc)
        point_m = spa.GetMeasurable(pt_ref)
        scored = []
        for r in refs_all:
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
    groups: list[list[Any]] = []
    keys: list[Any] = []
    for r in hits:
        # Repeated references to one geometric edge/face are not an ambiguity.
        key = _geom_signature(s, doc, tok.topo, r, spa)
        if key is not None and key in keys:
            groups[keys.index(key)].append(r)
            continue
        groups.append([r])
        keys.append(key if key is not None else ("raw", len(groups)))
    if len(groups) > 1:
        raise ReferenceError_(
            f"{token!r}: {len(groups)} different {tok.topo}s pass within {tol} mm of the point - ambiguous.",
            hint="Pick a point inside the face / away from the edge's end points.",
        )
    return groups[0]


def resolve_many(s: Session, doc: Any, part: Any, tokens: list[str]) -> list[Any]:
    if not tokens:
        raise ReferenceError_("At least one geometry reference is required.", hint=TOKEN_HELP)
    return [group[0] for group in resolve_groups(s, doc, part, tokens)]


def count(coll: Any) -> int:
    return sum(1 for _ in iter_collection(coll))
