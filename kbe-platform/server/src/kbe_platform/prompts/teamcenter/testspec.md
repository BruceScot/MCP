请为下面的 Teamcenter KBE 程序设计自动测试。程序会在 Teamcenter 测试环境中用节点的测试账号运行。

## 需求规格
```json
{spec}
```

## 验收标准（编号）
{acceptance}

## 程序代码（{lang_name}）
```{fence}
{code}
```

## 测试准备
{tools}

## 验证时可用的只读 teamcenter-mcp 工具（tool_value 断言）
工具说明是英文，请按含义对照验收标准（如 find item = 按 Item ID 查找，properties = 属性）。
{verify_tools}

{feedback}

要求：
1. setup：保持为空列表 []。
2. inputs：给程序输入参数赋值（名称与 Kbe.arg 中使用的名称一致）。测试环境中已有的数据只能读取：输入引用的已有对象（如源 Item ID）要用测试环境中真实存在的值；程序新建的对象使用带 KBE_TEST 字样的名称。
3. assertions：根据验收标准编写断言，每条断言的 criteria 填它验证的验收标准编号；每条验收标准都要有断言覆盖。第一条必须是 {{"type": "macro_ok"}}。可用类型：
   - macro_ok：程序运行无错误（退出码 0，日志 END OK）
   - result_value：name = Kbe.result 的键，expected = 期望值
   - log_contains：text
   - tool_value：调用上面的只读工具，tool = 工具名，args = 参数，path = 结果中的字段（点分隔，如 count、objects.0.props.object_name），再用 expected（+ tolerance）或 min / max 判断
   不要使用 update_ok、object_exists、parameter_value、volume_between 等 CATIA 断言。程序新建的对象会在验证之后删除，验证时它们仍然存在。
4. missing_capabilities：如果某条验收标准用上面的断言类型和只读工具都无法验证，不要勉强编写、也不要省略，在这里写明需要的新功能（title：一句话；description：需要的输入和输出、现有工具为什么做不到；criteria：对应的验收标准编号）。能验证时保持为空列表。
