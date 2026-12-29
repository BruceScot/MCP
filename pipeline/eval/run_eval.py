"""Regression evaluation of the platform (model, prompts, knowledge base) against a fixed set of requirements.

    python eval/run_eval.py --server http://127.0.0.1:8080 --cases eval/cases.json --out eval/report.json

Each case runs the real pipeline: specs are auto-approved; the run stops at review / needs_human / failed.
Without a CATIA node for --user, pass --no-catia: a case then passes when its code clears the static
checks and the task is waiting for a node (measures spec/plan/codegen/repair quality only).
Use it before and after changing the model profile, a prompt (KBE_PROMPT_DIR) or the knowledge base, and
compare the reports: pass rate, repair rounds, LLM calls and tokens per case.
"""

from __future__ import annotations

import argparse
import json
import time

import httpx

TERMINAL = {"needs_human", "failed", "done", "cancelled"}


def run_case(c: httpx.Client, case: dict, timeout: float, no_catia: bool) -> dict:
    t0 = time.monotonic()
    tid = c.post("/api/requirements", json={"title": case["title"], "description": case["description"]}).json()["task"]["id"]
    approved_spec = False
    while time.monotonic() - t0 < timeout:
        t = c.get(f"/api/tasks/{tid}").json()
        if t["status"] == "waiting_human" and t["stage"] == "spec_review" and not approved_spec:
            c.post(f"/api/tasks/{tid}/approve", json={"comment": "eval"})
            approved_spec = True
        elif (t["status"] == "waiting_human" and t["stage"] == "review") or t["status"] in TERMINAL:
            break
        elif no_catia and t["status"] == "waiting_node":
            break
        time.sleep(1)
    trace = c.get(f"/api/tasks/{tid}/trace").json()
    llm = [e for e in trace if e["kind"] == "llm"]
    runs = t.get("test_runs", [])
    return {
        "case": case["id"],
        "task_id": tid,
        "stage": t["stage"],
        "status": t["status"],
        "passed": (t["stage"] == "execute" and t["status"] == "waiting_node")
        if no_catia
        else (t["stage"] == case.get("expect_stage", "review") and t["status"] == "waiting_human"),
        "repair_rounds": t["repair_round"],
        "code_versions": len(t["code_versions"]),
        "static_ok_first": bool(t["code_versions"] and (t["code_versions"][0].get("check") or {}).get("ok")),
        "test_runs": len(runs),
        "test_ok": bool(runs and runs[-1]["ok"]),
        "llm_calls": len(llm),
        "tokens_in": sum(e["tokens_in"] for e in llm),
        "tokens_out": sum(e["tokens_out"] for e in llm),
        "seconds": round(time.monotonic() - t0, 1),
        "message": t["message"],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://127.0.0.1:8080")
    ap.add_argument("--cases", default="eval/cases.json")
    ap.add_argument("--user", default="eval")
    ap.add_argument("--timeout", type=float, default=900)
    ap.add_argument("--no-catia", action="store_true", help="stop when the task waits for a CATIA node")
    ap.add_argument("--out")
    args = ap.parse_args()
    with open(args.cases, encoding="utf-8") as f:
        cases = json.load(f)
    with httpx.Client(base_url=args.server, headers={"X-KBE-User": args.user}, timeout=60) as c:
        system = c.get("/api/system").json()
        results = []
        for case in cases:
            r = run_case(c, case, args.timeout, args.no_catia)
            results.append(r)
            print(
                f"{'PASS' if r['passed'] else 'FAIL'} {r['case']:<16} {r['stage']}/{r['status']} "
                f"rounds={r['repair_rounds']} llm={r['llm_calls']} {r['seconds']}s {r['message'][:60]}"
            )
    n = len(results)
    summary = {
        "model": system["llm"],
        "cases": n,
        "pass_rate": round(sum(r["passed"] for r in results) / max(n, 1), 3),
        "first_pass_static_rate": round(sum(r["static_ok_first"] for r in results) / max(n, 1), 3),
        "avg_repair_rounds": round(sum(r["repair_rounds"] for r in results) / max(n, 1), 2),
        "tokens": sum(r["tokens_in"] + r["tokens_out"] for r in results),
    }
    print(json.dumps(summary, ensure_ascii=False))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"summary": summary, "results": results}, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
