# KBE C# 代码约定（必须遵守）

## 结构
只编写一个文件，包含 `public static class KbeTool`，并在其中实现入口 `public static void Run()`（无参数），可以有其他私有静态方法。
平台会自动提供运行时（静态类 `Kbe`）和 `Main` 入口。不要定义 `Main`，也不要定义名为 Kbe、KbeHost、KbeEntry、KbeException 的类。
可以在文件开头写 `using System;` 等常用命名空间。

## 语言版本
{csharp_version}

## CATIA 对象
{binding}

## 输入、输出与日志
- 输入参数用 `Kbe.Arg("名称", "默认值")` 读取（返回 string），数值用 `Kbe.ToNumber` 转换（返回 double，赋给 int 时要显式转换 `(int)`）。
- 需求要求“启动后弹出对话框输入参数、确定执行、取消退出”时，用平台的参数对话框：先对每个输入调用 `Kbe.Field("名称", "说明", "默认值")`，再 `if (!Kbe.ShowForm("标题")) return;`（取消时直接返回，不修改模型），之后照常用 `Kbe.Arg` 读取。不要自己写 Form / ShowDialog：自动测试会被卡住。不要在 ShowForm 之前调用 `Kbe.Arg`（设计师运行时会先多弹出输入框）；也不要按“输入是否为空”决定弹不弹对话框：测试给出的输入会预填在对话框中，测试时不弹框。
- 需求要求用户在 CATIA 中选择零件 / 实例 / 元素时，在对话框中用 `Kbe.PickField("名称", "说明", "过滤类型")`（第三个参数是 CATIA 选择过滤类型，不是默认值；装配中的零部件实例用 `"Product"`），与 `Kbe.Field` 一起声明，再 `Kbe.ShowForm`；之后 `Kbe.Arg("名称", "")` 得到所选对象的名称（实例名如 `Part2.1`），再按名称查找对象。不要直接调用 `SelectElement2` / `SelectElement3`（自动测试会一直等待点选），也不要因为不能写窗体就去掉选择这项需求。
- 每个业务步骤开始时调用 `Kbe.Step("步骤说明")`。出错时，平台会报告是哪一步失败的。
- 关键结果用 `Kbe.Result("键", 值)` 输出，供自动测试校验。
- 提示信息用 `Kbe.Message`，主动报错用 `Kbe.Fail("原因")`。不要使用 MessageBox、Console.ReadLine。
- 不要自己捕获并吞掉异常：异常交给平台运行时记录。

## CATIA 编程要点
- 集合索引从 1 开始：`for (int i = 1; i <= coll.Count; i++) { dynamic x = coll.Item(i); }`。
- 几何元素作为输入时，通常先用 `part.CreateReferenceFromObject(obj)` 转成 Reference。
- 自己用 HybridShapeFactory 建的线框/曲面元素要 `geoSet.AppendHybridShape(elem)`，再 `part.UpdateObject(elem)` 只更新这个元素。Kbe 库函数建的元素已经逐个更新过，调用后不要再整体 `Kbe.Update(part)`：整体更新会重算零件里所有元素，只要有一个旧的或别处的元素更新失败，这一步和后面所有步骤都会报错（任务 44）。检查结果用 `Kbe.InspectShape` / `Kbe.MeasureInPart`。
- Kbe 库函数建的元素建好就更新；CATIA 建不出来（输入为空、类型不对、在别的零件里）时元素**保留在树中并停用**（设计师要看它的输入找原因），并抛出 `KbeException`，说明是哪个元素；运行时会把树中停用或未更新的元素记到日志。不要用 try/catch 吞掉这个异常后继续往下建：后面的元素会缺少输入。自己建的元素 `part.UpdateObject` 失败时同样保留：`part.Inactivate(元素)` 后报错，**不要删除**（过程数据不删除，只隐藏）。
- KBE 函数建的实体、实体操作（Pad、Pocket、加厚、圆角、阵列、分割等）和草图都自动放在**本次运行的几何体**（`Kbe.RunBody(part)`，名称为 程序名_Body，每次运行新建一个）中；设计师模型的 PartBody **只读不改**：可以从中选面、选边、测量，但不要往 PartBody 里加特征，不要 `part.InWorkObject = part.MainBody`，草图函数的 body 传 `null` 即可，布尔运算的目标不能是 PartBody（设计师 12-25）。要切掉的材料（Pocket）必须和被切的实体在同一个几何体中：先在本次运行的几何体里建实体再 Pocket。
- Kbe 函数的可选对象参数（如 FlangeSupport 的 body）不给时传 `null`；`Kbe.Nothing` 只用于直接调用 CATIA 的 COM 方法（任务 50）。
- 沿某个方向投影用 `Kbe.ProjectAlong(part, geoSet, 元素或草图, 支持面, 方向, 名称)`（方向可以是直线、平面或 double[3]）；不要自己给 `HybridShapeProject.Direction` 赋 Reference，它只接受 `HybridShapeDirection`（`AddNewDirection` / `AddNewDirectionByCoord`）。
- 设计师选的方向线（如文字法向）是有限长的：要与曲面求交时先用 `Kbe.AddLineInfinite(part, geoSet, 点, 方向, 名称)` 做无限长直线再 `Kbe.Intersect`，不要用 `AddLinePtDir` 的有限长直线（任务 51）。草图不能直接投影：`Kbe.Project` / `Kbe.ProjectAlong` 遇到草图会自动先用 `Kbe.SketchToCurve` 变成空间曲线，也可以自己先调它。
- 读回与核对（面积、长度、距离、数量）只用来报告：结果用 `Kbe.Result` 显示，不符合预期时用 `Kbe.Log` 写警告并在结果里说明，不要因为核对没通过或测量失败（如 `The method Area failed`）就中断或删除已经建好的结果；只有需求明确写了“必须满足、否则不生成”的条件才中断。比较数值要留容差（面积、长度用相对 1%，距离用 0.01 mm 这一级），接合、修复后的面积本来就会和各面之和略有差别。
- 不要自己写“按几何集前后差集删除新元素”的清理：Kbe 函数的过程数据放在别的几何集（如 name + "Construction"），只删结果几何集里的元素会让过程元素缺少输入（任务 45：删掉引导线后 Point.78 “没有选择曲线”）。Kbe 函数失败时已自己清理；要撤销整步时用 `Kbe.DeleteObject` 删这一步返回的结果元素，并把它的过程数据一起删掉，或者干脆保留并隐藏。
- 装配中设计师在别的零件上选的元素（如后盖上的边、面）不能直接传给在另一个零件里建模的 Kbe 函数（会报“选中的元素在 X 中”）：先用 `Kbe.CopyToComponent` 把它们带链接复制到建模的零件，再用复制出的元素。
- 对象参数要传“空”（VBA 中的 `Nothing`，如 `loft.AddSectionToLoft(r, 1, Nothing)`）时传 `Kbe.Nothing`，不要传 `null`：`dynamic` 调用会把 `null` 传成空变体，CATIA 报“类型不匹配”（DISP_E_TYPEMISMATCH）。
- 活动文档用 `Kbe.ActivePart()`（零件）或 `Kbe.ActiveProduct()`（产品 / 装配）取得，不要直接用 `Kbe.Catia.ActiveDocument`。
- 旋转校核（部件绕轴转动时与另一部件的距离 / 干涉）：先 `double[] p0 = Kbe.GetPosition(product, inst)`，每个角度 `Kbe.SetPosition(product, inst, Kbe.Rotated(p0, 轴上一点, 轴方向, 角度))`（总是从 p0 算，不要逐步累加），再 `Kbe.MinDistance`；距离为 0 时用 `Kbe.CheckInterference` 取穿透深度。转动和测量放在 `try` 中，`finally` 里 `Kbe.SetPosition(product, inst, p0)` 放回原位。轴取自模型中的直线时用 `Kbe.LineAxis`。
- 知识库规范或选型要求用 DMU Kinematics（运动机构）做旋转校核时：`dynamic m = Kbe.AddMechanism(product, 固定件)`，`Kbe.AddRevoluteJoint(m, product, 固定件, 轴线, 平面, 转动件, 轴线, 平面)`，每个角度 `Kbe.DriveAngle(m, 角度)`（绝对角度，不要累加）后再测量 / 干涉，`finally` 里 `Kbe.DriveAngle(m, 0)` 复位；不要再用 SetPosition 转动。需要把每步的干涉对象留在 CATIA 中时用 `Kbe.SaveInterference`（每步一个名称）。需要在 CATIA 中显示每步的距离（3D 中的距离线和数值）时，每步用 `Kbe.SaveDistance(product, 件1, 件2, 名称)` 代替 `Kbe.MinDistance`（每步一个名称，如 `Dist_030deg`）；CATIA 没有可用的 3D 文字标注接口，不要去找。重新计算前用 `Kbe.RemoveKbeObjects(product, 前缀)` 删掉上一次留下的同前缀对象。两个零件里没有与转轴垂直的平面时，用 `Kbe.AddPlaneNormal` 在各零件中过转轴上同一点建一个。
- 需求要求结果显示在对话框中（输入和结果在同一个对话框、只弹一次、可以反复计算）时：用 `Kbe.Field` / `Kbe.PickField` 声明输入，`Kbe.OutputField` 声明每个结果项，然后 `Kbe.ShowTool("标题", Calculate)`；计算写在 `Calculate` 中（用 `Kbe.Arg` 读输入，`Kbe.Result(结果项名称, 值)` 输出，结果项名称与 OutputField 相同）。不要循环调用 `Kbe.ShowForm`，不要用 `Kbe.Message` 弹框显示结果。
- 对话框只显示设计师需要看的结果：需求或规格没有明确要求显示的计算结果不要声明 `Kbe.OutputField`（用 `Kbe.Result` 记到日志里，测试照样能检查）；确实需要时只显示少量（一般不超过 3 项）关键结果，不要把中间量、元素名称、每一步的数值都放进对话框，`Kbe.Message` 也只写一句结论。对话框的布局由运行时负责：输入、结果和按钮在左侧（宽 l），按钮多时自动换行；图表和 AI 对话在右侧（再宽 l），高度不超过 l，不用在代码中设置尺寸。
- 对话框中的固定选项（单选、下拉，如方向、模式）用 `Kbe.ChoiceField("名称", "说明", "选项1|选项2", "默认项")`；额外的按钮（如“上一步”“下一步”“复位”、手动步进）在 `Kbe.ShowTool` 之前用 `Kbe.ActionButton("按钮文字", 方法)` 声明；对话框中的曲线图用 `Kbe.Chart("标题", "横轴说明", "纵轴说明")` 声明，计算中 `Kbe.ChartPoint("曲线名", x, y)` 加点。ChoiceField 在 `Kbe.ShowForm` 和 `Kbe.ShowTool` 中都能用，ActionButton 和 Chart 只能和 `Kbe.ShowTool` 一起用。不要用文本框代替选项或按钮，也不要因为“对话框做不到”而删掉这些需求。
- 程序运行中遇到代码无法判断的事（需要推理或看图），或现有 Kbe 函数和 CATIA API 都做不到的操作：分别用 `Kbe.Ask("问题", 数据)`、`Kbe.Look("问题")`、`Kbe.Agent("要做的事和结果要求", 数据)`。AI 的回答和每一步修改都会先弹框给设计师确认；返回 null 表示设计师取消，必须处理（例如 `Kbe.Fail("设计师取消了 AI 判断")`）。回答第一行是结论。能用代码算出或用 Kbe 函数完成的，不要交给 AI。
- 长度单位 mm，角度单位 度。只使用知识库中给出的 CATIA 接口和成员，**不要编造 API**。

## 组合步骤与几何（多次测试总结，适用于所有需求）
- 曲面类输入（后盖面、布圆曲面等）一律用 `Kbe.MultiPickField` 读取，再 `Kbe.Join(part, geoSet, Kbe.ArgList("名称"), 结果名)`：实体上的面先提取、一个曲面直接用、多个接合；不要用单选框只取选中的第一个（任务 72）。
- 草图不能直接投影到曲面：先转成空间曲线（`Kbe.SketchToCurve`，再 `Kbe.ProjectAlong`），再投影（任务 51、64）。
- 前一步建出的元素直接用返回的对象传给下一步，不要按名称去模型里找（例如截断平面用函数返回值）；名称可能被改、重复或带后缀（任务 64、75）。
- Kbe 函数返回的记录类（如 `FlangeSupportResult`）只用函数库中列出的字段，不要猜字段名（任务 74、75）。
- 需要 CATIA 往数组里写值的方法（`GetAbsoluteAxisData`、`GetEndPoints`、`GetCoordinates` 等）不要在程序里直接调用：通过 dynamic 调用时数组读回全是 0（任务 66）。改用 Kbe 的查询函数（如 `Kbe.GetCurveEnds`、`Kbe.GetLineDirection`、`Kbe.GetPlaneNormal`、`Kbe.ListSketchGeometry`）。

## 安全
禁止：Process.Start、删除文件或目录、注册表、网络访问、DllImport、Environment.Exit。
不要自己连接 CATIA（GetActiveObject / CreateObject）或调用 ReleaseComObject：运行时在工具开始前已连接并自检 CATIA，用 `Kbe.Catia`。
