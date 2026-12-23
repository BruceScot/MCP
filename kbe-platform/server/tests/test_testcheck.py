"""Test designs checked before CATIA is used (the failures of the site's interference tasks, 2026-12-08)."""

from kbe_platform.workflow.schemas import Assertion, Scenario, SetupStep, TestSpec
from kbe_platform.workflow.testcheck import problems

SCHEMAS = {
    "catia_new_product": {"properties": {"part_number": {}}, "required": []},
    "catia_add_new_part": {"properties": {"part_number": {}}, "required": ["part_number"]},
    "catia_set_position": {"properties": {"instance": {}, "origin": {}}, "required": ["instance", "origin"]},
    "catia_check_interference": {"properties": {"group1": {}, "group2": {}, "clearance": {}}, "required": []},
}


def _spec(**kw) -> TestSpec:
    kw.setdefault("assertions", [Assertion(type="macro_ok", criteria=[1])])
    return TestSpec(**kw)


def test_a_scenario_that_calls_a_modelling_tool_as_the_program_is_found():
    """Task 3: the scenario 'no interference' set tool = catia_set_position and was run with the program's arguments."""
    sc = Scenario(name="无干涉", tool="catia_set_position", assertions=[Assertion(type="macro_ok")])
    found = problems(_spec(scenarios=[sc]), SCHEMAS, catia=True, mcp_tool=False)
    assert len(found) == 1 and "写进该场景的 setup" in found[0]
    assert problems(_spec(scenarios=[sc]), SCHEMAS, catia=True, mcp_tool=True) == []  # a catia-mcp tool requirement


def test_missing_and_unknown_arguments_and_tools():
    sc = Scenario(
        name="移开零件",
        setup=[SetupStep(tool="catia_set_position", args={"instance": "Part2.1", "offset": [100, 0, 0]})],
        assertions=[Assertion(type="macro_ok")],
    )
    spec = _spec(setup=[SetupStep(tool="catia_new_product"), SetupStep(tool="catia_add_new_part")], scenarios=[sc])
    spec.setup.append(SetupStep(tool="catia_no_such_tool"))
    found = problems(spec, SCHEMAS, catia=True, mcp_tool=False)
    assert any("第 2 步：catia_add_new_part 缺少必填参数 part_number" in p for p in found)
    assert any("第 3 步：没有工具 catia_no_such_tool" in p for p in found)
    assert any("缺少必填参数 origin" in p for p in found) and any("没有参数 offset" in p for p in found)
    assert problems(spec, {}, catia=True, mcp_tool=False) == []  # no node connected: tools are not checked


def test_an_estimated_interference_depth_must_not_be_predicted():
    """Task 3 / 6: the penetration depth was expected to be exactly 5 / 10 mm; CATIA estimated -4.617 / -9.603."""
    tool = Assertion(
        type="tool_value", tool="catia_check_interference", args={}, path="conflicts.0.value_mm", expected="5", criteria=[4]
    )
    result = Assertion(type="parameter_value", name="KBE_Interference_MaxPenetration", expected="10mm", criteria=[4])
    found = problems(_spec(assertions=[Assertion(type="macro_ok"), tool, result]), SCHEMAS, catia=True, mcp_tool=False)
    assert len(found) == 2 and all("估计值" in p for p in found)
    compared = tool.model_copy(update={"expected": "{result.max_penetration_mm}", "rel_tolerance": 0.01})
    counted = Assertion(type="tool_value", tool="catia_check_interference", args={}, path="total", expected="1")
    assert problems(_spec(assertions=[compared, counted]), SCHEMAS, catia=True, mcp_tool=False) == []


def test_programs_with_the_interactive_runtime_default_to_a_semi_automatic_test():
    """Semi-automatic by default (designer's choice 12-22); auto where the designer cannot take part."""
    from kbe_platform.codecheck.languages import get_language
    from kbe_platform.workflow.designer_test import default_mode

    asks = "弹出对话框D，用户分别在catia中选择两个零件"
    assert default_mode(asks, get_language("csharp"), "catia") == "semi"
    assert default_mode("沿X方向创建N个点", get_language("csharp"), "catia") == "semi"
    assert default_mode(asks, get_language("catscript"), "catia") == "auto"  # no interactive runtime


def test_a_new_task_shows_its_test_mode_from_the_start():
    """12-23: the task page showed 自动 until the spec stage set the mode; it is set when the task is made."""
    from kbe_platform.workflow.actions import new_task_context

    assert new_task_context("csharp") == {"test_mode": "semi"}
    assert new_task_context("catscript", manual_ops=True) == {"test_mode": "auto", "manual_ops_on": True}
