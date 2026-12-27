"""Do the stages get the recipes a requirement needs? (kbe-platform/eval/recipe_cases.json: requirements of real tasks
and a few plainly worded ones, against the recipes in git plus 20 others that compete for the places; keywords only.)"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kbe_platform.config import Settings
from kbe_platform.kb import repo
from kbe_platform.main import create_app
from kbe_platform.models import KnowledgeDoc, Requirement, Task, User
from kbe_platform.workflow.stages import StageContext

EVAL = Path(__file__).resolve().parents[2] / "eval"
CASES = json.loads((EVAL / "recipe_cases.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def found(tmp_path_factory):
    """case id -> titles of the recipes its stages get, best first (the pipeline's own search, StageContext.recipes)"""
    tmp = tmp_path_factory.mktemp("kb")
    app = create_app(
        Settings(database_url=f"sqlite+aiosqlite:///{tmp}/k.db", data_dir=tmp, llm_provider="fake"), start_engine=False
    )
    with TestClient(app) as c:
        for d in json.loads((EVAL / "recipe_fixtures.json").read_text(encoding="utf-8"))["docs"]:
            c.post("/api/kb/docs", json=d).raise_for_status()

        async def run():
            out = {}
            svc = app.state.svc
            async with svc.sm() as s:
                await repo.sync(svc, s)  # the recipes in git (the server does this at start-up)
                user = User(username="eval")
                s.add(user)
                await s.flush()
                for case in CASES:
                    r = Requirement(title=case["title"], description=case["description"], language="csharp", created_by=user.id)
                    s.add(r)
                    await s.flush()
                    t = Task(requirement_id=r.id, owner_id=user.id, stage="spec", status="running", context={})
                    s.add(t)
                    await s.flush()
                    ctx = StageContext(svc, s, t, r)
                    await ctx.recipes(f"{r.title}\n{r.description}")
                    ids = [int(i) for i in (t.context.get("knowledge_used") or {})]
                    out[case["id"]] = [
                        d.title.removeprefix("配方：") for d in [await s.get(KnowledgeDoc, i) for i in ids] if d.kind == "recipe"
                    ]
            return out

        yield c.portal.call(run)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_the_stages_get_every_recipe_the_requirement_needs(found, case):
    missing = [t for t in case["expect_all"] if t not in found[case["id"]]]
    assert not missing, (missing, found[case["id"]])
