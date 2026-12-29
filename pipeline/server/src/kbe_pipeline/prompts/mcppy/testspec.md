请为下面的 catia-mcp 新工具设计自动测试。测试时平台把新模块临时加载到执行节点的 catia-mcp 中，在一个全新的测试零件上调用新工具，再检查结果。

## 需求规格
```json
{spec}
```

## 验收标准（编号）
{acceptance}

## 工具模块（{lang_name}）
```python
{code}
```

## 准备测试模型时可用的 catia-mcp 工具
{tools}

## 验证时可用的只读 catia-mcp 工具（tool_value 断言）
{verify_tools}

{feedback}

要求：
1. setup：用上面的工具构造一个**全新的**测试模型，第一步必须是 catia_new_part（产品工具用 catia_new_product，再用 catia_add_new_part 加入零件：之后的零件工具建在刚加入的零件里，回到另一个零件用 catia_edit_component，摆放用 catia_set_position）。只构造新工具运行所需的前提（几何集、点、草图、参数等）；新工具本身要创建的东西不要放进 setup。
2. tool：被测的新工具名（模块中的 catia_ 函数名）。
3. inputs：新工具的参数 名称 → 值。值一律写成字符串：数字写 "10"，布尔写 "true"，列表或对象写 JSON（如 "[1, 2, 3]"），平台按 JSON 解析后传给工具。
4. assertions：每条验收标准都要有断言覆盖，criteria 填验收标准编号。第一条必须是 {{"type": "macro_ok"}}（这里表示工具调用成功）。可用类型：
   - macro_ok：工具调用成功；macro_error：工具按预期报错，text = 报错中应包含的文字（可选）
   - result_value：name = 新工具返回结果中的字段路径（如 count、points.0.x、curves[name=Spline.1].length_mm），expected = 期望值（+ tolerance / rel_tolerance）或 min / max；布尔字段 expected 写 "true" / "false"
   - update_ok、object_exists / object_absent、object_count（name_prefix 必须同时给出 type_contains）、parameter_value、volume_between：检查模型状态
   - tool_value：调用上面的只读工具读回模型状态（tool、args、path、expected 或 min / max）。path 必须落到标量字段（数字、字符串或布尔），不能指向整棵树或整个对象，否则断言永远不成立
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
5. reopen：一般为 false。
6. scenarios：在同一个测试模型上依次再调用工具，每个场景有自己的 inputs（只写与主运行不同的参数）和 assertions，可指定 tool 调用模块中的另一个工具。用于多组输入、错误输入（macro_error）、重复调用。重复调用时新对象与已有对象重名会被 CATIA 自动改名（追加 .1 等后缀），不会覆盖同名对象，断言按追加后的实际名称和数量编写。不需要时为空列表。
7. 一条验收标准包含几个要求时（如“报错，错误信息包含 X，且模型不变”），拆成几条断言（macro_error + text、model_unchanged），criteria 都填这条标准的编号，不要整条放进 manual_checks。
8. manual_checks：一般为空列表（新工具本身就是要开发的功能；需要的准备步骤用 setup 完成）；确实无法自动验证的验收标准写在这里留给评审人人工核对。
