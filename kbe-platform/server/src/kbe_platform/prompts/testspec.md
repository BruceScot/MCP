请为下面的 KBE 工具设计自动测试。

## 需求规格
```json
{spec}
```

## 工具代码（{lang_name}）
```{fence}
{code}
```

## 准备测试模型时可用的 catia-mcp 工具
{tools}

{feedback}

要求：
1. setup：用上面的工具构造一个**全新的**测试模型，第一步必须是 catia_new_part。只构造工具运行所需的前提条件（如需要的几何集、草图、参数）。工具代码本身要创建的东西不要放进 setup。
2. inputs：给工具输入参数赋值（名称与 KBE_Arg 中使用的名称一致）。
3. assertions：根据验收标准编写断言。第一条必须是 {{"type": "macro_ok"}}。可用类型：
   - macro_ok：工具运行无错误（宏或程序）
   - update_ok：零件更新无错误
   - object_exists / object_absent：name = 对象名
   - object_count：name_prefix 或 type_contains，加 min / max；按名称前缀统计几何元素时，必须同时给出 type_contains（如 Point），否则同名前缀的几何集等容器对象也会被计入
   - parameter_value：name = 参数名，expected = 期望值（可带单位），tolerance = 容差
   - result_value：name = KBE_Result 的键，expected = 期望值
   - volume_between：min / max（mm³），可选 body
   - log_contains：text
