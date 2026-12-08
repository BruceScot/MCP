"""Structured artefacts the model produces at each stage (validated with pydantic)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class InputParam(BaseModel):
    name: str = Field(description="参数名，英文标识符，如 Length")
    type: Literal["length", "angle", "real", "integer", "string", "boolean", "object"] = "real"
    description: str = ""
    default: str | None = Field(None, description="测试和交互运行时的默认值（字符串）")


class RequirementSpec(BaseModel):
    """需求规格：把自然语言需求整理成可实现、可验证的结构。"""

    title: str
    summary: str = Field(description="一两句话概括工具做什么")
    target_document: Literal["part", "product", "drawing", "any"] = "part"
    inputs: list[InputParam] = Field(default_factory=list)
    preconditions: list[str] = Field(default_factory=list, description="运行前提，如：已打开 CATPart、存在几何集 X")
    behaviour: list[str] = Field(default_factory=list, description="按顺序描述工具的功能步骤")
    outputs: list[str] = Field(default_factory=list, description="工具产生的结果（几何、参数、文件、报告）")
    rules: list[str] = Field(default_factory=list, description="设计规则/约束/命名规范")
    acceptance: list[str] = Field(default_factory=list, description="可验证的验收标准")
    open_questions: list[str] = Field(default_factory=list, description="需求中不清楚、需要用户确认的问题")


class PlanStep(BaseModel):
    id: int
    description: str
    apis: list[str] = Field(
        default_factory=list, description="要用到的 CATIA API，写成 接口.成员，如 HybridShapeFactory.AddNewPointCoord"
    )
    helpers: list[str] = Field(default_factory=list, description="要用到的 KBE 函数库函数，如 KBE_ActivePart")
    behaviour: list[int] = Field(default_factory=list, description="这一步落实的需求规格 behaviour 编号（从 1 开始）")


class PlanCheck(BaseModel):
    assumption: str = Field(description="方案依赖、现在就能在设计师打开的 CATIA 中核实的假设，一句话")
    tool: str = Field(description="用来核实的只读工具名")
    args: dict[str, Any] = Field(default_factory=dict, description="工具参数")
    expect: str = Field("", description="结果怎样说明假设成立")


class Plan(BaseModel):
    approach: str = Field(description="总体实现思路")
    steps: list[PlanStep]
    risks: list[str] = Field(default_factory=list)
    checks: list[PlanCheck] = Field(
        default_factory=list, description="用只读工具在设计师打开的 CATIA 中核实的假设（最多 5 条）；没有时为空"
    )


AssertionType = Literal[
    "macro_ok",
    "macro_error",
    "update_ok",
    "object_exists",
    "object_absent",
    "object_count",
    "parameter_value",
    "volume_between",
    "log_contains",
    "result_value",
    "tool_value",
    "model_unchanged",
]


class Assertion(BaseModel):
    """一条验证断言。只填写该类型需要的字段。"""

    type: AssertionType
    name: str | None = Field(
        None, description="对象名/参数名/结果字段路径（object_exists、parameter_value、result_value）；可写 {result.字段}"
    )
    parent: str | None = Field(None, description="object_exists / object_count：对象所在的几何集或实体名")
    name_prefix: str | None = Field(None, description="object_count：按名称前缀统计")
    type_contains: str | None = Field(None, description="object_count：按类型名包含的字符串统计，如 Point")
    min: float | None = None
    max: float | None = None
    expected: str | None = Field(
        None, description="期望值（字符串，数值可带单位）；{result.字段} 引用本次运行返回的值，如 {result.area_mm2}"
    )
    tolerance: float | None = Field(None, description="数值比较的绝对容差")
    rel_tolerance: float | None = Field(None, description="数值比较的相对容差，如 0.001 表示 0.1%")
    text: str | None = Field(None, description="log_contains：日志应包含的文字；macro_error：报错中应包含的文字（可选）")
    body: str | None = Field(None, description="volume_between：实体名，默认工作实体")
    tool: str | None = Field(None, description="tool_value：只读 catia-mcp 工具名")
    args: dict[str, Any] | None = Field(
        None, description='tool_value：工具参数；{result.字段} 引用本次运行返回的值，如 {"name": "{result.name}"}'
    )
    path: str | None = Field(
        None,
        description="tool_value：结果中的字段路径（result_value 的 name 写法相同），点分隔，如 conflicts.0.value_mm；"
        "curves[name=Spline.1].length_mm 按字段值找列表项；curves.# 是列表长度",
    )
    order: Literal["increasing", "decreasing", "non_decreasing", "non_increasing"] | None = Field(
        None, description="tool_value / result_value：指向数值列表时，检查列表的顺序（如 catia_list_points 的 x 严格递增）"
    )
    criteria: list[int] = Field(default_factory=list, description="这条断言验证的验收标准编号（acceptance 中从 1 开始）")


class SetupStep(BaseModel):
    tool: str = Field(description="catia-mcp 工具名，如 catia_new_part、catia_create_sketch、catia_pad")
    args: dict[str, Any] = Field(default_factory=dict)


class Scenario(BaseModel):
    """主运行之后，在同一个测试模型上再运行一次工具（重复运行、其他输入、错误输入）。"""

    name: str = Field(description="场景说明，如“重复运行”“数量为 0 时应报错”")
    tool: str | None = Field(None, description="catia-mcp 工具需求：这次调用的工具名（不填则同主运行）")
    setup: list[SetupStep] = Field(
        default_factory=list, description="这次运行之前对测试模型的修改（如 catia_set_position 移动零件）；不需要时为空"
    )
    inputs: dict[str, str] = Field(default_factory=dict, description="这次运行的输入（未给出的沿用主运行的输入）")
    assertions: list[Assertion] = Field(
        min_length=1, description="这次运行之后检查的断言；期望成功写 macro_ok，期望报错写 macro_error"
    )


class ManualCheck(BaseModel):
    criteria: list[int] = Field(default_factory=list, description="人工核对的验收标准编号（从 1 开始）")
    how: str = Field(description="评审人在 CATIA 中如何核对，一两句话")
    reason: str = Field("", description="为什么不能自动验证")


class TestSpec(BaseModel):
    """测试规格：如何准备测试模型、用什么输入运行、怎样判断通过。"""

    __test__ = False
    description: str = ""
    setup: list[SetupStep] = Field(
        default_factory=list, description="用 catia-mcp 工具准备测试模型（第一步通常是 catia_new_part）"
    )
    inputs: dict[str, str] = Field(default_factory=dict, description="传给工具的输入参数 名称->值")
    tool: str | None = Field(None, description="catia-mcp 工具需求：被测的新工具名；inputs 就是它的参数")
    reopen: bool = Field(False, description="主运行后保存测试模型、关闭并重新打开，再检查断言（验证保存后的结果）")
    assertions: list[Assertion] = Field(min_length=1)
    scenarios: list[Scenario] = Field(
        default_factory=list, description="主运行之后依次进行的其他运行（同一个测试模型）；不需要时为空"
    )
    manual_checks: list[ManualCheck] = Field(
        default_factory=list, description="无法自动验证、留给评审人人工核对的验收标准；没有则为空"
    )


class QueryExpansion(BaseModel):
    keywords: list[str] = Field(default_factory=list, description="检索关键词（中英文）")
    apis: list[str] = Field(default_factory=list, description="可能用到的 CATIA API（接口.成员 或 成员名）")
