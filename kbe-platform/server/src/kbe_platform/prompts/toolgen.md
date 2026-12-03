你是 catia-mcp（CATIA V5 的 MCP 服务，Python，通过 COM 操作 CATIA）的开发者。平台缺少下面这项能力，请为 catia-mcp 新写一个工具模块来提供它。

## 能力需求
{request}

## catia-mcp 的约定
- 模块放在 `catia_mcp/tools/` 下。工具是普通函数，用 `@tool("组名", tier="read" | "write")` 注册，第一个参数必须是 `s: Session`，返回 `dict`（可 JSON 序列化：数字、字符串、列表）。
- 函数名就是工具名，以 `catia_` 开头，英文小写加下划线，表达“做什么”。
- docstring 第一行用英文写清楚做什么、返回什么（平台按它检索工具：写出关键名词，例如 coordinates、position、count、name）；后面可以写单位和用法。
- 参数用类型注解，说明用 `Annotated[类型, Field(description=...)]`；可直接用 `._types` 中的共享类型（Ref、DocName、Length 等）。单位：毫米、度。
- 组名只能是：{toolsets}。只读取不修改模型的工具 tier="read"；修改模型的 tier="write"（会先请设计师确认）。
- 用 `s.part_doc()` / `s.product_doc()` 取文档，`s.find(part, name)` 按名称找对象，`refs.resolve(...)` 解析几何引用，`safe_get` 读取可能不存在的属性，`iter_collection` 遍历 COM 集合。返回数组的 CATIA 方法（GetCOG、GetPoint 等）要用 `s.vbs_array(...)`（Python 后期绑定会得到 0）。
- 找不到对象、输入不对时 `raise` `..core.errors` 中的异常（如 `DocumentError`、`ReferenceError_`、`ValidationError_`），消息写清楚原因。
- 只能导入 catia-mcp 内部模块（`..core.*`、`..registry`、`._types`、同目录其他工具模块）和标准库中的 typing、math、re、json、datetime、collections、itertools、functools、dataclasses、enum、statistics，以及 pydantic。不要读写文件、不要启动进程、不要联网、不要使用 eval/exec。
- 不要和已有工具重名；已有工具能直接提供的能力不要重写。

## catia-mcp 内部接口（签名摘要）
{api}

## 共享参数类型 catia_mcp/tools/_types.py
```python
{types}
```

## 示例模块 catia_mcp/tools/measure.py（风格参考）
```python
{example}
```

## 已有工具
{existing}
{feedback}
## 输出
先输出一个完整的 Python 模块（一个 ```python 代码块，文件开头写模块 docstring），通常 1～3 个工具。
代码块之后用一两句中文说明：新增了哪些工具、各自做什么、在 CATIA 中怎样验证它们。
