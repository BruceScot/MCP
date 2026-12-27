# KBE .NET 函数库用法（C# 和 VB.NET 共用）

写明怎样用 Kbe 运行时和函数库落实通用规则（rules/rules_catia.md，编号 G / P）。两种语言的语法差异在各自的约定里。

## 对话框、输入和输出
- 需求要求“启动后弹出对话框输入参数、确定执行、取消退出”时，用平台的参数对话框：先对每个输入调用 `Kbe.Field("名称", "说明", "默认值")`，再 `Kbe.ShowForm("标题")`，它返回 false 时直接结束（用户取消，不修改模型），之后照常用 `Kbe.Arg` 读取。不要自己写 Form / ShowDialog：自动测试会被卡住。不要在 ShowForm 之前调用 `Kbe.Arg`（设计师运行时会先多弹出输入框）；也不要按“输入是否为空”决定弹不弹对话框：测试给出的输入会预填在对话框中，测试时不弹框。
- 需求要求用户在 CATIA 中选择零件 / 实例 / 元素时，在对话框中用 `Kbe.PickField("名称", "说明", "过滤类型")`（第三个参数是 CATIA 选择过滤类型，不是默认值；装配中的零部件实例用 `"Product"`），与 `Kbe.Field` 一起声明，再 `Kbe.ShowForm`；之后 `Kbe.Arg("名称", "")` 得到所选对象的名称（实例名如 `Part2.1`），再按名称查找对象。不要直接调用 `SelectElement2` / `SelectElement3`（自动测试会一直等待点选），也不要因为不能写窗体就去掉选择这项需求。
- 每个业务步骤开始时调用 `Kbe.Step("步骤说明")`，出错时平台会报告是哪一步失败的；关键结果用 `Kbe.Result("键", 值)` 输出；提示用 `Kbe.Message`；主动报错用 `Kbe.Fail("原因")`。
- 需求要求结果显示在对话框中（输入和结果在同一个对话框、只弹一次、可以反复计算）时：用 `Kbe.Field` / `Kbe.PickField` 声明输入，`Kbe.OutputField` 声明每个结果项，然后 `Kbe.ShowTool("标题", Calculate)`（VB.NET 写 `AddressOf Calculate`）；计算写在 `Calculate` 中（用 `Kbe.Arg` 读输入，`Kbe.Result(结果项名称, 值)` 输出，结果项名称与 OutputField 相同）。不要循环调用 `Kbe.ShowForm`，不要用 `Kbe.Message` 弹框显示结果。
- 对话框只显示设计师需要看的结果：需求或规格没有明确要求显示的计算结果不要声明 `Kbe.OutputField`（用 `Kbe.Result` 记到日志里，测试照样能检查）；确实需要时只显示少量（一般不超过 3 项）关键结果，不要把中间量、元素名称、每一步的数值都放进对话框，`Kbe.Message` 也只写一句结论。对话框的布局由运行时负责：输入、结果和按钮在左侧（宽 l），按钮多时自动换行；图表和 AI 对话在右侧（再宽 l），高度不超过 l，不用在代码中设置尺寸。
- 对话框中的固定选项（单选、下拉，如方向、模式）用 `Kbe.ChoiceField("名称", "说明", "选项1|选项2", "默认项")`；额外的按钮（如“上一步”“下一步”“复位”、手动步进）在 `Kbe.ShowTool` 之前用 `Kbe.ActionButton("按钮文字", 方法)`（VB.NET 写 `AddressOf 方法`）声明；对话框中的曲线图用 `Kbe.Chart("标题", "横轴说明", "纵轴说明")` 声明，计算中 `Kbe.ChartPoint("曲线名", x, y)` 加点。ChoiceField 在 `Kbe.ShowForm` 和 `Kbe.ShowTool` 中都能用，ActionButton 和 Chart 只能和 `Kbe.ShowTool` 一起用。不要用文本框代替选项或按钮，也不要因为“对话框做不到”而删掉这些需求。

## Kbe 函数和 CATIA 接口
- 建模优先用 Kbe 库函数：更新、隐藏过程元素、停用建不出来的元素、放到规定的位置，都在函数内部完成（规则 G07～G10、G13、P01）。调用后不要再整体 `Kbe.Update(part)`；检查结果用 `Kbe.InspectShape` / `Kbe.MeasureInPart`。建不出来时函数抛出 `KbeException`，说明是哪个元素。
- 自己用 HybridShapeFactory 建的线框 / 曲面元素：`geoSet.AppendHybridShape(elem)`，再 `part.UpdateObject(elem)`；更新失败时 `part.Inactivate(elem)` 后报错。
- 规则 G13 的位置：配方和函数说明里的 geoSet 用 `Kbe.RunGeo(part)`，constructionSet 用 `Kbe.ProcessSet(part, name + "_Construction")`，草图函数的 body 传空；实体自动建在 `Kbe.RunBody(part)`。不要自己另建几何图形集，也不要写 `part.InWorkObject = part.MainBody`。
- “朝哪一侧、保留哪一侧”的参考元素（toward、outside）直接传点或实体，几个文字实体就传 `Kbe.ArgList("名称")`，由函数取平均重心，不用自己算重心建点。
- 空参数有两种：Kbe 函数的可选对象参数（如 FlangeSupport 的 body）不给时传 `null`（VB.NET 传 `Nothing`）；直接调用 CATIA 的 COM 方法要传“空”时（如 `loft.AddSectionToLoft(r, 1, Nothing)`）传 `Kbe.Nothing`，否则 CATIA 报“类型不匹配”（DISP_E_TYPEMISMATCH，任务 50）。
- 曲面类输入（规则 G04）用 `Kbe.MultiPickField` 读取，再 `Kbe.Join(part, geoSet, Kbe.ArgList("名称"), 结果名)`，三种情况都由它处理。
- 草图转空间曲线（规则 G05）用 `Kbe.SketchToCurve`；`Kbe.Project` / `Kbe.ProjectAlong` 遇到草图时会自动先转。
- 沿某个方向投影用 `Kbe.ProjectAlong(part, geoSet, 元素或草图, 支持面, 方向, 名称)`（方向可以是直线、平面或 double[3]）；不要自己给 `HybridShapeProject.Direction` 赋 Reference，它只接受 `HybridShapeDirection`（`AddNewDirection` / `AddNewDirectionByCoord`）。
- 无限长直线（规则 G06）用 `Kbe.AddLineInfinite(part, geoSet, 点, 方向, 名称)`，再 `Kbe.Intersect`；`AddLinePtDir` 建的是有限长直线。
- 核对结果（规则 G11）用 `Kbe.Result` 显示，不符合预期时用 `Kbe.Log` 写警告。
- 不要自己写“按几何集前后差集删除新元素”的清理：过程元素在别的几何集里，会缺少输入（任务 45）。Kbe 函数失败时自己处理；确实要撤销整步时用 `Kbe.DeleteObject` 删这一步返回的结果元素和它的过程数据，或者保留并隐藏。
- 跨零件的元素（规则 G12）用 `Kbe.CopyToComponent` 复制到建模的零件。
- 需要 CATIA 往数组里写值的方法（`GetAbsoluteAxisData`、`GetEndPoints`、`GetCoordinates` 等）不要在程序里直接调用：通过 dynamic 调用时数组读回全是 0（任务 66）。改用 Kbe 的查询函数（如 `Kbe.GetCurveEnds`、`Kbe.GetLineDirection`、`Kbe.GetPlaneNormal`、`Kbe.ListSketchGeometry`）。
- 活动文档用 `Kbe.ActivePart()`（零件）或 `Kbe.ActiveProduct()`（产品 / 装配）取得，不要直接用 `Kbe.Catia.ActiveDocument`。

## 旋转校核和运动机构
- 旋转校核（部件绕轴转动时与另一部件的距离 / 干涉）：先取原位置 p0 = `Kbe.GetPosition(product, inst)`，每个角度 `Kbe.SetPosition(product, inst, Kbe.Rotated(p0, 轴上一点, 轴方向, 角度))`（总是从 p0 算，不要逐步累加），再 `Kbe.MinDistance`；距离为 0 时用 `Kbe.CheckInterference` 取穿透深度。转动和测量放在 `try` 中，`finally` 里 `Kbe.SetPosition(product, inst, p0)` 放回原位。轴取自模型中的直线时用 `Kbe.LineAxis`。
- 知识库规范或选型要求用 DMU Kinematics（运动机构）做旋转校核时：机构 m = `Kbe.AddMechanism(product, 固定件)`，`Kbe.AddRevoluteJoint(m, product, 固定件, 轴线, 平面, 转动件, 轴线, 平面)`，每个角度 `Kbe.DriveAngle(m, 角度)`（绝对角度，不要累加）后再测量 / 干涉，`finally` 里 `Kbe.DriveAngle(m, 0)` 复位；不要再用 SetPosition 转动。需要把每步的干涉对象留在 CATIA 中时用 `Kbe.SaveInterference`（每步一个名称）。需要在 CATIA 中显示每步的距离（3D 中的距离线和数值）时，每步用 `Kbe.SaveDistance(product, 件1, 件2, 名称)` 代替 `Kbe.MinDistance`（每步一个名称，如 `Dist_030deg`）；CATIA 没有可用的 3D 文字标注接口，不要去找。重新计算前用 `Kbe.RemoveKbeObjects(product, 前缀)` 删掉上一次留下的同前缀对象。两个零件里没有与转轴垂直的平面时，用 `Kbe.AddPlaneNormal` 在各零件中过转轴上同一点建一个。

## 程序运行中请 AI 判断
- 程序运行中遇到代码无法判断的事（需要推理或看图），或现有 Kbe 函数和 CATIA API 都做不到的操作：分别用 `Kbe.Ask("问题", 数据)`、`Kbe.Look("问题")`、`Kbe.Agent("要做的事和结果要求", 数据)`。AI 的回答和每一步修改都会先弹框给设计师确认；返回 null 表示设计师取消，必须处理（例如 `Kbe.Fail("设计师取消了 AI 判断")`）。回答第一行是结论。能用代码算出或用 Kbe 函数完成的，不要交给 AI。
