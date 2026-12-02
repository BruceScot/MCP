"""CATIA simulator speaking MCP over stdio, for demos and end-to-end tests without CATIA.

It implements the catia-mcp tools the platform uses (same names and result shapes) on an
in-memory model. ``catia_run_macro`` does not interpret VBA: it recognises the KBE runtime
contract (KBE_TestMain(logPath, argText)) and, for macros that call KBE_AddPoint inside a
loop over ``Count``, creates points so that verification has something real to check.
"""

from __future__ import annotations

import json
import os
import re
import sys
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
    "catia_update": "Update the active part.",
    "catia_measure_body": "Measure the in-work body.",
    "catia_batch": "Run several tools.",
    "catia_run_macro": "Run a macro file.",
    "catia_run_program": "Run a compiled KBE program (.exe).",
    "catia_save_as": "Save the active document.",
    "catia_close_document": "Close the active document.",
}


class Sim:
    def __init__(self, workdir: Path):
        self.workdir = workdir
        self.docs: list[dict[str, Any]] = []
        self.active: dict[str, Any] | None = None
        self.n = 0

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
        return {"ok": True, "name": s[-1]}

    def catia_update(self, **_: Any) -> dict:
        self._part()
        return {"ok": True}

    def catia_measure_body(self, **_: Any) -> dict:
        self._part()
        return {"body": "PartBody", "volume_mm3": 0.0}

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
        """Recognise the 'points in a geometrical set' pattern in VBA, C# or VB.NET and apply it to the model."""
        lines = ["START"]
        lines += [f"STEP {s}" for s in re.findall(r'(?:KBE_|Kbe\.)Step\s*\(?\s*"([^"]*)"', user)]
        try:
            part = self._part()
            if "AddPoint" in user:
                count = int(float(inputs.get("Count", "5")))
                m = re.search(r'GetOrCreateGeoSet\(\s*\w+\s*,\s*"([^"]+)"', user)
                set_name = m.group(1) if m else "KBE_Points"
                m = re.search(r'"(\w+)"\s*[&+]\s*i\b', user)
                prefix = m.group(1) if m else "Point."
                part["sets"].setdefault(set_name, []).extend(f"{prefix}{i}" for i in range(1, count + 1))
                for k in re.findall(r'(?:KBE_|Kbe\.)Result\s*\(?\s*"(\w+)"\s*,\s*n\b', user):
                    lines.append(f"RESULT {k}={count}")
            lines.append("END OK")
        except Exception as exc:  # noqa: BLE001
            lines.append(f"ERROR step=[?] number=-1 source=sim desc={exc}")
        return lines

    def catia_run_program(
        self, path: str, args: list[str] | None = None, log_path: str | None = None, timeout_s: float = 600
    ) -> dict:
        exe = self._path(path)
        if not exe.exists() or exe.suffix.lower() != ".exe":
            raise RuntimeError(f"{exe} is not a program in the workdir")
        log_file = self._path(log_path) if log_path else None
        args = [str(log_file) if a == "{log}" and log_file else a for a in (args or [])]
        src_dir = exe.parent.parent / "src"
        user = "".join(p.read_text(encoding="utf-8-sig") for p in src_dir.glob("KbeTool.*")) if src_dir.is_dir() else ""
        argtext = args[1] if len(args) > 1 else ""
        lines = self._simulate(user, dict(kv.split("=", 1) for kv in argtext.split(";") if "=" in kv))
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

    def catia_save_as(self, path: str, document: str | None = None, overwrite: bool = False) -> dict:
        d = self._part()
        p = self._path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"simulated_part": d}, ensure_ascii=False), encoding="utf-8")
        d["saved"] = True
        return {"ok": True, "path": str(p), "document": d["name"]}

    def catia_close_document(self, document: str | None = None, discard_changes: bool = False) -> dict:
        d = self._part()
        if not d["saved"] and not discard_changes:
            raise RuntimeError(f"{d['name']} has unsaved changes.")
        self.docs.remove(d)
        self.active = self.docs[-1] if self.docs else None
        return {"ok": True, "closed": d["name"]}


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
                    {"name": n, "description": d, "inputSchema": {"type": "object", "properties": {}}} for n, d in TOOLS.items()
                ]
            },
        )
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if name not in TOOLS:
            return _result(rid, {"content": [{"type": "text", "text": f"unknown tool {name}"}], "isError": True})
        try:
            out = getattr(sim, name)(**args)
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
