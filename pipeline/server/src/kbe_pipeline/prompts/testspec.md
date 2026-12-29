请为下面的 KBE 工具设计自动测试。

## 需求规格
```json
{spec}
```

## 验收标准（编号）
{acceptance}

## 工具代码（{lang_name}）
```{fence}
{code}
```

## 代码中的名字（断言中的结果键、对象名以此为准，不要另起名字）
{outputs}

## 准备测试模型时可用的 catia-mcp 工具
{tools}

## 验证时可用的只读 catia-mcp 工具（tool_value 断言）
工具说明是英文，请按含义对照验收标准（如 point xyz = 点坐标，distance = 距离，clash = 干涉）。
{verify_tools}

{feedback}

要求：
1. setup：用上面的工具构造一个**全新的**测试模型。规格的目标文档是零件时，第一步必须是 catia_new_part；是产品（装配）时，第一步必须是 catia_new_product（之前不要另建零件），再用 catia_add_new_part 加入零件：之后的草图、凸台等零件工具都建在刚加入的零件里（零件自己的坐标），回到另一个零件用 catia_edit_component，摆放零件用 catia_set_position。只构造工具运行所需的前提条件（如需要的几何集、草图、参数）。工具代码本身要创建的东西不要放进 setup。
2. inputs：给工具输入参数赋值（名称与 KBE_Arg 中使用的名称一致）。
3. assertions：根据验收标准编写断言，每条断言的 criteria 填它验证的验收标准编号；每条验收标准都要有断言覆盖。第一条必须是 {{"type": "macro_ok"}}。可用类型：
   - macro_ok：工具运行无错误（宏或程序）
   - macro_error：工具按预期报错并停止（用于错误输入的场景）；text = 报错中应包含的文字（可选）
   - update_ok：零件更新无错误
   - object_exists / object_absent：name = 对象名
   - object_count：name_prefix 或 type_contains，加 min / max；按名称前缀统计几何元素时，必须同时给出 type_contains（如 Point），否则同名前缀的几何集等容器对象也会被计入
   - parameter_value：name = 参数名，expected = 期望值（可带单位），tolerance = 容差
   - result_value：name = KBE_Result 的键，expected = 期望值（或 min / max）
   - volume_between：min / max（mm³），可选 body
   - log_contains：text
   - tool_value：调用上面的只读工具，tool = 工具名，args = 参数，path = 结果中的字段（点分隔，如 volume_mm3、conflicts.0.value_mm），再用 expected（+ tolerance）或 min / max 判断。path 必须落到标量字段（数字、字符串或布尔），不能指向整棵树或整个对象（如 catia_get_tree 的 tree），否则是拿对象和值比较，断言永远不成立；需要树里的信息时用 object_exists / object_count 等专用断言，或从工具的返回中取具体标量字段。
     - path 指向数值列表时，可用 order 检查顺序（increasing 严格递增、decreasing 严格递减、non_decreasing 不减、non_increasing 不增），例如用 catia_list_points（args 给 geo_set 或 name_prefix）的 x 检查“各点 X 坐标递增”，用 count 检查点数
   - model_unchanged：这次运行前后模型中的对象完全相同（没有新增、没有删除），用于“报错时模型不变”“重复运行不产生新元素”
   - object_exists / object_count 可加 parent = 所在几何集或实体名，检查对象建在指定的几何集下
   - 引用本次运行的返回值：expected、tool_value 的 args、object_exists 的 name / parent 中可以写 {{result.字段路径}}，验证时替换为本次运行实际返回的值。被测对象的名称、期望值来自返回结果时一律这样写，不要猜（例如新元素可能叫 Blend.1 也可能叫用户指定的名字）：
     - 测量本次创建的元素：tool_value，tool = catia_measure，args = {{"target": "{{result.name}}"}}，path = area_mm2，min = 0.000001
     - 两个值互相比较（如测量值与返回值一致）：expected = "{{result.area_mm2}}"，rel_tolerance = 0.001（相对误差 0.1%）；也可用 tolerance 给绝对误差
   - 字段路径：点分隔（a.b.0.c）；列表中按字段值找某一项写 curves[name=Spline.1].length_mm；列表长度写 curves.# 或 start.#（如“start 是 3 个数值”写 path = start.#，expected = "3"）
   - 严格大于 0 写 min = 一个很小的正数（如 0.000001）
   - 字段名必须与工具说明中写出的返回字段完全一致（如 catia_measure 返回 area_mm2、length_mm，不是 area、length）；说明里没写出的字段不要猜
   - 期望为空列表写 expected = "[]" 或 path 加 .# 并 expected = "0"；不要把 expected 写成 "None" / "null"（要求有值用 min / max）
   - 两个不同计算得到的数值互相比较（工具返回值与 catia_measure 的测量值）时 rel_tolerance 至少 0.001
   - CATIA 估算出来的量（如干涉穿透深度：DMU 网格估计值，干涉为负）不要按输入推算成具体数值写进 expected：与参考工具返回的值比较（expected = "{{result.键}}"，rel_tolerance 至少 0.01，注意程序输出与工具返回的正负号），或只用 min / max 检查范围。数量、类型等确定的结果才写具体值
4. reopen：验收标准要求“保存后重新打开仍然正确”时设为 true：主运行后平台会把测试模型保存、关闭、重新打开，再检查 assertions。否则为 false。
5. scenarios：主运行之后，在**同一个测试模型**上依次再运行工具，每个场景有自己的 inputs（只写与主运行不同的参数）和 assertions。用于：
   - 重复运行（如“重复运行不产生重复元素”“再次运行结果不变”）：inputs 为空，断言检查数量或坐标与第一次相同（期望值按输入算出，写成具体数值）；
   - 多组输入（如“数量为 1 和 20 都正确”）：每组一个场景；注意场景之间模型是累积的，计数时考虑前面运行已创建的元素，或用不同的名称前缀 / 几何集区分；
   - 错误输入（如“数量为 0 时报错且不创建任何点”）：断言用 macro_error，再用 object_count 等检查没有多余的结果。
   - 在对话框中点“取消”（代码用 Kbe.ShowForm 时）：场景 inputs 写 {{"KBE_Cancel": "1"}}，断言用 macro_ok、log_contains（text = CANCELLED）和 model_unchanged。不要用空输入来模拟取消。
   - 在 CATIA 中选择对象（代码用 Kbe.PickField 时）：自动测试不点选，inputs 直接给出所选对象的名称（装配中的零部件给实例名，如 "Part2.1"，必须是 setup 建出来的对象）；点选和自动填入由平台列入人工核对，不要为它写断言
   - 对话框中的选项（代码用 Kbe.ChoiceField 时）：inputs 的值必须是代码中列出的选项文字之一（如 "逆时针"），不能写别的说法。
   - 对话框中的按钮（代码用 Kbe.ActionButton 时，如“下一步”）：inputs 写 {{"KBE_Actions": "下一步,下一步"}}，表示“运行”之后依次点这些按钮（按钮文字与代码一致，逗号分隔）；断言检查点完按钮后的结果。图表（Kbe.Chart）的数据点写在日志中（CHART 曲线名 x y），需要时用 log_contains 检查。
   - 注意：重复运行时新创建的对象若与已有对象重名，CATIA 不会覆盖同名对象，而是自动改名（追加 .1 等后缀）。所以不能假设"再次运行后同名对象的坐标/参数变成新值"；断言应按追加后的实际名称和数量编写（如测量原有同名对象时用第一次运行的值），或用不同的名称前缀 / 几何集避免重名。
   - 两次运行之间要修改测试模型（如移动零件使其不再干涉）：把这些步骤写进该场景的 setup（用上面的准备工具，参数与工具说明一致）；场景的 tool 留空（被测程序不是工具）。
   不需要时为空列表。
6. 重复运行、多组输入、错误输入、保存后重新打开都用 reopen / scenarios 表达，不要列入 manual_checks。
7. manual_checks：某条验收标准用上面的断言类型、只读工具、reopen 和 scenarios（包括组合使用、从结果中取某个字段）都无法自动验证时（例如比较两次运行的结果是否完全相同、外观），不要勉强编写、也不要省略，写在这里留给评审人人工核对（criteria：验收标准编号；how：在 CATIA 中怎样核对；reason：为什么自动验证不了）。一条验收标准包含几个要求时（如“报错且模型不变”），拆成几条断言（macro_error、model_unchanged），criteria 都填这条标准的编号，不要整条放进这里。任务不会因此停下，其余断言照常运行。能自动验证时保持为空列表。
