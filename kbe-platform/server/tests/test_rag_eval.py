"""The retrieval evaluation set runs against the bundled knowledge base (keyword retrieval only)."""

import importlib.util
import json
from pathlib import Path

from fastapi.testclient import TestClient

from kbe_platform.config import Settings
from kbe_platform.main import create_app

EVAL = Path(__file__).resolve().parents[2] / "eval"


def test_rag_eval_baseline(tmp_path):
    spec = importlib.util.spec_from_file_location("rag_eval", EVAL / "rag_eval.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    cases = json.loads((EVAL / "rag_cases.json").read_text(encoding="utf-8"))
    app = create_app(
        Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/k.db", data_dir=tmp_path, llm_provider="fake"), start_engine=False
    )
    with TestClient(app) as c:
        report = mod.evaluate(c, cases, 5)
    misses = [x["id"] for x in report["results"] if not x["rank"]]
    print(report["summary"], misses)
    assert report["summary"]["recall@5"] >= 0.8, misses  # keyword + jieba baseline on the bundled sample
