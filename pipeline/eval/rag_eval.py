"""Retrieval evaluation: does the knowledge base return the right material for typical questions?

    python eval/rag_eval.py --server http://127.0.0.1:8080 --cases eval/rag_cases.json --k 5 --out eval/rag_report.json
    python eval/rag_eval.py ... --baseline eval/rag_report_before.json      # compare with an earlier run

Case format: {"id", "query", "kinds": [...], "language"?: "csharp", "stack"?: "teamcenter",
"expect": ["text a correct hit contains", ...]}. Cases search their stack's knowledge like the workflow does
(default stack: catia).
A case is found at rank r when a hit's title or text contains any expected string. Metrics: Recall@1/3/k, MRR,
overall and per group (the id prefix: api / lib / rule / lang / trace ...).
Run it before/after changing chunking, enrichment, the embedding / rerank model or retrieval settings.

    --fixtures eval/rag_fixtures.json   add sample documents first (a test database only), e.g. the same case in
                                        several languages for the language-aware cases ("lang-*")
Cases mined from finished tasks: eval/mine_cases.py.
"""

from __future__ import annotations

import argparse
import json
import time

import httpx


def rank_of(hits: list[dict], expect: list[str]) -> int | None:
    for i, h in enumerate(hits, 1):
        blob = f"{h.get('title', '')}\n{h.get('text', '')}"
        if any(e.lower() in blob.lower() for e in expect):
            return i
    return None


def evaluate(client: httpx.Client, cases: list[dict], k: int) -> dict:
    results = []
    for c in cases:
        t0 = time.monotonic()
        params = {"q": c["query"], "k": k}
        if c.get("kinds"):
            params["kinds"] = ",".join(c["kinds"])
        if c.get("language"):
            params["language"] = c["language"]
        params["stack"] = c.get("stack", "catia")
        hits = client.get("/api/kb/search", params=params).json()
        r = rank_of(hits, c["expect"])
        results.append({"id": c["id"], "query": c["query"], "rank": r, "ms": int((time.monotonic() - t0) * 1000),
                        "top": [h["title"] for h in hits[:3]]})
    n = len(results) or 1

    def recall(at: int) -> float:
        return round(sum(1 for x in results if x["rank"] and x["rank"] <= at) / n, 3)

    summary = {"cases": len(results), "recall@1": recall(1), "recall@3": recall(3), f"recall@{k}": recall(k),
               "mrr": round(sum(1 / x["rank"] for x in results if x["rank"]) / n, 3),
               "avg_ms": int(sum(x["ms"] for x in results) / n)}
    groups: dict[str, list[dict]] = {}
    for x in results:
        groups.setdefault(x["id"].split("-", 1)[0], []).append(x)
    by_group = {
        g: {"cases": len(xs), "recall@1": round(sum(1 for x in xs if x["rank"] == 1) / len(xs), 3),
            f"recall@{k}": round(sum(1 for x in xs if x["rank"] and x["rank"] <= k) / len(xs), 3)}
        for g, xs in groups.items()
    }
    return {"summary": summary, "groups": by_group, "results": results}


def load_fixtures(client: httpx.Client, path: str) -> int:
    """Add the sample documents of a fixtures file (skips titles that already exist)."""
    with open(path, encoding="utf-8") as f:
        docs = json.load(f)["docs"]
    have = {d["title"] for d in client.get("/api/kb/docs", params={"limit": 2000}).json()}
    n = 0
    for d in docs:
        if d["title"] not in have:
            client.post("/api/kb/docs", json=d).raise_for_status()
            n += 1
    return n


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://127.0.0.1:8080")
    ap.add_argument("--cases", default="eval/rag_cases.json")
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--out")
    ap.add_argument("--baseline", help="earlier report to compare with")
    ap.add_argument("--fixtures", help="sample documents to add first (test database only)")
    args = ap.parse_args()
    with open(args.cases, encoding="utf-8") as f:
        cases = json.load(f)
    with httpx.Client(base_url=args.server, timeout=60, trust_env=False) as c:
        if args.fixtures:
            print(f"fixtures added: {load_fixtures(c, args.fixtures)}")
        report = evaluate(c, cases, args.k)
        report["config"] = c.get("/api/kb/rag").json()
    for x in report["results"]:
        mark = f"#{x['rank']}" if x["rank"] else "MISS"
        print(f"{mark:>5}  {x['id']:<18} {x['query'][:28]:<30} {' / '.join(x['top'])[:70]}")
    print(json.dumps(report["summary"], ensure_ascii=False))
    for g, v in report["groups"].items():
        print(f"  {g:<6} {json.dumps(v, ensure_ascii=False)}")
    if args.baseline:
        with open(args.baseline, encoding="utf-8") as f:
            base = json.load(f)["summary"]
        delta = {key: round(report["summary"][key] - base.get(key, 0), 3) for key in report["summary"] if key != "cases"}
        print("与基线相比：", json.dumps(delta, ensure_ascii=False))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
