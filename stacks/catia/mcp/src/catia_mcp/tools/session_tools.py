"""Connection, diagnostics, tree inspection and generic object operations."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from ..core import enums, popups
from ..core.com import describe_exception
from ..core.errors import DocumentError
from ..core.session import TMP_SET_NAME, Session, iter_collection, safe_get, type_name
from ..registry import tool
from ._types import DocName
from .measure import _measure_all


def _doc_summary(s: Session, doc: Any) -> dict[str, Any]:
    return {
        "name": str(doc.Name),
        "kind": s.doc_kind(doc),
        "path": str(safe_get(doc, "FullName", "")),
        "saved": bool(safe_get(doc, "Saved", True)),
    }


@tool("session", tier="read")
def catia_status(s: Session) -> dict:
    """Connect to CATIA (if needed) and report its release, open documents and server settings.

    Call this first. 'label' is the CATIA release, e.g. V5R34 (V5-6R2024).
    """
    docs = [_doc_summary(s, d) for d in iter_collection(s.app.Documents)]
    active = None
    if docs:
        try:
            active = str(s.app.ActiveDocument.Name)
        except Exception:  # noqa: BLE001
            active = None
    return {
        "connected": True,
        "catia": s.version(),
        "documents": docs,
        "active_document": active,
        "server": {
            "safety": s.cfg.safety,
            "toolsets": list(s.cfg.toolsets),
            "workdir": str(s.cfg.workdir) if s.cfg.workdir else None,
            "busy_retries_so_far": s.policy.busy_retries,
        },
    }


@tool("session", tier="read")
def catia_get_selection(
    s: Session,
    details: Annotated[
        bool, Field(description="Also measure each selected element (area, length, radius, centre, normal, point).")
    ] = False,
) -> dict:
    """List what the user has selected in CATIA (tree or 3D view) in the active document.

    A selected assembly component gives its instance name (e.g. Part2.1), usable as 'instance' / group
    members of the assembly tools. Use it when the work is about "the parts I selected": ask the user to
    select them in CATIA first. With details=true each selected face, edge, point or body is also measured
    ('measure': area / length / radius / centre / plane normal / point xyz), the way to read the inputs the user
    picked by hand. The 'name' of a selected face / edge ('Selection_RSur:(Face:(...))...') is itself a
    geometry reference: pass it as-is to other tools (extract, fillet, catia_adjacent_faces...); it stays valid
    after the selection is cleared. Items come in the order the user picked them ('order' 1, 2, 3...): when
    the user selects "A, then B, then the guide", item 1 is A. In an assembly 'component' is the instance the
    element belongs to: edit that component (catia_edit_component) before building with it.
    Nothing is changed (the selection is kept).
    """
    doc = s.active_document()
    sel = doc.Selection
    items = []
    for i in range(1, int(sel.Count) + 1):
        el = sel.Item(i)
        value = safe_get(el, "Value")
        item = {
            "order": i,
            "name": str(safe_get(value, "Name", "")),
            "type": str(safe_get(el, "Type", "") or type_name(value)),
        }
        leaf = safe_get(el, "LeafProduct")  # in an assembly: the component the face / edge / feature belongs to
        if leaf is not None and safe_get(value, "PartNumber") is None:
            item["component"] = str(safe_get(leaf, "Name", ""))
        part_number = safe_get(value, "PartNumber")
        if part_number is not None:  # a product / component: Name is the instance name
            item["part_number"] = str(part_number)
        elif details:
            try:
                item["measure"] = _measure_all(s, s.spa(doc).GetMeasurable(el.Reference))
            except Exception as exc:  # noqa: BLE001 - not every selection is measurable (e.g. a sketch)
                item["measure_error"] = describe_exception(exc)
        items.append(item)
    return {"document": str(doc.Name), "count": len(items), "items": items}


@tool("session", tier="read", com=False)
def catia_read_dialogs(
    s: Session,
    close: Annotated[bool, Field(description="Also close them (as the title-bar X) after reading.")] = False,
) -> dict:
    """Message boxes CATIA shows now (e.g. 'Error Copying Data: Selected element(s) not allowed for this
    operation.'): title and text of each. Read from the CATIA windows, not through COM, so it works while a
    modal box blocks CATIA. Tool results and errors already carry them ('catia_dialogs'); use this to check, or
    with close=true to close them once the user has seen them. Windows only.
    """
    boxes = popups.read()
    closed = popups.close([b["hwnd"] for b in boxes]) if close else 0
    return {
        "count": len(boxes),
        "dialogs": [{k: v for k, v in b.items() if k != "hwnd"} for b in boxes],
        "closed": closed,
    }


@tool("session", tier="read")
def catia_pick_in_order(
    s: Session,
    prompts: Annotated[
        list[str], Field(min_length=1, max_length=20, description="One prompt per object, in the order to pick.")
    ],
    filter: Annotated[
        str, Field(description="CATIA selection filter: 'Face', 'Edge', 'HybridShape', 'Product', 'AnyObject'...")
    ] = "AnyObject",
) -> dict:
    """Ask the user to pick objects in CATIA one at a time, in a fixed order (e.g. surface A, surface B, guide).

    Shows each prompt in CATIA's status bar and waits for the pick (Esc cancels). Returns the names in the order
    of the prompts; a face / edge name is a geometry reference usable by other tools. Use it when the order
    matters; catia_get_selection reads what is already selected (also in pick order).
    """
    doc = s.active_document()
    sel = doc.Selection
    picked: list[dict] = []
    for i, prompt in enumerate(prompts, 1):
        sel.Clear()
        status = str(sel.SelectElement2([filter], f"{i}/{len(prompts)} {prompt}", False))
        if status != "Normal" or int(sel.Count) == 0:
            sel.Clear()
            return {"cancelled": True, "status": status, "picked": picked}
        value = safe_get(sel.Item(1), "Value")
        picked.append({"order": i, "prompt": prompt, "name": str(safe_get(value, "Name", ""))})
    sel.Clear()
    return {"cancelled": False, "picked": picked, "names": [p["name"] for p in picked]}


_PROBES = {
    "ShapeFactory": [
        "AddNewPad",
        "AddNewPocket",
        "AddNewShaft",
        "AddNewGroove",
        "AddNewHoleFromPoint",
        "AddNewSolidEdgeFilletWithConstantRadius",
        "AddNewChamfer",
        "AddNewShell",
        "AddNewRectPattern",
        "AddNewCircPattern",
        "AddNewMirror",
        "AddNewAdd",
        "AddNewRemove",
        "AddNewIntersect",
    ],
    "HybridShapeFactory": [
        "AddNewPointCoord",
        "AddNewLinePtPt",
        "AddNewPlaneOffset",
        "AddNewPlane3Points",
        "AddNewExtrude",
        "AddNewRevol",
        "AddNewOffset",
        "AddNewJoin",
        "AddNewSpline",
        "AddNewFill",
        "AddNewDirectionByCoord",
        "AddNewSweepLine",
        "AddNewAdaptiveSweep",  # expected missing: Adaptive Sweep is not in the Automation API (instantiate a template)
    ],
}


@tool("session", tier="read")
def catia_diagnose(s: Session) -> dict:
    """Probe what this CATIA installation's automation exposes.

    Checks the release, VBScript evaluation (used for measurements), the SPA
    workbench and, when a CATPart is active, which factory methods exist. Run it
    once on a new CATIA release (e.g. R34) and keep the output.
    """
    out: dict[str, Any] = {"catia": s.version(), "checks": {}}
    checks = out["checks"]
    try:
        checks["vbscript_evaluate"] = s.vbs("Function CATMain()\nCATMain = 6 * 7\nEnd Function") == 42
    except Exception as exc:  # noqa: BLE001
        checks["vbscript_evaluate"] = f"FAILED: {describe_exception(exc)}"
    try:
        doc = s.active_document()
    except DocumentError:
        checks["note"] = "Open or create a CATPart to probe factory methods and SPA measurement."
        return out
    try:
        s.spa(doc)
        checks["spa_workbench"] = True
    except Exception as exc:  # noqa: BLE001
        checks["spa_workbench"] = f"FAILED: {describe_exception(exc)}"
    if s.doc_kind(doc) == "part":
        part = doc.Part
        for factory, methods in _PROBES.items():
            f = getattr(part, factory)
            missing = []
            for m in methods:
                try:
                    getattr(f, m)
                except Exception:  # noqa: BLE001
                    missing.append(m)
            checks[factory] = "all present" if not missing else {"missing": missing}
    return out


def _part_tree(s: Session, part: Any, limit: int) -> dict[str, Any]:
    count = 0
    truncated = False

    def take() -> bool:
        nonlocal count, truncated
        count += 1
        if count > limit:
            truncated = True
            return False
        return True

    in_work = safe_get(part, "InWorkObject")
    in_work_name = str(safe_get(in_work, "Name", "")) if in_work is not None else None

    def hb_tree(hb: Any) -> dict[str, Any]:
        node: dict[str, Any] = {"name": str(hb.Name), "elements": [], "sets": []}
        for sh in iter_collection(hb.HybridShapes):
            if take():
                node["elements"].append({"name": str(sh.Name), "type": type_name(sh)})
        held = safe_get(hb, "HybridSketches")
        sketches = [str(sk.Name) for sk in iter_collection(held) if take()] if held is not None else []
        if sketches:
            node["sketches"] = sketches
        for sub in iter_collection(hb.HybridBodies):
            node["sets"].append(hb_tree(sub))
        return node

    bodies = []
    for body in iter_collection(part.Bodies):
        b: dict[str, Any] = {"name": str(body.Name), "sketches": [], "features": []}
        for sk in iter_collection(body.Sketches):
            if take():
                b["sketches"].append(str(sk.Name))
        for sh in iter_collection(body.Shapes):
            if take():
                b["features"].append({"name": str(sh.Name), "type": type_name(sh)})
        bodies.append(b)
    sets = [hb_tree(hb) for hb in iter_collection(part.HybridBodies) if str(hb.Name) != TMP_SET_NAME]
    tree = {
        "part": str(part.Name),
        "main_body": str(part.MainBody.Name),
        "in_work_object": in_work_name,
        "bodies": bodies,
        "geometrical_sets": sets,
    }
    if truncated:
        tree["truncated"] = f"stopped after {limit} items; raise max_items"
    return tree


def _product_tree(product: Any, depth: int) -> dict[str, Any]:
    node: dict[str, Any] = {
        "instance": str(product.Name),
        "part_number": str(safe_get(product, "PartNumber", "")),
    }
    if depth > 0:
        children = [_product_tree(c, depth - 1) for c in iter_collection(product.Products)]
        if children:
            node["children"] = children
    return node


@tool("session", tier="read")
def catia_get_tree(
    s: Session,
    document: DocName = None,
    max_items: Annotated[int, Field(ge=1, le=5000)] = 500,
    depth: Annotated[int, Field(ge=0, le=10, description="Product depth (assemblies only).")] = 3,
) -> dict:
    """Specification tree of a part (bodies, sketches, features, geometrical sets) or product (components)."""
    doc = s.find_document(document) if document else s.active_document()
    kind = s.doc_kind(doc)
    if kind == "part":
        return {"document": str(doc.Name), "kind": kind, "tree": _part_tree(s, doc.Part, max_items)}
    if kind == "product":
        return {"document": str(doc.Name), "kind": kind, "tree": _product_tree(doc.Product, depth)}
    if kind == "drawing":
        sheets = []
        for sh in iter_collection(doc.Sheets):
            sheets.append({"sheet": str(sh.Name), "views": [str(v.Name) for v in iter_collection(sh.Views)]})
        return {"document": str(doc.Name), "kind": kind, "sheets": sheets}
    return {"document": str(doc.Name), "kind": kind}


@tool("session", tier="write")
def catia_update(s: Session, document: DocName = None) -> dict:
    """Update (rebuild) the active part or product and report whether it succeeded."""
    doc = s.find_document(document) if document else s.active_document()
    kind = s.doc_kind(doc)
    target = doc.Part if kind == "part" else doc.Product if kind == "product" else None
    if target is None:
        raise DocumentError(f"{doc.Name} is a {kind}; only parts and products can be updated.")
    try:
        target.Update()
    except Exception as exc:  # noqa: BLE001
        out: dict[str, Any] = {"ok": False, "error": describe_exception(exc)}
        if kind == "part":
            out["problems"] = tree_problems(doc.Part)
        return out
    return {"ok": True}


def tree_problems(part: Any, max_items: int = 40) -> list[str]:
    """Elements of the part that are deactivated or not up to date, as 'set/name: state' (like Kbe.TreeProblems)."""
    found: list[str] = []

    def check(x: Any, path: str) -> None:
        state = None
        try:
            if part.IsInactive(x):
                state = "inactive"
        except Exception:  # noqa: BLE001 - not a feature
            pass
        try:
            if state is None and not part.IsUpToDate(x):
                state = "not up to date"
        except Exception:  # noqa: BLE001
            pass
        if state:
            found.append(f"{path}{safe_get(x, 'Name', '?')}: {state}")

    def visit(owner: Any, path: str, body: bool) -> None:
        here = f"{path}{safe_get(owner, 'Name', '?')}/"
        for coll in ("Shapes", "HybridShapes") if body else ("HybridShapes",):
            for x in iter_collection(safe_get(owner, coll)):
                if len(found) >= max_items:
                    return
                check(x, here)
        for sub in iter_collection(safe_get(owner, "HybridBodies")):
            visit(sub, here, False)

    for b in iter_collection(safe_get(part, "Bodies")):
        visit(b, "", True)
    for g in iter_collection(safe_get(part, "HybridBodies")):
        visit(g, "", False)
    return found[:max_items]


def part_elements(part: Any) -> list[dict[str, Any]]:
    """Every body, geometrical set, sketch, feature and wireframe / surface element of the part, with its path."""
    found: list[dict[str, Any]] = []

    def add(x: Any, path: str) -> None:
        item = {"element": f"{path}{safe_get(x, 'Name', '?')}", "type": type_name(x)}
        checks = ((lambda: part.IsInactive(x), "inactive"), (lambda: not part.IsUpToDate(x), "not up to date"))
        for check, state in checks:
            try:
                if check():
                    item["state"] = state
                    break
            except Exception:  # noqa: BLE001 - not a feature
                pass
        found.append(item)

    def visit(owner: Any, path: str, body: bool) -> None:
        add(owner, path)
        here = f"{path}{safe_get(owner, 'Name', '?')}/"
        for coll in ("Sketches", "Shapes", "HybridShapes") if body else ("HybridSketches", "HybridShapes"):
            for x in items(owner, coll):
                add(x, here)
        for sub in items(owner, "HybridBodies"):
            visit(sub, here, False)

    def items(owner: Any, coll: str) -> list[Any]:
        c = safe_get(owner, coll)
        return list(iter_collection(c)) if c is not None else []

    for b in items(part, "Bodies"):
        visit(b, "", True)
    for g in items(part, "HybridBodies"):
        visit(g, "", False)
    return found


@tool("session", tier="read")
def catia_new_elements(
    s: Session,
    mark: Annotated[
        bool, Field(description="true: remember the elements now (before a run); false: list those added since.")
    ] = False,
    document: DocName = None,
    max_items: Annotated[int, Field(ge=1, le=5000)] = 500,
) -> dict:
    """Elements a run added to the part: call with mark=true before the run, then with mark=false after it.

    Each new element comes with its path in the tree (body / geometrical set), type and state ('inactive' or
    'not up to date' when it did not build). Elements renamed or deleted meanwhile are not tracked.
    """
    doc = s.find_document(document) if document else s.active_document()
    if s.doc_kind(doc) != "part":
        raise DocumentError(f"{doc.Name} is not a part; open the part (or edit the component) first.")
    elements = part_elements(doc.Part)
    name = str(doc.Name)
    if mark:
        s.marks[name] = {e["element"] for e in elements}
        return {"ok": True, "document": name, "marked": len(elements)}
    if name not in s.marks:
        raise DocumentError(f"{name} was not marked: call catia_new_elements with mark=true before the run.")
    new = [e for e in elements if e["element"] not in s.marks[name]]
    out: dict[str, Any] = {
        "document": name,
        "count": len(new),
        "problems": sum(1 for e in new if "state" in e),
        "elements": new[:max_items],
    }
    if len(new) > max_items:
        out["truncated"] = f"{len(new) - max_items} more; raise max_items"
    return out


@tool("session", tier="write")
def catia_rename(
    s: Session,
    name: Annotated[str, Field(description="Current tree name.")],
    new_name: Annotated[str, Field(min_length=1)],
) -> dict:
    """Rename an object of the active part (feature, sketch, body, geometrical set...)."""
    _, part = s.part_doc()
    if s.name_taken(part, new_name):
        raise DocumentError(f"{new_name!r} already exists.")
    obj = s.find(part, name)
    obj.Name = new_name
    return {"ok": True, "name": str(obj.Name)}


@tool("session", tier="write", destructive=True)
def catia_delete(
    s: Session,
    names: Annotated[list[str], Field(min_length=1, description="Tree names to delete.")],
) -> dict:
    """Delete objects of the active part by tree name (children are deleted with them)."""
    doc, part = s.part_doc()
    objs = [s.find(part, n) for n in names]  # resolve all first: all-or-nothing on bad names
    s.delete(doc, objs)
    try:
        part.Update()
        updated = True
    except Exception:  # noqa: BLE001
        updated = False
    return {"ok": True, "deleted": names, "part_updated": updated}


@tool("script", tier="dangerous", destructive=True)
def catia_run_vbscript(
    s: Session,
    code: Annotated[
        str,
        Field(
            description="VBScript source defining 'Function CATMain()' (no parameters). "
            "Its return value is returned. CATIA is the global application object."
        ),
    ],
) -> dict:
    """Escape hatch: run arbitrary VBScript inside CATIA (needs CATIA_MCP_SAFETY=dangerous).

    Use only for automation that no dedicated tool covers.
    """
    result = s.app.SystemService.Evaluate(code, enums.SCRIPT_VBSCRIPT, "CATMain", [])
    if isinstance(result, tuple):
        result = list(result)
    elif result is not None and not isinstance(result, (str, int, float, bool)):
        result = repr(result)
    return {"ok": True, "result": result}
