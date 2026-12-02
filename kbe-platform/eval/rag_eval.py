"""Retrieval evaluation: does the knowledge base return the right material for typical questions?

    python eval/rag_eval.py --server http://127.0.0.1:8080 --cases eval/rag_cases.json --k 5 --out eval/rag_report.json
    python eval/rag_eval.py ... --baseline eval/rag_report_before.json      # compare with an earlier run

Case format: {"id", "query", "kinds": [...], "expect": ["text that a correct hit contains", ...]}.
A case is found at rank r when a hit's title or text contains any expected string. Metrics: Recall@1/3/k, MRR.
Run it before/after changing chunking, enrichment, the embedding / rerank model or retrieval settings.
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
    return {"summary": summary, "results": results}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://127.0.0.1:8080")
    ap.add_argument("--cases", default="eval/rag_cases.json")
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--out")
    ap.add_argument("--baseline", help="earlier report to compare with")
    args = ap.parse_args()
    with open(args.cases, encoding="utf-8") as f:
        cases = json.load(f)
    with httpx.Client(base_url=args.server, timeout=60, trust_env=False) as c:
        report = evaluate(c, cases, args.k)
        report["config"] = c.get("/api/kb/rag").json()
    for x in report["results"]:
        mark = f"#{x['rank']}" if x["rank"] else "MISS"
        print(f"{mark:>5}  {x['id']:<18} {x['query'][:28]:<30} {' / '.join(x['top'])[:70]}")
    print(json.dumps(report["summary"], ensure_ascii=False))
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
