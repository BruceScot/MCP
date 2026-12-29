"""CATIA simulator speaking MCP over stdio, for demos and end-to-end tests without CATIA.

It implements the catia-mcp tools the platform uses (same names and result shapes) on an
in-memory model. ``catia_run_macro`` does not interpret VBA: it recognises the KBE runtime
contract (KBE_TestMain(logPath, argText)) and, for macros that call KBE_AddPoint inside a
loop over ``Count``, creates points so that verification has something real to check.
"""

from __future__ import annotations

import ast
import base64
import json
import os
import re
import struct
import sys
import zlib
from pathlib import Path
from typing import Any

SERVER_INFO = {"name": "catia-mcp (simulator)", "version": "0.0-fake"}
TOOLS = {
    "catia_status": "Connect and report the CATIA release and open documents.",
    "catia_new_part": "Create a new part.",
    "catia_list_documents": "List open documents.",
    "catia_get_tree": "Specification tree of the active part.",
    "catia_list_parameters": "List parameters.",
    "catia_create_parameter": "Create a parameter.",
    "catia_new_geometrical_set": "Create a geometrical set.",
    "catia_gsd_point": "Create a point.",
    "catia_gsd_spline": "Spline through existing points.",
    "catia_update": "Update the active part.",
    "catia_measure_body": "Measure the in-work body.",
    "catia_measure": "Measure one element: volume, area, length, radius, centre of gravity, end points, plane normal, "
    "point xyz. For a point the result has 'point': its coordinates [x, y, z].",
    "catia_batch": "Run several tools.",
    "catia_run_macro": "Run a macro file.",
    "catia_run_program": "Run a compiled KBE program (.exe).",
    "catia_save_as": "Save the active document.",
    "catia_close_document": "Close the active document.",
    "catia_save": "Save the active document to its file.",
    "catia_open_document": "Open a saved document.",
    "catia_list_components": "Components of the active product with positions.",
    "catia_get_selection": "What the user has selected in CATIA (components give their instance name).",
    "catia_check_interference": "Assembly clash analysis between components.",
    "catia_measure_components": "Minimum distance between two components.",
    "catia_move_component": "Move a component relative to where it is.",
    "catia_get_properties": "Product properties of the active document or a component.",
    "catia_set_properties": "Set product properties.",
    "catia_screenshot": "Capture the active CATIA window.",
    "catia_analyze_part": "Analyse the design of the active part: features with key values, sets, parameters, measures.",
}
# group / tier as catia-mcp reports them in tools/list _meta
META = {
    "catia_status": ("session", "read"),
    "catia_new_part": ("documents", "write"),
    "catia_list_documents": ("documents", "read"),
    "catia_get_tree": ("session", "read"),
    "catia_list_parameters": ("parameters", "read"),
    "catia_create_parameter": ("parameters", "write"),
    "catia_new_geometrical_set": ("gsd", "write"),
    "catia_gsd_point": ("gsd", "write"),
    "catia_gsd_spline": ("gsd", "write"),
    "catia_update": ("session", "write"),
    "catia_measure_body": ("measure", "read"),
    "catia_measure": ("measure", "read"),
    "catia_batch": ("batch", "write"),
    "catia_run_macro": ("script", "macro"),
    "catia_run_program": ("script", "macro"),
    "catia_save_as": ("documents", "write"),
    "catia_close_document": ("documents", "write"),
    "catia_save": ("documents", "write"),
    "catia_open_document": ("documents", "write"),
    "catia_list_components": ("assembly", "read"),
    "catia_get_selection": ("session", "read"),
    "catia_check_interference": ("assembly", "read"),
    "catia_measure_components": ("measure", "read"),
    "catia_move_component": ("assembly", "write"),
    "catia_get_properties": ("properties", "read"),
    "catia_set_properties": ("properties", "write"),
    "catia_screenshot": ("view", "read"),
    "catia_analyze_part": ("measure", "read"),
}
SCHEMAS = {  # only where the platform looks at the schema
    "catia_run_program": {
        "path": {"type": "string"},
        "args": {"type": "array"},
        "log_path": {"type": "string"},
        "timeout_s": {"type": "number"},
        "stdin_b64": {"type": "string"},
        "env": {"type": "object"},
    }
}
SIMULATED = b"KBE-SIMULATED-PROGRAM\n"  # a program "compiled" by the platform's simulated compiler: then its source
CUBE = 10.0  # simulated components are 10 mm cubes; position = their minimum corner


def _gap(a: list[float], b: list[float]) -> float:
    """Signed gap between two cubes: > 0 apart, 0 touching, < 0 overlap depth."""
    gaps = [max(b[i] - a[i] - CUBE, a[i] - b[i] - CUBE) for i in range(3)]
    if all(g < 0 for g in gaps):
        return max(gaps)
    return sum(max(g, 0.0) ** 2 for g in gaps) ** 0.5


def _png(width: int, height: int, boxes: list[tuple[int, int, int, int]]) -> bytes:
    """A small top-view picture: light background, one dark rectangle per component."""
    rows = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            inside = any(x0 <= x < x1 and y0 <= y < y1 for x0, y0, x1, y1 in boxes)
            row += bytes((60, 90, 140) if inside else (236, 239, 244))
        rows.append(bytes(row))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b"")


class Sim:
    def __init__(self, workdir: Path):
        self.workdir = workdir
        self.docs: list[dict[str, Any]] = []
        self.active: dict[str, Any] | None = None
        self.n = 0
        # a small assembly for the assistant: Part1.1 and Part2.1 overlap by 2 mm in X
        self.components: dict[str, list[float]] = {"Part1.1": [0.0, 0.0, 0.0], "Part2.1": [8.0, 0.0, 0.0]}
        self.props: dict[str, dict[str, Any]] = {}
        self.selection: list[str] = ["Part2.1"]  # the designer has selected Part2.1 in the tree

    def _part(self) -> dict[str, Any]:
        if self.active is None:
            raise RuntimeError("No active document. Open or create a part first.")
        return self.active

    def _path(self, p: str) -> Path:
        q = Path(p)
        q = (self.workdir / q).resolve() if not q.is_absolute() else q.resolve()
        if self.workdir not in q.parents and q != self.workdir:
            raise RuntimeError(f"{q} is outside CATIA_MCP_WORKDIR")
        return q

    # tools ------------------------------------------------------------------
    def catia_status(self) -> dict:
        return {
            "connected": True,
            "catia": {"label": "V5R34 (simulator)"},
            "documents": [{"name": d["name"], "kind": "part"} for d in self.docs],
            "active_document": self.active["name"] if self.active else None,
        }

    def catia_new_part(self) -> dict:
        self.n += 1
        doc = {"name": f"Part{self.n}.CATPart", "sets": {}, "params": {}, "saved": False}
        self.docs.append(doc)
        self.active = doc
        return {"ok": True, "document": doc["name"]}

    def catia_list_documents(self) -> dict:
        return {"documents": [d["name"] for d in self.docs]}

    def catia_get_tree(self, max_items: int = 500, **_: Any) -> dict:
        d = self._part()
        sets = [
            {"name": n, "elements": [{"name": e, "type": "HybridShapePointCoord"} for e in els], "sets": []}
            for n, els in d["sets"].items()
        ]
        return {
            "document": d["name"],
            "kind": "part",
            "tree": {
                "part": d["name"],
                "main_body": "PartBody",
                "bodies": [{"name": "PartBody", "sketches": [], "features": []}],
                "geometrical_sets": sets,
            },
        }

    def catia_list_parameters(self, contains: str | None = None, **_: Any) -> dict:
        d = self._part()
        ps = [
            {"name": f"{d['name'][:-8]}\\{k}", "value": v, "type": "RealParam"}
            for k, v in d["params"].items()
            if not contains or contains.lower() in k.lower()
        ]
        return {"owner": d["name"], "matched": len(ps), "parameters": ps}

    def catia_create_parameter(self, name: str, kind: str, value: Any) -> dict:
        self._part()["params"][name] = f"{value}mm" if kind == "length" else str(value)
        return {"ok": True, "name": name}

    def catia_new_geometrical_set(self, name: str) -> dict:
        self._part()["sets"].setdefault(name, [])
        return {"ok": True, "name": name}

    def catia_gsd_point(self, x: float, y: float, z: float, name: str | None = None, geo_set: str | None = None) -> dict:
        d = self._part()
        s = d["sets"].setdefault(geo_set or "Geometrical Set.1", [])
        s.append(name or f"Point.{len(s) + 1}")
        d.setdefault("points", {})[s[-1]] = [float(x), float(y), float(z)]
        return {"ok": True, "name": s[-1]}

    def catia_gsd_spline(self, points: list[str], name: str | None = None, geo_set: str | None = None) -> dict:
        d = self._part()
        missing = [p for p in points if p not in d.get("points", {})]
        if missing:
            raise ValueError(f"no point named {missing[0]!r}")
        s = d["sets"].setdefault(geo_set or "Geometrical Set.1", [])
        s.append(name or f"Spline.{len(s) + 1}")
        return {"ok": True, "name": s[-1]}

    def catia_update(self, **_: Any) -> dict:
        self._part()
        return {"ok": True}

    def catia_measure_body(self, **_: Any) -> dict:
        self._part()
        return {"body": "PartBody", "volume_mm3": 0.0}

    def catia_measure(self, target: str, **_: Any) -> dict:
        xyz = self._part().get("points", {}).get(target)
        if xyz is None:
            raise ValueError(f"no element named {target!r} (the simulator measures points only)")
        return {"target": target, "point": xyz}

    def catia_batch(self, steps: list[dict], dry_run: bool = False, stop_on_error: bool = True) -> dict:
        results, failed = [], 0
        for i, st in enumerate(steps, 1):
            fn = getattr(self, st.get("tool", ""), None)
            if fn is None or st.get("tool") in ("catia_batch", "catia_run_macro"):
                return {
                    "ok": False,
                    "executed": 0,
                    "validation_errors": [{"step": i, "tool": st.get("tool"), "error": "unknown tool"}],
                }
            if dry_run:
                continue
            try:
                results.append({"step": i, "tool": st["tool"], "ok": True, "result": fn(**st.get("args", {}))})
            except Exception as exc:  # noqa: BLE001
                failed += 1
                results.append({"step": i, "tool": st["tool"], "ok": False, "error": str(exc)})
                if stop_on_error:
                    break
        return {"ok": failed == 0, "executed": len(results), "planned": len(steps), "failed": failed, "results": results}

    def catia_run_macro(
        self,
        path: str,
        function: str = "CATMain",
        args: list[str] | None = None,
        library_type: str = "file",
        module: str | None = None,
        log_path: str | None = None,
    ) -> dict:
        macro = self._path(path)
        if not macro.exists():
            raise RuntimeError(f"{macro} does not exist")
        log_file = self._path(log_path) if log_path else None
        args = [str(log_file) if a == "{log}" and log_file else a for a in (args or [])]
        src = (
            macro.read_bytes().decode("utf-8", "replace")
            if macro.read_bytes()[:3] == b"\xef\xbb\xbf"
            else macro.read_bytes().decode(sys.getdefaultencoding(), "replace")
        )
        argtext = args[1] if len(args) > 1 else ""
        inputs = dict(kv.split("=", 1) for kv in argtext.split(";") if "=" in kv)
        ok, error = True, None
        lines = self._simulate(src.split("End of KBE 函数库")[-1], inputs)
        if log_file:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            log_file.write_text("\r\n".join(lines) + "\r\n", encoding="utf-16")
        return {
            "macro": str(macro),
            "function": function,
            "ok": ok,
            "result": "",
            "error": error,
            "duration_s": 0.01,
            "log_path": str(log_file) if log_file else None,
            "log": "\n".join(lines) + "\n" if log_file else None,
        }

    def _simulate(self, user: str, inputs: dict[str, str]) -> list[str]:
        """Recognise the 'points in a geometrical set' pattern in VBA, C#, VB.NET or Python and apply it to the model."""
        lines = ["START"]
        form = re.search(r'Kbe\.ShowForm\s*\(\s*"([^"]*)"', user)
        if form:  # Kbe.ShowForm: a test run never shows the dialog; KBE_Cancel=1 means the user pressed Cancel
            if inputs.get("KBE_Cancel", "").strip().lower() in ("1", "true"):
                return [*lines, "CANCELLED", "END OK"]
            lines.append(f"FORM {form.group(1)}")
        lines += [f"STEP {s}" for s in re.findall(r'(?:KBE_|Kbe\.)[Ss]tep\s*\(?\s*"([^"]*)"', user)]
        try:
            part = self._part()
            if "AddPoint" in user or "add_point" in user:
                count = int(float(inputs.get("Count", "5")))
                m = re.search(r'n\s*<\s*1\)?:?\s*(?:Then\s+)?(?:KBE_|Kbe\.)[Ff]ail\s*\(?\s*"([^"]*)"', user)
                if m and count < 1:
                    raise RuntimeError(m.group(1))
                m = re.search(r'(?:GetOrCreateGeoSet|get_or_create_geoset)\(\s*\w+\s*,\s*"([^"]+)"', user)
                set_name = m.group(1) if m else "KBE_Points"
                m = re.search(r'"(\w+)"\s*[&+]\s*i\b', user) or re.search(r'"(\w+)%d"\s*%\s*i\b', user)
                prefix = m.group(1) if m else "Point."
                part["sets"].setdefault(set_name, []).extend(f"{prefix}{i}" for i in range(1, count + 1))
                for k in re.findall(r'(?:KBE_|Kbe\.)[Rr]esult\s*\(?\s*"(\w+)"\s*,\s*n\b', user):
                    lines.append(f"RESULT {k}={count}")
            lines.append("END OK")
        except Exception as exc:  # noqa: BLE001
            lines.append(f"ERROR step=[?] number=-1 source=sim desc={exc}")
        return lines

    def catia_run_program(
        self,
        path: str,
        args: list[str] | None = None,
        log_path: str | None = None,
        timeout_s: float = 600,
        stdin_b64: str | None = None,
        env: dict[str, str] | None = None,
    ) -> dict:
        exe = self._path(path)
        if not exe.exists() or exe.suffix.lower() not in (".exe", ".py"):
            raise RuntimeError(f"{exe} is not a program in the workdir")
        log_file = self._path(log_path) if log_path else None
        args = [str(log_file) if a == "{log}" and log_file else a for a in (args or [])]
        if stdin_b64:  # the platform's loader: the program comes on standard input
            data = base64.b64decode(stdin_b64)
            if not data.startswith(SIMULATED):
                raise RuntimeError("the simulator runs only programs from the platform's simulated compiler")
            user = data[len(SIMULATED) :].decode("utf-8")
        elif exe.suffix.lower() == ".py":  # a Python Automation script: the tool's code comes before the runtime
            user = exe.read_text(encoding="utf-8-sig").split("# ===================== KBE Python Runtime")[0]
        else:
            src_dir = exe.parent.parent / "src"
            user = "".join(p.read_text(encoding="utf-8-sig") for p in src_dir.glob("KbeTool.*")) if src_dir.is_dir() else ""
        argtext = args[1] if len(args) > 1 else ""
        lines = self._simulate(user, dict(kv.split("=", 1) for kv in argtext.split(";") if "=" in kv))
        asks = re.findall(r'Kbe\.Ask\(\s*"([^"]*)"', user)
        if asks and lines and lines[-1] == "END OK":  # like the runtime: ask the platform with this run's token
            answers = [self._ask(env or {}, q) for q in asks]
            lines[-1:-1] = [f"AI Q {q}" for q in asks] + [f"RESULT AiAnswer={a.splitlines()[0] if a else ''}" for a in answers]
        if log_file:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            log_file.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
        failed = any(x.startswith("ERROR") for x in lines)
        return {
            "program": str(exe),
            "ok": not failed,
            "exit_code": 1 if failed else 0,
            "stdout": "",
            "stderr": "",
            "duration_s": 0.01,
            "log_path": str(log_file) if log_file else None,
            "log": "\n".join(lines) + "\n" if log_file else None,
        }

    @staticmethod
    def _ask(env: dict[str, str], question: str) -> str:
        import urllib.request

        if not env.get("KBE_RUN_TOKEN"):
            raise RuntimeError("AI 功能只能在平台启动的运行中使用：没有运行令牌")
        req = urllib.request.Request(
            env["KBE_SERVER"].rstrip("/") + "/api/runtime/ask",
            data=json.dumps({"question": question, "context": ""}).encode("utf-8"),
            headers={"X-KBE-Run": env["KBE_RUN_TOKEN"], "Content-Type": "application/json"},
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=60) as r:
            status, _, text = r.read().decode("utf-8").partition("\n")
        if status != "OK":
            raise RuntimeError(text)
        return text.strip()

    def _comp(self, name: str) -> list[float]:
        if name not in self.components:
            raise RuntimeError(f"No component instance {name!r}. Instances: {list(self.components)}")
        return self.components[name]

    def catia_list_components(self) -> dict:
        return {
            "product": "Product1",
            "components": [
                {"instance": n, "part_number": n.split(".")[0], "position": {"origin": o}} for n, o in self.components.items()
            ],
        }

    def catia_analyze_part(self, **_: Any) -> dict:
        d = self._part()
        return {
            "document": d["name"],
            "part": d["name"].split(".")[0],
            "main_body": "PartBody",
            "bodies": [{"name": "PartBody", "features": [], "sketches": []}],
            "geometrical_sets": [
                {"name": n, "elements": [{"name": e, "type": "HybridShapePointCoord"} for e in els]}
                for n, els in d["sets"].items()
            ],
            "user_parameters": [{"name": k, "value": str(v)} for k, v in d.get("params", {}).items()],
            "relations": 0,
            "formulas": [],
            "dependencies": [],
            "creation_order": [e for els in d["sets"].values() for e in els],
            "feature_counts": {},
        }

    def catia_get_selection(self, details: bool = False) -> dict:
        items = [{"name": n, "type": "Product", "part_number": n.split(".")[0]} for n in self.selection if n in self.components]
        return {"document": "Product1.CATProduct", "count": len(items), "items": items}

    def catia_check_interference(self, clearance: float = 0.0, **_: Any) -> dict:
        names = list(self.components)
        items = []
        for i, a in enumerate(names):
            for b in names[i + 1 :]:
                g = _gap(self.components[a], self.components[b])
                kind = "clash" if g < 0 else "contact" if g == 0 else "clearance" if g < clearance else None
                if kind:
                    items.append({"type": kind, "value_mm": round(g, 4), "first": a, "second": b})
        counts = {k: sum(1 for i in items if i["type"] == k) for k in ("clash", "contact", "clearance")}
        return {"ok": True, "total": len(items), "counts": counts, "conflicts": items}

    def catia_measure_components(self, instance1: str, instance2: str, **_: Any) -> dict:
        g = _gap(self._comp(instance1), self._comp(instance2))
        return {"a": [instance1, None], "b": [instance2, None], "distance_mm": round(max(g, 0.0), 6)}

    def catia_move_component(self, instance: str, translation: list[float] | None = None, angle: float = 0.0, **_: Any) -> dict:
        o = self._comp(instance)
        before = list(o)
        if angle:
            raise RuntimeError("the simulator only translates components")
        self.components[instance] = [a + b for a, b in zip(o, translation or [0, 0, 0], strict=True)]
        return {"ok": True, "instance": instance, "before": {"origin": before}, "after": {"origin": self.components[instance]}}

    def catia_get_properties(self, instance: str | None = None) -> dict:
        key = instance or (self.active["name"] if self.active else "Product1")
        return {"product": key, "part_number": key.split(".")[0], **self.props.get(key, {})}

    def catia_set_properties(self, instance: str | None = None, **values: Any) -> dict:
        key = instance or (self.active["name"] if self.active else "Product1")
        changed = {k: v for k, v in values.items() if v is not None}
        if not changed:
            raise RuntimeError("Nothing to set.")
        self.props.setdefault(key, {}).update(changed)
        return {"ok": True, "product": key, "changed": changed}

    def catia_screenshot(self, **_: Any) -> dict:
        scale, w, h = 6, 240, 150
        boxes = [
            (int(20 + o[0] * scale), int(40 + o[1] * scale), int(20 + (o[0] + CUBE) * scale), int(40 + (o[1] + CUBE) * scale))
            for o in self.components.values()
        ]
        return {"__image__": base64.b64encode(_png(w, h, boxes)).decode("ascii")}

    def catia_save_as(self, path: str, document: str | None = None, overwrite: bool = False) -> dict:
        d = self._part()
        p = self._path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"simulated_part": d}, ensure_ascii=False), encoding="utf-8")
        d["saved"], d["path"] = True, str(p)
        return {"ok": True, "path": str(p), "document": d["name"]}

    def catia_save(self, document: str | None = None) -> dict:
        d = self._part()
        if not d.get("path"):
            raise RuntimeError(f"{d['name']} has never been saved. Use catia_save_as with a path.")
        return self.catia_save_as(d["path"])

    def catia_open_document(self, path: str) -> dict:
        p = self._path(path)
        if not p.is_file():
            raise RuntimeError(f"{p} does not exist")
        d = json.loads(p.read_text(encoding="utf-8"))["simulated_part"]
        d["saved"], d["path"] = True, str(p)
        self.docs.append(d)
        self.active = d
        return {"ok": True, "document": d["name"], "kind": "part"}

    def catia_close_document(self, document: str | None = None, discard_changes: bool = False) -> dict:
        d = self._part()
        if not d["saved"] and not discard_changes:
            raise RuntimeError(f"{d['name']} has unsaved changes.")
        self.docs.remove(d)
        self.active = self.docs[-1] if self.docs else None
        return {"ok": True, "closed": d["name"]}


# generated tool modules under test (CATIA_MCP_EXTRA_TOOLS, see catia-mcp registry._load_extra): name -> params
EXTRA: dict[str, list[str]] = {}


def load_extra(folder: str) -> None:
    """Register the @tool functions of every gen_*.py by reading their source (the code itself is not run).
    A call answers with the geometrical-set pattern when the tool reads HybridShapes, otherwise with its arguments."""
    for path in sorted(Path(folder).glob("gen_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for fn in tree.body:
            if not isinstance(fn, ast.FunctionDef) or not fn.name.startswith("catia_"):
                continue
            deco = next((d for d in fn.decorator_list if isinstance(d, ast.Call) and getattr(d.func, "id", "") == "tool"), None)
            if deco is None:
                continue
            group = deco.args[0].value if deco.args and isinstance(deco.args[0], ast.Constant) else "gsd"
            tier = next((k.value.value for k in deco.keywords if k.arg == "tier"), "write")
            TOOLS[fn.name] = (ast.get_docstring(fn) or fn.name).splitlines()[0]
            META[fn.name] = (group, tier)
            EXTRA[fn.name] = [a.arg for a in fn.args.args[1:]]
            if "HybridShapes" in ast.get_source_segment(path.read_text(encoding="utf-8"), fn):
                EXTRA[fn.name].append("__geoset__")


def call_extra(sim: Sim, name: str, args: dict[str, Any]) -> dict:
    params = EXTRA[name]
    unknown = [k for k in args if k not in params]
    if unknown:
        raise RuntimeError(f"unexpected arguments {unknown}")
    if "__geoset__" in params:
        key = next((k for k in params if "set" in k.lower()), None)
        sets = sim._part()["sets"]
        set_name = args.get(key or "", "")
        if set_name not in sets:
            raise RuntimeError(f"Object {set_name!r} not found")
        return {key: set_name, "count": len(sets[set_name]), "names": list(sets[set_name])}
    return {"ok": True, "tool": name, "args": args}


def _result(rid: Any, result: Any) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def handle(sim: Sim, msg: dict[str, Any]) -> dict | None:
    method, rid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if method == "initialize":
        return _result(
            rid,
            {
                "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
                "instructions": "CATIA simulator",
            },
        )
    if method == "tools/list":
        return _result(
            rid,
            {
                "tools": [
                    {
                        "name": n,
                        "description": d,
                        "inputSchema": {"type": "object", "properties": SCHEMAS.get(n, {})},
                        "annotations": {
                            "title": n.removeprefix("catia_").replace("_", " "),
                            "readOnlyHint": META[n][1] == "read",
                        },
                        "_meta": {"catia-mcp/group": META[n][0], "catia-mcp/tier": META[n][1]},
                    }
                    for n, d in TOOLS.items()
                ]
            },
        )
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if name not in TOOLS:
            return _result(rid, {"content": [{"type": "text", "text": f"unknown tool {name}"}], "isError": True})
        try:
            out = call_extra(sim, name, args) if name in EXTRA else getattr(sim, name)(**args)
            if isinstance(out, dict) and "__image__" in out:  # like catia-mcp's catia_screenshot (MCP image content)
                return _result(
                    rid, {"content": [{"type": "image", "data": out["__image__"], "mimeType": "image/png"}], "isError": False}
                )
            return _result(
                rid,
                {
                    "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
                    "structuredContent": out,
                    "isError": False,
                },
            )
        except Exception as exc:  # noqa: BLE001
            return _result(rid, {"content": [{"type": "text", "text": f"{name} failed: {exc}"}], "isError": True})
    if method == "ping":
        return _result(rid, {})
    if rid is not None:
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"unknown method {method}"}}
    return None


def main() -> None:
    sim = Sim(Path(os.environ.get("CATIA_MCP_WORKDIR", ".")).resolve())
    if os.environ.get("CATIA_MCP_EXTRA_TOOLS"):
        load_extra(os.environ["CATIA_MCP_EXTRA_TOOLS"])
    stdin = sys.stdin.buffer
    out = sys.stdout.buffer
    for line in stdin:
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        reply = handle(sim, msg)
        if reply is not None:
            out.write((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))
            out.flush()


if __name__ == "__main__":
    main()
