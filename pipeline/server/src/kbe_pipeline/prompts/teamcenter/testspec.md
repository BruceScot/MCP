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

## 代码中的名字（断言中的结果键、对象名以此为准，不要另起名字）
{outputs}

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
   - macro_error：程序按预期报错并停止（错误输入的场景）；text = 报错中应包含的文字（可选）
   - result_value：name = Kbe.result 的键，expected = 期望值（或 min / max）
   - log_contains：text
   - tool_value：调用上面的只读工具，tool = 工具名，args = 参数，path = 结果中的字段（点分隔，如 count、objects.0.props.object_name），再用 expected（+ tolerance）或 min / max 判断。path 必须落到标量字段（数字、字符串或布尔），不能指向整个对象或整棵结果树，否则断言永远不成立。path 中按字段值找列表项写 objects[object_name=Test1].uid，列表长度写 objects.#；expected 和 args 中可以写 {{result.键}} 引用程序本次输出的值（如 args = {{"uid": "{{result.uid}}"}}），数值比较可用 rel_tolerance（相对误差）
   不要使用 update_ok、object_exists、parameter_value、volume_between 等 CATIA 断言。程序新建的对象会在验证之后删除，验证时它们仍然存在。
4. reopen：保持为 false。
5. scenarios：主运行之后依次再运行程序，每个场景有自己的 inputs（只写与主运行不同的参数）和 assertions。用于重复运行、多组输入、错误输入（断言用 macro_error）。所有运行新建的对象都会在验证之后删除。不需要时为空列表。这些情况不要列入 manual_checks。
6. manual_checks：某条验收标准用上面的断言类型、只读工具和 scenarios 都无法自动验证时，不要勉强编写、也不要省略，写在这里留给评审人人工核对（criteria：验收标准编号；how：在 Teamcenter 中怎样核对；reason：为什么自动验证不了）。任务不会因此停下。能自动验证时保持为空列表。
