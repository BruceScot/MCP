请把下面的需求整理成一个 **catia-mcp 新工具** 的结构化需求规格。交付物是 catia-mcp 的一个 Python 工具模块（1～3 个工具），不是宏或程序。

## 需求标题
{title}

## 需求描述
{description}

{feedback}

## 可参考的知识（设计规范、历史案例）
{knowledge}

## catia-mcp 已有的只读工具（自动测试可以用它们读回模型状态）
{verifiable}

要求：
- summary：写明新工具的名称（catia_ 开头，英文小写加下划线）和作用，例如“新增 catia_count_geoset_elements：统计几何集中某类元素的数量”。已有工具能做到的不要重复开发，在 open_questions 中指出。
- inputs：工具的参数（名称用英文，与将来的函数参数一致），给出类型、说明和用于自动测试的默认值。
- behaviour：工具按顺序做什么；说明是只读（read）还是会修改模型（write）。
- outputs：工具返回的 dict 中有哪些字段（字段名用英文，写明单位）。
- acceptance：可以在 CATIA 中自动验证的标准：调用工具后**返回字段的期望值**（如“返回 count 等于 5”）、模型状态（对象名 + 读哪个量 + 期望值），以及错误输入时应报错（如“几何集不存在时报错，错误信息包含 not found”）。
- target_document：工具作用的文档类型（part / product / drawing / any）。
- 规格只描述要做什么，不写怎么实现：behaviour、rules 中不要写 CATIA API 的接口名、属性名、方法名或代码（如 blend.FirstCurve = ref1），选用哪些 API 由方案阶段根据 API 库决定。
- 需求中不明确的地方写进 open_questions；能合理假设的直接假设，并在 rules 中注明。
