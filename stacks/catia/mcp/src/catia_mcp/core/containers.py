"""Where the tools put what they build (designer 12-27): solids in the body KBE_Body, points / curves / surfaces in the
geometrical set KBE_Geo, process data in its subset KBE_Process, sketches in the set KBE_Sketch. One number for all
three per server session and part (KBE_Body_2, KBE_Geo_2, KBE_Sketch_2 when an earlier run left the first ones). The
designer's PartBody is not built in. A body or set the user names, or put in work with a tool, takes precedence.
Same as Kbe.RunBody / RunGeo / ProcessSet / RunSketches (KbeLib.cs)."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

from .session import iter_collection, safe_get

log = logging.getLogger(__name__)

BODY, GEO, SKETCH, PROCESS = "KBE_Body", "KBE_Geo", "KBE_Sketch", "KBE_Process"
DIR_SET = "KBE_Directions"  # direction lines (designer 12-26), a subset of KBE_Process


def is_process(name: str) -> bool:
    """A set of process data by its name: made inside KBE_Process."""
    return name == DIR_SET or name.endswith("Construction") or name.endswith("_Pieces")


def geo_sets(owner: Any) -> Iterator[Any]:
    """The geometrical sets of a part (or set), the nested ones too."""
    for hb in iter_collection(owner.HybridBodies):
        yield hb
        yield from geo_sets(hb)


def _named(coll: Any, name: str) -> Any:
    return next((x for x in iter_collection(coll) if str(x.Name) == name), None)


def key(part: Any) -> str:
    return f"{safe_get(safe_get(part, 'Parent'), 'Name', '')}/{part.Name}"


def suffix(s: Any, part: Any) -> str:
    """'' or '_2'...: the number of this session's containers in the part, taken at the first use."""
    runs = s.runs
    if key(part) not in runs:
        k = 1
        while True:
            end = "" if k == 1 else f"_{k}"
            taken = _named(part.Bodies, BODY + end) or _named(part.HybridBodies, GEO + end)
            if not (taken or _named(part.HybridBodies, SKETCH + end)):
                break
            k += 1
        runs[key(part)] = end
    return runs[key(part)]


def _new_set(part: Any, owner: Any, name: str) -> Any:
    """A new geometrical set, the in-work object kept (CATIA puts a new set in work)."""
    work = safe_get(part, "InWorkObject")
    hb = owner.HybridBodies.Add()
    hb.Name = name
    restore(part, work)
    return hb


def restore(part: Any, work: Any) -> None:
    if work is not None:
        try:
            part.InWorkObject = work
        except Exception as exc:  # noqa: BLE001 - e.g. deleted meanwhile
            log.debug("in-work object not restored: %s", exc)


def geo(s: Any, part: Any) -> Any:
    name = GEO + suffix(s, part)
    return _named(part.HybridBodies, name) or _new_set(part, part, name)


def sketch_set(s: Any, part: Any) -> Any:
    name = SKETCH + suffix(s, part)
    return _named(part.HybridBodies, name) or _new_set(part, part, name)


def process(s: Any, part: Any, name: str) -> Any:
    """The process set of that name: an existing one anywhere in the part (tools refer to it by name), else a new one
    in KBE_Geo/KBE_Process."""
    found = next((hb for hb in geo_sets(part) if str(hb.Name) == name), None)
    if found is not None:
        return found
    owner = geo(s, part)
    return _new_set(part, _named(owner.HybridBodies, PROCESS) or _new_set(part, owner, PROCESS), name)


def target_set(s: Any, part: Any, name: str | None) -> Any:
    """Where a wireframe / surface element goes: the named set (created when missing), else the set chosen in this
    session with a tool, else KBE_Geo."""
    if name and is_process(name):
        return process(s, part, name)
    wanted = name or s.chosen_set.get(key(part))
    if wanted:
        found = next((hb for hb in geo_sets(part) if str(hb.Name) == wanted), None)
        if found is not None:
            return found
    return _new_set(part, part, name) if name else geo(s, part)


def solid_body(s: Any, part: Any, in_work: Any) -> Any:
    """The body a new solid (pad, shaft, thick surface...) is built in: the in-work body, except the designer's
    PartBody unless it was chosen in this session with a tool; then the last body built in, else KBE_Body."""
    main = str(part.MainBody.Name)
    chosen = s.chosen_body.get(key(part))
    if in_work is not None and (str(in_work.Name) != main or chosen == main):
        return in_work
    if chosen == main:
        return part.MainBody
    return last_body(s, part) or _named(part.Bodies, BODY + suffix(s, part)) or _new_body(s, part)


def last_body(s: Any, part: Any) -> Any:
    name = s.last_body.get(key(part))
    return _named(part.Bodies, name) if name else None


def _new_body(s: Any, part: Any) -> Any:
    b = part.Bodies.Add()
    b.Name = BODY + suffix(s, part)
    return b


def choose(s: Any, part: Any, obj: Any) -> None:
    """The user put a body or a geometrical set in work with a tool: later elements go there."""
    if safe_get(obj, "HybridShapes") is not None and safe_get(obj, "Shapes") is None:
        s.chosen_set[key(part)] = str(obj.Name)
    elif safe_get(obj, "Shapes") is not None:
        s.chosen_body[key(part)] = s.last_body[key(part)] = str(obj.Name)
