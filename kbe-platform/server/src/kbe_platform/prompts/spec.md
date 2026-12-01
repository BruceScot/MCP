请把下面的 KBE 工具需求整理成结构化的需求规格。

## 需求标题
{title}

## 需求描述
{description}

{feedback}

## 可参考的知识（设计规范、历史案例）
{knowledge}

要求：
- inputs：列出工具运行时需要用户提供的参数，并给出合理的默认值（用于自动测试）。
- behaviour：按执行顺序描述功能步骤，每一步都要具体到可以写代码的程度。
- acceptance：写成可以在 CATIA 中自动验证的标准，例如“几何集 KBE_Points 中有 5 个点”“参数 Length 等于 20mm”“零件更新无错误”。
- 需求中不明确、需要用户确认的地方写进 open_questions；能合理假设的就直接假设，并在 rules 中注明。
