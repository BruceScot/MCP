请为下面的 catia-mcp 新工具设计实现方案。目标：{lang_name}。

## 需求规格
```json
{spec}
```

## catia-mcp 约定
{rules}

## catia-mcp 内部接口（签名摘要）
{internal_api}

## 相关的 CATIA API（来自 R34 API 库）
{api}

## 相似的历史案例
{cases}

## 需要落实的功能（需求规格 behaviour，编号）
{behaviour}

要求：
- 规格中的每条功能都要有步骤落实：步骤的 behaviour 填它落实的功能编号，所有编号都要出现。对话框 / 界面、输入校验、取消退出、提示信息、结果汇总这类没有 CATIA API 的功能也要写成步骤（apis 可以为空），不能省略。
- approach 写明工具名、组名、tier（read / write）、参数和返回字段。
- steps 中每一步列出要用到的 CATIA API（写成 接口.成员），helpers 中写用到的 catia-mcp 内部接口（如 s.part_doc、refs.resolve、safe_get）。
- 上面没有列出的 API 如果确实需要，可以写出来，但必须在 risks 中说明“需要确认 API 是否存在”。不要凭经验编造属性名（例如把方法 SetCurve(1, ref) 写成属性 FirstCurve）。
