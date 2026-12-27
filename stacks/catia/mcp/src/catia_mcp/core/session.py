"""A connected CATIA session plus the helpers every tool needs.

All methods run on the apartment thread (see ``com.Apartment``).
"""

from __future__ import annotations

import difflib
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..config import Config
from . import enums
from .com import ComProxy, RetryPolicy, describe_exception, unwrap
from .errors import CatiaNotAvailableError, DocumentError, SafetyError

log = logging.getLogger(__name__)

TMP_SET_NAME = "__mcp_tmp__"

# VBScript snippets run inside CATIA through SystemService.Evaluate. They exist
# because several CATIA methods declare an *input* array that they write into
# (GetCOG, GetPointsOnCurve, GetPlane, Position.GetComponents...). A late-bound
# Python call passes a copy, so CATIA fills the copy and Python reads back the
# zeros it sent. VBScript passes the array by reference, so it works there.
_VBS_ARRAY_CALL = """
Function CATMain(obj)
  Dim c({upper})
  obj.{method} c
  CATMain = c
End Function
"""


def type_name(obj: Any) -> str:
    """Automation interface name of a COM object ('Pad', 'Sketch', 'HybridBody'...)."""
    o = unwrap(obj)
    try:
        return str(o._oleobj_.GetTypeInfo().GetDocumentation(-1)[0])
    except Exception:  # noqa: BLE001 - fakes / objects without typeinfo
        return getattr(o, "_type_name", type(o).__name__)


def safe_get(obj: Any, attr: str, default: Any = None) -> Any:
    try:
        return getattr(obj, attr)
    except Exception:  # noqa: BLE001
        return default


def _has(obj: Any, attr: str) -> bool:
    try:
        getattr(obj, attr)
        return True
    except Exception:  # noqa: BLE001
        return False


def iter_collection(coll: Any) -> Iterator[Any]:
    """CATIA collections are 1-based and expose Count/Item."""
    for i in range(1, int(coll.Count) + 1):
        yield coll.Item(i)


class Session:
    def __init__(self, app: Any, cfg: Config, policy: RetryPolicy):
        self.app = app
        self.cfg = cfg
        self.policy = policy
        # (product document name, part document): the component part that part tools work on while that product is
        # the active document - CATIA's "edit a component in its assembly" (catia_add_new_part, catia_edit_component)
        self.editing: tuple[str, Any] | None = None
        # document name -> elements of its part when marked (catia_new_elements): what a run added is listed later
        self.marks: dict[str, set[str]] = {}
        # per part (core/containers.py): number of this session's containers, the body / set the user put in work with
        # a tool, the body last built in
        self.runs: dict[str, str] = {}
        self.chosen_body: dict[str, str] = {}
        self.chosen_set: dict[str, str] = {}
        self.last_body: dict[str, str] = {}

    # ------------------------------------------------------------------ connect
    @classmethod
    def connect(cls, cfg: Config) -> Session:
        if cfg.offline:
            raise CatiaNotAvailableError(
                "CATIA_MCP_OFFLINE is set: the server never attaches to CATIA.",
                hint="Unset CATIA_MCP_OFFLINE on a machine with a licensed CATIA V5.",
            )
        try:
            import pythoncom  # type: ignore[import-not-found]
            import pywintypes  # type: ignore[import-not-found]
            import win32com.client.dynamic as dynamic  # type: ignore[import-not-found]
        except ImportError as exc:
            raise CatiaNotAvailableError(
                "pywin32 is not installed (CATIA automation is Windows-only).",
                hint="Run the server on the Windows machine where CATIA V5 is installed: pip install pywin32",
            ) from exc

        policy = RetryPolicy(cfg.busy_timeout)
        raw_app = None
        # Always late-bound (dynamic) dispatch: never touches the gen_py cache,
        # whose stale entries make methods "disappear" after CATIA upgrades.
        try:
            clsid = pywintypes.IID("CATIA.Application")
            unk = pythoncom.GetActiveObject(clsid)
            raw_app = dynamic.Dispatch(unk.QueryInterface(pythoncom.IID_IDispatch))
            log.info("Attached to running CATIA")
        except Exception as exc:  # noqa: BLE001
            if not cfg.start_catia:
                raise CatiaNotAvailableError(
                    f"No running CATIA found ({describe_exception(exc)}).",
                    hint="Start CATIA V5 first and wait until it has finished loading. If CATIA is running, CATIA "
                    "and KBE Bridge were started with different privileges (one 'Run as administrator', the other "
                    "not) or as different Windows users: start both the same way. "
                    "未找到运行中的 CATIA：请先启动 CATIA 并等待加载完成；若 CATIA 已在运行，说明 CATIA 与 KBE Bridge "
                    "的启动权限不同（一个“以管理员身份运行”、一个不是）或不是同一个 Windows 用户，"
                    "请用相同方式启动两者。",
                ) from exc
            try:
                raw_app = dynamic.Dispatch("CATIA.Application")
                log.info("Started CATIA")
            except Exception as exc2:  # noqa: BLE001
                raise CatiaNotAvailableError(
                    f"Could not start CATIA ({describe_exception(exc2)}).",
                    hint="Register CATIA as a COM server once: run 'cnext.exe /regserver' "
                    "as administrator from CATIA's ...\\win_b64\\code\\bin folder.",
                ) from exc2
        app = ComProxy(raw_app, policy)
        try:
            app.Visible = True
        except Exception:  # noqa: BLE001
            pass
        if cfg.hide_dialogs:
            try:
                # Suppress file alert boxes that would otherwise block every call.
                app.DisplayFileAlerts = False
            except Exception:  # noqa: BLE001
                log.debug("DisplayFileAlerts not settable")
        return cls(app, cfg, policy)

    # ------------------------------------------------------------------ info
    def version(self) -> dict[str, Any]:
        sc = safe_get(self.app, "SystemConfiguration")
        info: dict[str, Any] = {}
        for key in ("Version", "Release", "ServicePack", "OperatingSystem"):
            info[key.lower()] = safe_get(sc, key) if sc is not None else None
        rel = info.get("release")
        if info.get("version") == 5 and isinstance(rel, int):
            info["label"] = f"V5R{rel}" + (f" SP{info['servicepack']}" if info.get("servicepack") is not None else "")
            if rel >= 26:
                info["label"] += f" (V5-6R{2016 + rel - 26})"
        return info

    # ------------------------------------------------------------------ documents
    @staticmethod
    def doc_kind(doc: Any) -> str:
        name = str(safe_get(doc, "Name", "")).lower()
        for ext, kind in ((".catpart", "part"), (".catproduct", "product"), (".catdrawing", "drawing")):
            if name.endswith(ext):
                return kind
        if _has(doc, "Part"):
            return "part"
        if _has(doc, "Sheets"):
            return "drawing"
        if _has(doc, "Product"):
            return "product"
        return "other"

    def active_document(self) -> Any:
        try:
            if int(self.app.Documents.Count) == 0:
                raise DocumentError("No document is open.", hint="Use catia_new_part / catia_open_document.")
            return self.app.ActiveDocument
        except DocumentError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise DocumentError(
                f"No active document ({describe_exception(exc)}).",
                hint="Use catia_new_part / catia_open_document, or catia_activate_document.",
            ) from exc

    def find_document(self, name: str) -> Any:
        for doc in iter_collection(self.app.Documents):
            if str(doc.Name).lower() == name.lower() or str(safe_get(doc, "FullName", "")).lower() == name.lower():
                return doc
        names = [str(d.Name) for d in iter_collection(self.app.Documents)]
        raise DocumentError(f"Document {name!r} is not open.", hint=f"Open documents: {names}")

    def require(self, kind: str, doc_name: str | None = None) -> Any:
        doc = self.find_document(doc_name) if doc_name else self.active_document()
        actual = self.doc_kind(doc)
        if kind == "part" and actual == "product" and not doc_name and self.editing:
            product, part_doc = self.editing
            if product == str(doc.Name):
                return part_doc
        if kind == "part" and actual == "product" and not doc_name:
            # The designer double-clicked a part in the assembly: ActiveEditor.ActiveObject is that part
            # (to be verified on V5R34, see docs/M0_POC.md).
            obj = safe_get(safe_get(self.app, "ActiveEditor"), "ActiveObject")
            part_doc = safe_get(obj, "Parent")
            if obj is not None and _has(obj, "HybridBodies") and part_doc is not None and _has(part_doc, "Part"):
                return part_doc
        if actual != kind:
            raise DocumentError(
                f"{'Document ' + repr(doc_name) if doc_name else 'The active document'} "
                f"({doc.Name}) is a {actual}, this tool needs a {kind}.",
                hint="Activate the right document with catia_activate_document"
                + (", or edit a component part with catia_edit_component." if actual == "product" else "."),
            )
        return doc

    def part_doc(self, doc_name: str | None = None) -> tuple[Any, Any]:
        doc = self.require("part", doc_name)
        return doc, doc.Part

    def product_doc(self, doc_name: str | None = None) -> tuple[Any, Any]:
        doc = self.require("product", doc_name)
        return doc, doc.Product

    # ------------------------------------------------------------------ objects
    def iter_part_objects(self, part: Any) -> Iterator[tuple[str, Any, str]]:
        """(container path, object, category) for everything addressable by name."""
        for body in iter_collection(part.Bodies):
            bname = str(body.Name)
            yield "", body, "body"
            for sk in iter_collection(body.Sketches):
                yield bname, sk, "sketch"
            for sh in iter_collection(body.Shapes):
                yield bname, sh, "shape"
            hbs = safe_get(body, "HybridBodies")
            if hbs is not None:
                for hb in iter_collection(hbs):
                    yield from self._iter_hybrid_body(hb, bname)
        for hb in iter_collection(part.HybridBodies):
            yield from self._iter_hybrid_body(hb, "")

    def _iter_hybrid_body(self, hb: Any, parent: str) -> Iterator[tuple[str, Any, str]]:
        path = f"{parent}/{hb.Name}" if parent else str(hb.Name)
        yield parent, hb, "geometrical_set"
        for sh in iter_collection(hb.HybridShapes):
            yield path, sh, "hybrid_shape"
        sks = safe_get(hb, "HybridSketches")
        if sks is not None:
            for sk in iter_collection(sks):
                yield path, sk, "sketch"
        for sub in iter_collection(hb.HybridBodies):
            yield from self._iter_hybrid_body(sub, path)

    def find(self, part: Any, name: str) -> Any:
        """Object of the part by its tree name (Pad.1, Sketch.2, 'Geometrical Set.1'...)."""
        try:
            obj = part.FindObjectByName(name)
            if obj is not None:
                return obj
        except Exception:  # noqa: BLE001 - fall back to a tree walk
            pass
        names = []
        for _, obj, _ in self.iter_part_objects(part):
            if str(obj.Name) == name:
                return obj
            names.append(str(obj.Name))
        # assistant log 12-26: 'Point.327' was asked for, the part has 'Plane.327'; the model filed a capability
        # request instead of asking the user
        close = difflib.get_close_matches(name, names, n=3, cutoff=0.6)
        hint = (
            f"Similar names: {', '.join(close)}. Ask the user which one is meant."
            if close
            else "Use catia_get_tree to list names, or ask the user."
        )
        raise DocumentError(f"No object named {name!r} in {part.Name}.", hint=hint)

    def name_taken(self, part: Any, name: str) -> bool:
        try:
            self.find(part, name)
            return True
        except DocumentError:
            return False

    def free_name(self, part: Any, base: str) -> str:
        """The first of base.1, base.2, ... that no element has."""
        i = 1
        while self.name_taken(part, f"{base}.{i}"):
            i += 1
        return f"{base}.{i}"

    def ref(self, part: Any, obj: Any) -> Any:
        return part.CreateReferenceFromObject(obj)

    def delete(self, doc: Any, obj: Any) -> None:
        """Delete one object or a list. A part edited inside an assembly (12-20 field log): the part document's
        Selection.Delete fails there ('The method Delete failed'), the active (product) document's works."""
        self._on_selection(doc, obj, lambda sel: sel.Delete())

    def hide(self, doc: Any, obj: Any, show: bool = False) -> None:
        """Hide (or show) one object or a list: construction elements are kept hidden, not deleted."""
        self._on_selection(doc, obj, lambda sel: sel.VisProperties.SetShow(0 if show else 1))

    def _on_selection(self, doc: Any, obj: Any, act: Any) -> None:
        objs = obj if isinstance(obj, list) else [obj]
        docs = [doc]
        active = safe_get(self.app, "ActiveDocument")
        if active is not None and active is not doc:
            docs.append(active)
        error: Exception | None = None
        for d in docs:
            sel = d.Selection
            try:
                sel.Clear()
                for o in objs:
                    sel.Add(o)
                act(sel)
                return
            except Exception as exc:  # noqa: BLE001 - try the next document's selection
                error = error or exc
            finally:
                try:
                    sel.Clear()
                except Exception:  # noqa: BLE001
                    pass
        raise error  # type: ignore[misc]

    @staticmethod
    def _is_body(obj: Any) -> bool:
        return _has(obj, "Shapes") and _has(obj, "Sketches")

    def _body_of_in_work(self, part: Any) -> Any:
        try:
            obj = part.InWorkObject
            for _ in range(4):
                if self._is_body(obj):
                    return obj
                if _has(obj, "Bodies"):  # reached the Part
                    break
                obj = obj.Parent
        except Exception:  # noqa: BLE001
            pass
        return None

    def work_body(self, part: Any) -> Any:
        """The in-work body; when a wireframe element or set is in work, the body last built in, else PartBody."""
        from .containers import last_body

        return self._body_of_in_work(part) or last_body(self, part) or part.MainBody

    def ensure_work_body(self, part: Any, new_solid: bool = False) -> Any:
        """Put the body the next solid feature goes to in work: work_body for an operation on an existing solid
        (pocket, fillet...), containers.solid_body for a new solid."""
        from .containers import key, solid_body

        in_work = self._body_of_in_work(part)
        body = solid_body(self, part, in_work) if new_solid else self.work_body(part)
        if in_work is None or str(in_work.Name) != str(body.Name):
            part.InWorkObject = body
        self.last_body[key(part)] = str(body.Name)
        return body

    # ------------------------------------------------------------------ measuring
    def spa(self, doc: Any) -> Any:
        return doc.GetWorkbench("SPAWorkbench")

    def vbs(self, code: str, *args: Any) -> Any:
        """Evaluate a VBScript function CATMain(args...) inside CATIA."""
        return self.app.SystemService.Evaluate(code, enums.SCRIPT_VBSCRIPT, "CATMain", list(args))

    def vbs_array(self, obj: Any, method: str, size: int) -> tuple[float, ...]:
        """Call ``obj.method(arr)`` where CATIA fills ``arr`` (size elements)."""
        result = self.vbs(_VBS_ARRAY_CALL.format(upper=size - 1, method=method), obj)
        return tuple(float(v) for v in result)

    def volume_mm3(self, doc: Any, part: Any, body: Any) -> float | None:
        try:
            m = self.spa(doc).GetMeasurable(self.ref(part, body))
            return float(m.Volume) * self.cfg.volume_scale
        except Exception:  # noqa: BLE001 - an empty body has nothing to measure
            return None

    @contextmanager
    def temp_points(self, doc: Any, part: Any, points: list[tuple[float, float, float]]) -> Iterator[list[Any]]:
        """Temporary 3D points (as references) in a scratch geometrical set.

        Adding a geometrical set changes the part's in-work object; it is
        restored afterwards so the next feature lands in the right body.
        """
        in_work = safe_get(part, "InWorkObject")
        hb = part.HybridBodies.Add()
        try:
            hb.Name = TMP_SET_NAME
            hsf = part.HybridShapeFactory
            refs = []
            for x, y, z in points:
                p = hsf.AddNewPointCoord(float(x), float(y), float(z))
                hb.AppendHybridShape(p)
                part.UpdateObject(p)
                refs.append(self.ref(part, p))
            yield refs
        finally:
            try:
                self.delete(doc, hb)
            except Exception as exc:  # noqa: BLE001
                log.warning("Could not remove scratch set: %s", describe_exception(exc))
            if in_work is not None:
                try:
                    part.InWorkObject = in_work
                except Exception:  # noqa: BLE001
                    pass

    # ------------------------------------------------------------------ files
    def check_path(self, path: str, *, for_write: bool, overwrite: bool = False) -> Path:
        p = Path(path)
        root = self.cfg.workdir
        if not p.is_absolute():
            if root is None:
                raise SafetyError(
                    f"Path {path!r} is relative.",
                    hint="Give an absolute Windows path, or set CATIA_MCP_WORKDIR to resolve relative paths.",
                )
            p = root / p
        p = p.resolve()
        if root is not None and root != p and root not in p.parents:
            raise SafetyError(f"{p} is outside CATIA_MCP_WORKDIR ({root}).")
        if for_write:
            if p.exists() and not overwrite:
                raise SafetyError(f"{p} already exists.", hint="Pass overwrite=true (needs the 'dangerous' tier).")
            if p.exists() and overwrite and not self.cfg.tier_allows("dangerous"):
                raise SafetyError("Overwriting files needs CATIA_MCP_SAFETY=dangerous.")
            p.parent.mkdir(parents=True, exist_ok=True)
        elif not p.exists():
            raise SafetyError(f"{p} does not exist.")
        return p
