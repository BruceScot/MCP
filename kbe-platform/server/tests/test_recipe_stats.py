"""Recipe success rate: which runs count, and for which of the recipes a program joins."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from kbe_platform.config import Settings
from kbe_platform.kb.recipe_stats import outcome
from kbe_platform.main import create_app
from kbe_platform.models import CodeVersion, KnowledgeDoc, Requirement, Task, TestRun, User

RECIPES = {
    "翻边支撑": "调用链：\n1. Kbe.FlangeSupport(a) → R1\n2. Kbe.Join(b)\n检查：\n- 无",
    "曲面分布圆": "调用链：\n1. Kbe.GetPlaneNormal(p)\n2. Kbe.CircleCentres(a)\n"
    "3. Kbe.CircleSketches(b)\n4. Kbe.Join(c)\n检查：\n- 无",
}
BOTH = """Kbe.Step("支撑"); Kbe.FlangeSupport(x); Kbe.Join(y);
Kbe.Step("布圆"); Kbe.CircleCentres(x); Kbe.CircleSketches(y); Kbe.Join(z);"""
ERROR = "START\nSTEP 布圆\nERROR step=[布圆] KbeException: 圆心计算失败\n"
OK = "START\nSTEP 布圆\nRESULT n=3\nEND OK\n"


@pytest.mark.parametrize(
    "fields,want",
    [
        ({"ok": True}, "pass"),
        ({"macro": {"verdict": {"ok": True}}, "log": ERROR}, "pass"),  # the designer decides
        ({"macro": {"verdict": {"ok": False, "comment": "方向反了"}}, "log": OK}, "fail"),
        ({"macro": {"verdict": {"ok": False, "retry": True}}, "log": ERROR}, "skip"),
        ({"macro": {"verdict": {"ok": False, "comment": "没有测"}}, "log": "START\nCANCELLED\nEND OK"}, "skip"),
        ({"macro": {"build": {"ok": False}}}, "skip"),
        ({"macro": {"error": "节点离线"}}, "skip"),
        ({"log": ERROR}, "fail"),
        ({"log": ERROR + "RETRY\n" + OK}, "skip"),  # done again without an error, no verdict yet
        ({"log": OK, "assertions": [{"ok": False, "detail": "数量不对"}]}, "fail"),
        ({"log": OK, "assertions": [{"ok": False, "error": True, "detail": "无法判断"}]}, "skip"),
    ],
)
def test_what_a_run_says(fields, want):
    assert outcome(TestRun(**{"ok": False, "macro": {}, "log": "", "assertions": []} | fields))[0] == want


def test_runs_count_for_the_recipe_that_failed(tmp_path):
    settings = Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/k.db", data_dir=tmp_path, llm_provider="fake")
    old = datetime.now(UTC) - timedelta(days=9)

    async def fill(svc):
        async with svc.sm() as s:
            u = User(username="u", display_name="u")
            s.add(u)
            for title, text in RECIPES.items():
                d = await svc.kb.add_document(s, kind="recipe", title=f"配方：{title}", content="", chunks=[text], stack="catia")
                d.created_at = old + timedelta(days=5)
            await s.flush()
            used = {str(i): {"kind": "recipe", "title": t, "stages": ["plan"]} for i, t in enumerate(RECIPES)}

            async def task(code, runs, at=None):
                r = Requirement(created_by=u.id, title="检具", description="", language="csharp")
                s.add(r)
                await s.flush()
                t = Task(requirement_id=r.id, owner_id=u.id, context={"knowledge_used": used})
                s.add(t)
                await s.flush()
                cv = CodeVersion(task_id=t.id, version=1, source="generate", code=code)
                cv.created_at = at or old + timedelta(days=6)
                s.add(cv)
                await s.flush()
                for f in runs:
                    s.add(TestRun(task_id=t.id, code_version_id=cv.id, **{"macro": {}, "log": OK} | f))

            verdict = {"macro": {"verdict": {"ok": False, "comment": "结果不对"}}}
            await task(BOTH, [{"log": ERROR}, verdict, {"ok": True}])
            await task(BOTH, [{"ok": True}], at=old)  # written before the recipes were changed
            await task('Kbe.Step("支撑"); Kbe.FlangeSupport(x); Kbe.Join(y); Kbe.GetPlaneNormal(p);', [{"ok": True}])
            await task("Kbe.AddPoint(x);", [{"ok": True}])  # retrieved, not used
            await s.commit()

    with TestClient(create_app(settings, start_engine=False)) as c:
        c.portal.call(fill, c.app.state.svc)
        rows = {r["title"]: r for r in c.get("/api/kb/recipes/stats").json()}
        flange, circles = rows["翻边支撑"], rows["曲面分布圆"]
        assert (flange["retrieved"], flange["used"], circles["used"]) == (4, 3, 2)
        # the error is in the circle step: only the circles failed; the verdict without an error counts for both
        assert (circles["total"]["pass"], circles["total"]["fail"], circles["total"]["not_located"]) == (2, 2, 1)
        assert (flange["total"]["pass"], flange["total"]["fail"], flange["total"]["rate"]) == (3, 1, 0.75)
        assert circles["current"]["pass"] == 1 and flange["current"]["tasks_passed"] == 2
        elsewhere = [r for r in flange["runs"] if r["result"] == "skip"]
        assert len(elsewhere) == 1 and "曲面分布圆" in elsewhere[0]["reason"]

        async def edited(svc):  # an edit on the Knowledge page starts a new version of the recipe
            async with svc.sm() as s:
                d = await s.get(KnowledgeDoc, circles["doc_id"])
                await svc.kb.review_doc(s, d, "approve", "u", "", d.title, RECIPES["曲面分布圆"])
                await s.commit()

        c.portal.call(edited, c.app.state.svc)
        row = next(r for r in c.get("/api/kb/recipes/stats").json() if r["title"] == "曲面分布圆")
        assert row["current"]["rate"] is None and row["total"]["pass"] == 2
