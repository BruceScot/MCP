请根据需求规格编写 catia-mcp 工具模块。目标：{lang_name}。

## 需求规格
```json
{spec}
```

规格 behaviour 中的每条功能都必须实现。优先用下面给出的 catia-mcp 内部接口和 API；没有列出的成员确实要用时，在步骤中注明“需要确认”，不要凭经验编造属性名或方法名。

## catia-mcp 约定（必须遵守）
{rules}

## catia-mcp 内部接口（签名摘要）
{internal_api}

## 共享参数类型 catia_mcp/tools/_types.py
```python
{types}
```

## 示例模块 catia_mcp/tools/measure.py（风格参考）
```python
{example}
```

## 已有工具（不要重名，能直接调用的不要重写）
{existing}

## 可用的 CATIA API
{api}

## 相似的历史案例代码
{cases}

先用几行列出实现步骤（每个工具做什么、用到哪些内部接口或 COM 成员、落实规格 behaviour 的第几条），然后输出一个 ```python 代码块：完整的模块（模块 docstring、导入、工具函数）。工具名、参数名、返回字段与需求规格一致。
