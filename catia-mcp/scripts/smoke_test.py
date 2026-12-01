"""Live acceptance test on a real CATIA V5 (run it once per CATIA release, e.g. R34).

    python scripts/smoke_test.py [--out C:\\temp\\catia_mcp_smoke] [--keep-open]

Builds a small part through the same tool functions the MCP server exposes and
checks results that have an exact expected value:

  * 80 x 50 x 20 mm block            -> 80 000 mm3   (validates CATIA_MCP_VOLUME_SCALE)
  * through hole d10                 -> -1 570.796 mm3
  * edge list + fillet by edge token -> proximity tokens resolve on this release
  * offset plane, parameter edit, formula, STEP export, screenshot
  * fully constrained sketch (DOF 0), sketch dimension driving a pad, constraint rollback

Prints one line per check and writes report.json next to the exported files.
Exit code 0 only if every check passed. CATIA must be running (or startable).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
import time
import traceback
from pathlib import Path

from catia_mcp.config import Config
from catia_mcp.core.com import Apartment
from catia_mcp.core.session import Session
from catia_mcp.registry import load_all


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path(tempfile.gettempdir()) / "catia_mcp_smoke")
    ap.add_argument("--keep-open", action="store_true", help="leave the test part open in CATIA")
    args = ap.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)

    cfg = Config.from_env()
    cfg.safety = "dangerous"  # the test cleans up after itself
    cfg.workdir = out
    tools = load_all()
    report: dict = {"checks": []}

    def run(s: Session) -> None:
        def t(tool: str, **kw):
            # `tool`, not `name`: most tools take a `name=` argument, and a
            # parameter called `name` here made every such call raise
            # "got multiple values for argument 'name'".
            spec = tools[tool]
            return spec.fn(s, **spec.validate(kw))

        def check(label: str, fn) -> None:
            t0 = time.perf_counter()
            try:
                ok, info = fn()
            except Exception as exc:  # noqa: BLE001
                ok, info = False, f"{type(exc).__name__}: {exc}"
                traceback.print_exc()
            ms = int((time.perf_counter() - t0) * 1000)
            report["checks"].append({"check": label, "ok": ok, "info": info, "ms": ms})
            print(f"[{'PASS' if ok else 'FAIL'}] {label} ({ms} ms): {info}", flush=True)

        def close_enough(a, b, tol=1e-3):
            return a is not None and math.isclose(a, b, rel_tol=tol, abs_tol=tol)

        status = t("catia_status")
        report["catia"] = status["catia"]
        print("CATIA:", status["catia"], flush=True)
        check("diagnose", lambda: (True, t("catia_diagnose")["checks"]))
        check("new part", lambda: (t("catia_new_part", part_number="McpSmoke")["ok"], "created"))

        def block():
            t(
                "catia_create_sketch",
                support="xy",
                name="BaseSketch",
                elements=[{"type": "rectangle", "x": 0, "y": 0, "width": 80, "height": 50, "centered": True}],
            )
            r = t("catia_pad", sketch="BaseSketch", length=20, name="Block")
            after = r["volume_mm3"]["after"]
            hint = (
                ""
                if close_enough(after, 80000)
                else (
                    f" -> expected 80000; set CATIA_MCP_VOLUME_SCALE={cfg.volume_scale * 80000 / after:g}"
                    if after
                    else ""
                )
            )
            return close_enough(after, 80000) and r["verified"], f"volume {after}{hint}"

        check("pad 80x50x20 = 80000 mm3", block)

        def hole():
            r = t("catia_hole", face="face@0,0,20", point=[20, 10, 20], diameter=10, name="Bore")
            delta = r["volume_mm3"]["delta"]
            return close_enough(delta, -math.pi * 25 * 20, 1e-2), f"delta {delta} (expected -1570.796)"

        check("through hole d10 via face token", hole)

        def edges():
            r = t("catia_list_edges", limit=50)
            tok = next(e["token"] for e in r["edges"] if "token" in e and math.isclose(e.get("length_mm", 0), 80))
            f = t("catia_fillet", edges=[tok], radius=3, name="EdgeR3")
            return f["verified"], f"{r['total']} edges, filleted {tok}, delta {f['volume_mm3']['delta']}"

        check("list edges + fillet by token", edges)
        check("measure body", lambda: (True, t("catia_measure_body", density_kg_m3=7850)))

        def plane_and_pocket():
            t("catia_gsd_plane_offset", reference="xy", offset=20, name="TopPlane")
            t("catia_set_in_work", name="EdgeR3")
            t(
                "catia_create_sketch",
                support="TopPlane",
                name="SlotSketch",
                elements=[{"type": "rectangle", "x": -30, "y": -5, "width": 20, "height": 10}],
            )
            r = t("catia_pocket", sketch="SlotSketch", depth=5, name="Slot")
            return close_enough(r["volume_mm3"]["delta"], -1000, 1e-2), f"delta {r['volume_mm3']['delta']}"

        check("offset plane + pocket 20x10x5", plane_and_pocket)

        def params():
            r = t("catia_set_parameter", name="Block\\FirstLimit\\Length", value="25mm")
            return r["new"].startswith("25"), r

        check("set parameter (pad length 25mm)", params)

        def formula():
            t("catia_create_parameter", name="Depth", kind="length", value=6)
            r = t("catia_create_formula", target="Slot\\FirstLimit\\Depth", expression="Depth")
            return r["value"].startswith("6"), r

        check("user parameter + formula", formula)

        def constrained_sketch():
            r = t(
                "catia_create_sketch",
                support="xy",
                name="ConstrainedSketch",
                elements=[{"type": "rectangle", "id": "r", "x": 100, "y": 5, "width": 20, "height": 10}],
                constraints=[
                    {"type": "length", "elements": ["r.bottom"], "value": 20, "name": "SkW"},
                    {"type": "length", "elements": ["r.left"], "value": 10, "name": "SkH"},
                    {"type": "distance", "elements": ["r.p1", "V"], "value": 100},
                    {"type": "distance", "elements": ["r.p1", "H"], "value": 5},
                ],
            )
            info = t("catia_sketch_info", sketch="ConstrainedSketch")
            ok = r["dof_estimate"] == 0 and not info.get("problem_constraints")
            return ok, {
                "dof_estimate": r["dof_estimate"],
                "note": r.get("dof_note"),
                "constraints": info["constraints"],
            }

        check("fully constrained sketch (DOF 0, statuses OK)", constrained_sketch)

        def drive_dimension():
            p = t("catia_pad", sketch="ConstrainedSketch", length=5, name="SidePad")
            v0 = t("catia_measure_body")["volume_mm3"]
            t("catia_sketch_set_dimension", sketch="ConstrainedSketch", constraint="SkW", value=30)
            v1 = t("catia_measure_body")["volume_mm3"]
            ok = close_enough(p["volume_mm3"]["delta"], 1000, 1e-2) and close_enough(v1 - v0, 500, 1e-2)
            return ok, f"pad delta {p['volume_mm3']['delta']} (exp 1000), width 20->30 delta {v1 - v0} (exp 500)"

        check("sketch dimension drives the pad", drive_dimension)

        def over_constrained():
            before = t("catia_sketch_info", sketch="ConstrainedSketch")["constraints"]
            try:
                t(
                    "catia_sketch_constrain",
                    sketch="ConstrainedSketch",
                    constraints=[{"type": "length", "elements": ["SkW"], "value": 1}],
                )
            except Exception as exc:  # noqa: BLE001 - expected: SkW is a constraint, not a line
                after = t("catia_sketch_info", sketch="ConstrainedSketch")["constraints"]
                return len(after) == len(before), f"refused as expected: {str(exc)[:120]}"
            return False, "a constraint on a constraint name was accepted"

        check("bad constraint is refused and rolled back", over_constrained)

        def neutral_export():
            # STEP needs its own translator licence; some installs only ship
            # IGES/STL. Export with the best available translator and keep the
            # STEP error visible in the check line instead of failing the run.
            errors: list[str] = []
            for fmt, ext in (("step", "stp"), ("iges", "igs"), ("stl", "stl")):
                try:
                    r = t("catia_export", path=str(out / f"smoke.{ext}"), format=fmt, overwrite=True)
                except Exception as exc:  # noqa: BLE001 - try the next translator
                    errors.append(f"{fmt}: {str(exc)[:160]}")
                    continue
                note = f" (fell back: {'; '.join(errors)})" if errors else ""
                return r["ok"], f"{fmt} {r['bytes']} bytes{note}"
            return False, "; ".join(errors)

        check("neutral export (STEP, else IGES/STL)", neutral_export)
        check(
            "screenshot",
            lambda: (lambda img: (len(img.data) > 1000, f"{len(img.data)} bytes"))(t("catia_screenshot", view="iso")),
        )
        check(
            "batch dry-run",
            lambda: (
                t(
                    "catia_batch",
                    dry_run=True,
                    steps=[{"tool": "catia_pad", "args": {"sketch": "BaseSketch", "length": 5}}],
                )["ok"],
                "validated",
            ),
        )
        if not args.keep_open:
            check("close", lambda: (t("catia_close_document", discard_changes=True)["ok"], "closed"))

    apartment = Apartment(lambda: Session.connect(cfg), call_timeout=cfg.call_timeout)
    try:
        apartment.call(run)
    finally:
        apartment.shutdown()
    ok = all(c["ok"] for c in report["checks"])
    report["ok"] = ok
    (out / "report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(f"\n{'ALL PASSED' if ok else 'FAILURES'} - report: {out / 'report.json'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
