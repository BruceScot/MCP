"""Structured artefacts the model produces at each stage (validated with pydantic)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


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


class Plan(BaseModel):
    approach: str = Field(description="总体实现思路")
    steps: list[PlanStep]
    risks: list[str] = Field(default_factory=list)


class ApproachOption(BaseModel):
    key: str = Field(description="选项编号：A、B、C ……")
    title: str = Field(description="一句话说明这条路线")
    how: str = Field(description="怎么实现：主要步骤")
    modules: list[str] = Field(
        default_factory=list, description="用到的 CATIA 模块：从模块清单中选模块名（如 DMU 运动机构、空间分析、装配设计）"
    )
    tools: list[str] = Field(
        default_factory=list,
        description="用到的 KBE 函数库函数（如 Kbe.CheckInterference）、CATIA API（接口.成员）、对话框方式（如 Kbe.ShowTool）",
    )
    pros: str = ""
    cons: str = ""
    risks: list[str] = Field(default_factory=list, description="需要确认的地方：资料中没有的 API、需要的许可证等")
    test_how: str = Field("", description="这条路线的测试做法与总体 test_how 不同时才写")
    infeasible: str = Field("", description="以前的代码复查判定这条路线不可行、且原因在当前规格下仍然成立时，写明原因；否则留空")


class ApproachQuestion(BaseModel):
    text: str = Field(description="问题")
    options: list[str] = Field(
        default_factory=list,
        description="问题针对哪些选项（选项编号）：只影响某条路线的写那条；用来在几条路线之间做决定的写这几条",
    )


def question_text(q: Any) -> str:
    """A question as stored (old tasks: a plain string) with the options it is about."""
    if isinstance(q, str):
        return q
    keys = "、".join(q.get("options") or [])
    return f"（关于方案 {keys}）{q.get('text', '')}" if keys else q.get("text", "")


class ApproachProblem(BaseModel):
    option: str = Field(description="选项编号")
    function: str = Field(description="用途与签名不符的函数，如 Kbe.CheckInterference")
    problem: str = Field(description="哪里不符：函数操作什么，路线却拿它做什么")
    fix: str = Field("", description="应改用的函数或做法")


class ApproachCheck(BaseModel):
    """选型路线中函数用途的核对结果：只列用途与签名不符的。"""

    problems: list[ApproachProblem] = Field(default_factory=list)


class Approach(BaseModel):
    """选型：实现路线的候选、推荐和需要设计师回答的问题。"""

    options: list[ApproachOption] = Field(min_length=1)
    recommended: str = Field(description="推荐的选项编号")
    reason: str = Field("", description="推荐理由")
    questions: list[ApproachQuestion] = Field(
        default_factory=list, description="会影响选型、需要设计师回答的问题，每个都写明针对哪些选项；没有就留空"
    )
    need_choice: bool = Field(description="需要设计师选择或回答时为 true；只有一条合理路线且没有问题时为 false")
    test_how: str = Field("", description="怎样测试：测试模型怎么建，结果与哪个工具的返回值对照")
    verify_tools: list[str] = Field(default_factory=list, description="测试时核对结果用的 catia-mcp 工具名，只能从给出的工具中选")

    @field_validator("questions", mode="before")
    @classmethod
    def _plain_questions(cls, v: Any) -> Any:  # a bare string (older output) is a question about all options
        return [{"text": q} if isinstance(q, str) else q for q in v or []]

    @model_validator(mode="after")
    def _known_recommendation(self) -> Approach:
        keys = [o.key for o in self.options]
        if self.recommended not in keys:
            raise ValueError(f"recommended 必须是选项编号之一：{keys}")
        rec = next(o for o in self.options if o.key == self.recommended)
        if rec.infeasible and any(not o.infeasible for o in self.options):
            raise ValueError(f"推荐的方案 {rec.key} 标为不可行（infeasible）：请推荐可行的方案")
        for q in self.questions:  # a question must be about the options offered (not a route that is not one)
            if not q.options:
                q.options = list(keys)
            if bad := [k for k in q.options if k not in keys]:
                raise ValueError(
                    f"问题“{q.text}”针对的选项 {bad} 不存在（选项：{keys}）：问题涉及的路线要先列为选项，或删掉这个问题"
                )
        return self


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


class LogFinding(BaseModel):
    """One function of the spec, judged from the run log."""

    item: str = Field(description="规格中的功能（behaviour）或验收标准，原文或简述")
    ok: bool | None = Field(None, description="日志显示做到了 true；显示没做到 false；日志看不出来 null")
    evidence: str = Field("", description="依据：日志中的相关行（原样摘录，可截短）")


class LogReview(BaseModel):
    """What the run log says: how the run went and what went wrong (semi-automatic test, task 75 on)."""

    status: Literal["ok", "partial", "error"] = Field(
        description="ok 正常结束且日志没有问题；partial 正常结束但有警告、停用元素或没做到的功能；error 程序报错停止"
    )
    summary: str = Field(description="一两句话：运行到哪一步、结果怎样")
    findings: list[LogFinding] = Field(default_factory=list, description="规格中的每条功能各一条")
    problems: list[str] = Field(
        default_factory=list,
        description="问题及可能的原因，每条写清出现在哪一步、日志依据和怀疑的原因（输入、CATIA 拒绝、代码逻辑）",
    )


class QueryExpansion(BaseModel):
    keywords: list[str] = Field(default_factory=list, description="检索关键词（中英文）")
    apis: list[str] = Field(default_factory=list, description="可能用到的 CATIA API（接口.成员 或 成员名）")
