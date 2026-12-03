# M0 现场验证清单（在真实的 CATIA V5R34 上完成）

平台代码已经在模拟 CATIA 上跑通了全流程。下面这些事项只有在真实环境中才能确认。请依次验证，并把结果记在每一项后面。

## 1. catia-mcp 基础

- [ ] 按照 `catia-mcp/docs/R34_VALIDATION.md` 完成 R34 验收（`catia_status`、`catia_diagnose`、建模、测量）。
- [ ] `CATIA_MCP_SAFETY=macro` 时，`python -m catia_mcp --list-tools` 的输出中包含 `catia_run_macro`。

## 1.1 新增的草图和曲面工具（只在模拟器上验证过）

下面的接口签名是按 V5 Automation 文档写的，需要在 R34 上逐个运行一次。不通过的，记下 CATIA 返回的错误，再改 `catia-mcp/src/catia_mcp/tools/gsd.py` 或 `sketch.py`。

- [ ] `catia_sketch_project`：`Factory2D.CreateProjections` / `CreateIntersections`，返回 GeometricElements；投影结果能否设为构造元素；投影面时得到的是否是边界。
- [ ] 草图 `slot` 元素：4 个相切约束在 CATIA 中的状态是否为 OK（不过约束）。
- [ ] `catia_gsd_point_on_curve`：`AddNewPointOnCurveFromPercent` / `FromDistance` 的第三个参数（方向）是否为 Boolean。
- [ ] `catia_gsd_line_pt_dir`：`AddNewLinePtDir(点, 方向, 起点, 终点, 方向反转)`；起点取负值（反向长度）是否可行。
- [ ] `catia_gsd_plane_angle`：`AddNewPlaneAngle(平面, 轴, 角度, 方向)`；`catia_gsd_plane_normal`：`AddNewPlaneNormal(曲线, 点)`。
- [ ] `catia_gsd_circle`：`AddNewCircleCtrRad(中心, 支持面, 测地线, 半径)` 后调用 `SetLimitation(1)` 是否得到整圆。
- [ ] `catia_gsd_project`：沿方向投影时设置 `Normal = False` 和 `Direction` 是否生效。
- [ ] `catia_gsd_sweep`：`AddNewSweepExplicit(轮廓, 引导线)`；`catia_gsd_loft`：`AddSectionToLoft(截面, 1, Nothing)` 中 `Nothing` 用 Python 的 None 传入是否被接受。
- [ ] `catia_gsd_split` / `catia_gsd_trim`：方向参数 1 / -1 对应保留哪一侧（在一个简单例子上确认后写进工具说明）。
- [ ] `catia_gsd_symmetry` / `catia_gsd_translate` / `catia_gsd_rotate`：`AddNewSymmetry`、`AddNewTranslate(元素, 方向, 距离)`、`AddNewRotate(元素, 轴, 角度)` 的签名。

## 1.2 干涉、测量、移动 / 转动、属性（只在模拟器上验证过）

接口签名和枚举值是按 V5 Automation 文档和录制宏的写法写的，需要在 R34 上逐个确认。出错时改 `catia-mcp/src/catia_mcp/tools/assembly.py`、`part_design.py`、`properties.py` 或 `core/enums.py`。

- [ ] `catia_check_interference`：`Product.GetTechnologicalObject("Clashes").Add()`、`Compute()`、`Conflicts`（`Type` / `Value` / `FirstProduct` / `SecondProduct`）。需要 DMU Space Analysis 许可证，没有许可证时报什么错。
- [ ] 干涉枚举值：`ComputationType`（`enums.CLASH_BETWEEN_ALL = 3`、`CLASH_BETWEEN_TWO = 1`）、`InterferenceType`（接触 0 / 间隙 1）、冲突类型（干涉 0 / 接触 1 / 间隙 2）。在一个已知干涉的装配上对照 CATIA 界面的结果确认。
- [ ] 干涉的 `Value` 在干涉时是负的穿透深度还是正值；`Group1` / `Group2` 用 `GetTechnologicalObject("Groups").Add()` 和 `AddExplicit(部件)` 是否可行；`Clashes.Remove(名称)` 能否删除临时对象。
- [ ] `catia_measure_components`：在装配文档上 `GetWorkbench("SPAWorkbench").GetMeasurable(引用)`，引用用 `CreateReferenceFromName("Product1/Part1.1/!Product1/Part1.1/")`（整个部件）时 `GetMinimumDistance` 是否可用。
- [ ] `catia_measure_component`：`Product.Analyze` 的 `Volume`、`WetArea`、`Mass`、`GetGravityCenter` 的单位（与 `CATIA_MCP_VOLUME_SCALE` 是否一致）。
- [ ] `catia_move_component`：用 `Position.GetComponents` / `SetComponents` 做相对移动和绕轴转动，结果与 CATIA 罗盘移动一致；有约束时更新后是否被约束拉回。
- [ ] `catia_translate_body` / `catia_rotate_body`：`ShapeFactory.AddNewTranslate2(0)` 后设置 `HybridShape.VectorType = 0`、`Direction`、`DistanceValue`；`AddNewRotate2(轴, 0)` 后设置 `RotationType = 0`、`Axis`、`AngleValue`。CATIA 会不会弹出“保留变换规格”的对话框而阻塞调用。
- [ ] `catia_measure` 测点：`Measurable.GetPoint` 返回坐标。
- [ ] `catia_get_properties` / `catia_set_properties`：`PartNumber`、`Revision`、`Definition`、`Nomenclature`、`DescriptionRef`、`Source`（0 未知 / 1 自制 / 2 外购）；`UserRefProperties.CreateString`；装配中部件的属性要设在 `ReferenceProduct` 上。
- [ ] `catia_apply_material`：`SystemService.Environ("CATStartupPath")` 下的 `materials\Catalog.CATMaterial`；`Documents.Open` 材料库后 `Families` / `Materials`；`Part.GetItem("CATMatManagerVBExt").ApplyMaterialOnPart(零件, 材料, 0)` 和 `ApplyMaterialOnBody`；关闭材料库后材料是否仍在。

## 2. 宏执行（最关键）

在 `CATIA_MCP_WORKDIR` 中放一个最小的宏 `t.CATScript`：

```vb
Sub KBE_TestMain(logPath, argText)
    Dim fso, f
    Set fso = CreateObject("Scripting.FileSystemObject")
    Set f = fso.OpenTextFile(logPath, 8, True, -1)
    f.WriteLine "START 中文 " & argText
    f.Close
End Sub
```

- [ ] 用 `catia_run_macro`（path=`t.CATScript`，function=`KBE_TestMain`，args=`["{log}", "a=1"]`，log_path=`t.log`）运行，返回 `ok: true`，`log` 中显示的中文正确。
- [ ] **文件编码**：分别把宏保存为 ANSI(GBK)、UTF-8 带 BOM、UTF-16 三种编码，确认 CATIA 能正确执行哪几种，以及代码中的中文字符串是否正常。然后据此设置 `KBE_MACRO_ENCODING`（默认值 `ansi`）。
- [ ] **错误语义**：在 `KBEMain` 中故意写一个运行时错误（例如访问 `Nothing` 的属性），确认运行时的 `On Error Resume Next` 能捕获，并且日志中出现 `ERROR step=[...]`，而 CATIA 没有弹出对话框。
- [ ] 宏中调用了 `MsgBox` 时，`catia_run_macro` 会一直阻塞到超时（这也是静态检查禁止 MsgBox 的原因）。确认超时后 catia-mcp 能恢复。
- [ ] `.catvba` 路线：手工创建一个 catvba 工程，用 `library_type="vba_project"` 运行，确认可行。再评估能否通过 VBE 对象模型把 `.bas` 文件自动导入 `.catvba`（需要打开“信任对 VBA 工程对象模型的访问”）。

## 2.1 C# / VB.NET 路线

- [ ] 在设计师电脑上运行 `kbe-bridge doctor`，确认找到了编译器（Windows 自带的 `Framework64\v4.0.30319\csc.exe`、`vbc.exe`，或 VS 的 Roslyn）。
- [ ] 提交一个 C# 需求和一个 VB.NET 需求，确认能编译（运行时 `Kbe.Runtime.dll` 按 C# 5 编写），并且 `KbeTool.exe` 能通过 `GetActiveObject("CATIA.Application")` 连接到正在运行的 CATIA。
- [ ] 确认编译器输出的中文错误信息没有乱码（Bridge 用 `-utf8output` 参数，并对代码页做了兜底）。
- [ ] 用 `kbe-bridge gen-interop` 生成互操作程序集，配置 `dotnet_interop_dir`，确认强类型代码（如 `MECMOD.Part`）能编译，写错的成员名会被编译器拦下。
- [ ] 公司安全策略是否允许在工作目录中运行新编译的 exe；如有要求，需要评估代码签名。

## 3. 类型库导出

- [ ] 在装有 CATIA 的电脑上安装平台服务端包和 pywin32，运行：
  `kbe-admin export-typelib --catia "C:\Program Files\Dassault Systemes\B34\win_b64" --out api_v5r34.json`
- [ ] 检查导出结果：接口数量应在千级别；`Part.HybridShapeFactory` 的返回类型、`HybridShapeFactory.AddNewPointCoord` 的参数名、可选参数标记都正确；属性的只读标记正确。
- [ ] 在平台“知识库 → 导入 API”中上传这个文件，确认统计显示“R34 类型库（完整）”。
- [ ] 用几段真实的历史 KBE 代码调用 `/api/tasks/check`，评估误报率。误报的规则要调整，或补充 `BUILTIN_MEMBERS`。

## 4. Bridge

- [ ] 在设计师电脑上（普通用户权限）安装 Bridge，并能连接服务器（经过公司代理或防火墙）。
- [ ] `consent = "ask"` 时能弹出确认框，并且显示在 CATIA 窗口之上。
- [ ] CATIA 关闭或崩溃后，Bridge 能自动重启 catia-mcp；之后重新打开 CATIA，任务可以恢复。
- [ ] 断网重连后，处于 `waiting_node` 状态的任务能自动继续执行。

## 5. 模型

- [ ] 运行 `kbe-local check`（或使用相同配置），确认对话、JSON 结构化输出、平台模拟的工具调用三项都通过。MaaS 不支持 guided decoding 和 function calling，档案使用 `maas`。
- [ ] Embedding 模型的维度与 `KBE_EMBED_DIM` 一致。Rerank 接口的格式为 `POST /rerank {model, query, documents}`。
- [ ] 用 `eval/run_eval.py` 跑 3 到 5 个真实需求，记录通过率、修复轮数和 token 消耗，作为基线。
