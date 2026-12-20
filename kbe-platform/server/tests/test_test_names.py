"""Assertions may only use result keys the program outputs and object names its code / spec contain."""

from __future__ import annotations

import pytest

from kbe_platform.config import Settings
from kbe_platform.db import init_db
from kbe_platform.models import CodeVersion, Requirement, Task, User
from kbe_platform.services import Services
from kbe_platform.workflow import stages
from kbe_platform.workflow.names import code_names, mismatches, referenced
from kbe_platform.workflow.schemas import TestSpec
from kbe_platform.workflow.stages import StageContext

CSHARP = """public static class KbeTool {
    public static void Run() {
        for (int i = 0; i < 3; i++) { Kbe.AddPoint(part, set, 0, 0, i, "KBE_G1_P" + (i + 1)); }
        Kbe.Result("geoset", "KBE_Random");
        Kbe.Result("first_point", "KBE_G1_P1");
    }
}"""


def test_result_refs_and_names_are_checked_against_the_code():
    n = code_names(CSHARP)
    assert n.keys == ["geoset", "first_point"] and not n.dynamic
    ts = {
        "assertions": [
            {"type": "macro_ok"},
            {"type": "tool_value", "tool": "catia_measure", "args": {"target": "{result.Point1}"}, "path": "point"},
            {"type": "tool_value", "tool": "catia_measure", "args": {"target": "{result.first_point}"}, "path": "point"},
            {"type": "result_value", "name": "point_count", "expected": "3"},
            {"type": "object_exists", "name": "KBE_G1_P2", "parent": "KBE_Random"},  # built from the prefix "KBE_G1_P"
            {"type": "object_exists", "name": "Point1"},
            {"type": "object_exists", "name": "Point.1"},  # named by CATIA
        ],
        "scenarios": [{"name": "again", "assertions": [{"type": "object_exists", "name": "KBE_Surface"}]}],
    }
    wrong = mismatches(ts, n, known='{"outputs": ["KBE_Surface"]}')
    assert wrong == [
        "tool_value：引用了 {result.Point1}，程序没有输出结果键 Point1",
        "result_value：程序没有输出结果键 point_count",
        "object_exists：对象名 Point1 在代码和规格中都没有出现",
    ]
    assert "结果键 first_point" in referenced(ts) and "对象名 KBE_G1_P2" in referenced(ts)
    # a key computed at run time: result keys cannot be judged, names still are
    dyn = code_names(CSHARP + '\nKbe.Result(key, 1);\nKBE_Result "Count", 3')
    assert dyn.dynamic and "Count" in dyn.keys
    assert mismatches(ts, dyn) == [
        "object_exists：对象名 Point1 在代码和规格中都没有出现",
        "object_exists：对象名 KBE_Surface 在代码和规格中都没有出现",
    ]


@pytest.fixture
async def svc(tmp_path):
    svc = Services.build(Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/kbe.db", data_dir=tmp_path, llm_provider="fake"))
    await init_db(svc.engine)
    yield svc
    await svc.aclose()


async def test_testspec_with_guessed_names_is_designed_again_once(svc):
    async with svc.sm() as s:
        u = User(username="alice")
        s.add(u)
        await s.flush()
        r = Requirement(title="t", description="d", language="csharp", created_by=u.id)
        s.add(r)
        await s.flush()
        t = Task(
            requirement_id=r.id, owner_id=u.id, stage="testspec", status="running", context={"spec": {"acceptance": ["有点"]}}
        )
        s.add(t)
        await s.flush()
        s.add(CodeVersion(task_id=t.id, version=1, source="generate", code=CSHARP))
        await s.flush()

        prompts: list[str] = []
        guessed = {
            "assertions": [
                {"type": "macro_ok", "criteria": [1]},
                {"type": "tool_value", "tool": "catia_measure", "args": {"target": "{result.Point1}"}, "path": "point"},
            ]
        }

        async def structured(messages, model, **kw):
            prompts.append(messages[-1]["content"])
            return TestSpec.model_validate(guessed)

        svc.llm.structured = structured
        ctx = StageContext(svc, s, t, r)
        tr = await stages.stage_testspec(ctx)
        assert tr.stage == "testspec" and tr.status == "queued" and "结果键" in tr.message
        assert "程序输出的结果键（{result.键} 与 result_value 只能用这些）：geoset、first_point" in prompts[0]
        hint = ctx.get("testspec_hint")
        assert "{result.Point1}" in hint and "first_point" in hint
        tr = await stages.stage_testspec(ctx)  # still guessed: run it anyway, the run reports what was returned
        assert tr.stage == "execute" and hint in prompts[1]


def test_a_missing_result_reference_says_what_was_returned():
    from kbe_platform.workflow.verify import MacroLog, Unverifiable, Verifier

    v = Verifier(None, {}, MacroLog.parse("START\nRESULT geoset=KBE_Random\nRESULT first_point=KBE_G1_P1\nEND OK"), None)
    assert v.resolve("{result.first_point}") == "KBE_G1_P1"
    with pytest.raises(Unverifiable, match="实际返回的键：geoset、first_point"):
        v.resolve("{result.Point1}")


async def test_an_assembly_test_starts_with_a_new_product(svc):
    """The interference task: a part made before the test assembly is dropped, the product comes first."""
    async with svc.sm() as s:
        u = User(username="alice")
        s.add(u)
        await s.flush()
        r = Requirement(title="t", description="d", language="csharp", created_by=u.id)
        s.add(r)
        await s.flush()
        spec = {"target_document": "product", "acceptance": ["有干涉"]}
        t = Task(requirement_id=r.id, owner_id=u.id, stage="testspec", status="running", context={"spec": spec})
        s.add(t)
        await s.flush()
        s.add(CodeVersion(task_id=t.id, version=1, source="generate", code='Kbe.Result("v", 1);'))
        await s.flush()
        design = {
            "setup": [
                {"tool": "catia_new_part", "args": {"part_number": "Dummy"}},
                {"tool": "catia_new_product", "args": {"part_number": "Asm"}},
                {"tool": "catia_add_new_part", "args": {"part_number": "Part1"}},
                {"tool": "catia_edit_component", "args": {"instance": "Part1.1"}},
            ],
            "assertions": [{"type": "macro_ok", "criteria": [1]}],
        }

        async def structured(messages, model, **kw):
            return TestSpec.model_validate(design)

        svc.llm.structured = structured
        tr = await stages.stage_testspec(StageContext(svc, s, t, r))
        assert tr.stage == "execute"
        steps = [st["tool"] for st in t.context["test_spec"]["setup"]]
        assert steps == ["catia_new_product", "catia_add_new_part", "catia_edit_component"]


async def test_picking_in_catia_is_left_to_the_reviewer(svc):
    """Task 6: tests give the instance name; the 'select in CATIA' step itself is a manual check."""
    async with svc.sm() as s:
        u = User(username="alice")
        s.add(u)
        await s.flush()
        r = Requirement(title="t", description="d", language="csharp", created_by=u.id)
        s.add(r)
        await s.flush()
        spec = {"target_document": "product", "acceptance": ["用户在 CATIA 中选择两个零件后报告干涉"]}
        t = Task(requirement_id=r.id, owner_id=u.id, stage="testspec", status="running", context={"spec": spec})
        s.add(t)
        await s.flush()
        code = 'Kbe.PickField("First", "第一个零件", "Product"); Kbe.Result("v", 1);'
        s.add(CodeVersion(task_id=t.id, version=1, source="generate", code=code))
        await s.flush()

        async def structured(messages, model, **kw):
            design = {"inputs": {"First": "Part1.1"}, "assertions": [{"type": "macro_ok", "criteria": [1]}]}
            return TestSpec.model_validate(design)

        svc.llm.structured = structured
        assert (await stages.stage_testspec(StageContext(svc, s, t, r))).stage == "execute"
        manual = t.context["test_spec"]["manual_checks"]
        assert len(manual) == 1 and "选择…" in manual[0]["how"]
    assert stages._SELECTION.search(spec["acceptance"][0]) and not stages._SELECTION.search("选择合适的材料")


def test_after_a_retry_the_last_attempt_counts():
    """Task 30: the designer retries a ShowForm tool after an error; the earlier error is not the result."""
    from kbe_platform.workflow.verify import MacroLog

    log = MacroLog.parse("START\nFORM T\nSTEP a\nERROR step=[a] KbeException: x\nRETRY\nFORM T\nSTEP a\nRESULT n=1\nEND OK")
    assert log.retries == 1 and log.errors == [] and log.results == {"n": "1"} and log.ended_ok
