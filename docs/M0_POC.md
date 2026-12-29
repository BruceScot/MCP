# M0 现场验证清单（在真实的 CATIA V5R34 上完成）

平台代码已经在模拟 CATIA 上跑通了全流程。下面这些事项只有在真实环境中才能确认。请依次验证，并把结果记在每一项后面。

Teamcenter 2412（SOA 开发）的验证清单见 [TEAMCENTER_M0.md](TEAMCENTER_M0.md)。

## 1. catia-mcp 基础

- [ ] 按照 `stacks/catia/mcp/docs/R34_VALIDATION.md` 完成 R34 验收（`catia_status`、`catia_diagnose`、建模、测量）。
- [ ] `CATIA_MCP_SAFETY=macro` 时，`python -m catia_mcp --list-tools` 的输出中包含 `catia_run_macro`。

## 1.1 新增的草图和曲面工具（R34 实测通过）

2026-12-03 在 R34 SP3 (V5-6R2024) 上逐个运行（`new_tools_check.py`），全部通过。要点：

- [x] `catia_sketch_project`：边投影到 xy 平面生成 `Mark.1`，可用。
- [x] 草图 `slot` 元素：4 个相切约束状态 OK；拉伸体积与解析值一致（1392.6991 vs 1392.699 mm³）。
- [x] `catia_gsd_point_on_curve`：中点取到 (0,0,0)，可用。
- [x] `catia_gsd_line_pt_dir`：起点取负值得到 -20..20 的 40mm 直线，可用。
- [x] `catia_gsd_plane_angle` / `catia_gsd_plane_normal`：均可创建。
- [x] `catia_gsd_circle`：`SetLimitation(1)` 得到整圆（周长 2πr 正确）。**语义注意**：圆位于“过圆心、平行于支持面”的平面内——支持面只定向，不投影圆心；圆心不在支持面上时圆也不在支持面上。要落在支持面上，先用 `catia_gsd_project` 把圆心投影过去（工具说明已写明）。
- [x] `catia_gsd_project`：圆投影到 xy 得到边界曲线，可用。
- [x] `catia_gsd_sweep`：`AddNewSweepExplicit` 可用；`catia_gsd_loft`：`AddSectionToLoft(截面, 1, None)` 可用。**loft 前提**：各截面不能共面（共面时 `Part.Update` 失败、特征被删）；配合圆工具的语义，圆心要放在各自的支持面上。
- [x] `catia_gsd_split` / `catia_gsd_trim`：默认参数下结果符合预期（LineX 被 yz 分割、LineX×LineY 修剪）。
- [x] `catia_gsd_symmetry` / `catia_gsd_translate` / `catia_gsd_rotate`：签名正确，均可创建。

## 1.1a 创成外形设计 Wireframe / Surfaces / Operations 工具条补全（只用模拟 CATIA 验证过；C# 只做了 C# 5 编译检查）

catia-mcp `tools/gsd_toolbars.py` 新增 33 个工具 + 查询工具 `catia_gsd_inspect`；KBE 函数库新增同名能力的 42 个 C# 函数（`KbeLib.cs`“线框与曲面：Wireframe / Surfaces / Operations 工具条”一节）和 8 个查询函数（GetPointCoords、GetLength、GetCurveEnds、GetArea、GetPlaneNormal、GetLineDirection、InspectShape、ListGeoSetElements）。以下 API 签名按 V5 Automation 文档写成，现场逐个建一次确认：

- [ ] `AddNewPointBetween(p1, p2, ratio, orientation)` 的 orientation 取值；`AddNewPointTangent`、`AddNewExtremum`（方向 + 最大/最小）。
- [ ] `AddNewLineAngle(curve, surface, point, geodesic, begin, end, angle, orientation)` 参数顺序；`AddNewLineNormal`、`AddNewLineTangency`。
- [ ] `AddNewPolyline` + `InsertElement(ref, pos)` + `Closure`。
- [ ] `AddNewPlaneTangent`、`AddNewPlaneOffsetPt`、`AddNewPlane2Lines`、`AddNewPlanePointLine`、`AddNewPlane1Curve`、`AddNewPlaneEquation`。
- [ ] `AddNewCombine`（法向 / 指定方向两种）、`AddNewReflectLine`、`AddNewCurvePar`（平行曲线）、`AddNewCorner`、`AddNewConnect`、`AddNewHelix`、`AddNewSpine`（截面 / 导线）。
- [ ] `AddNewSphere`：轴系传 Nothing 是否可用；`SetLimitation(1)` 整球。`AddNewCylinder` 两端长度与方向。
- [ ] `AddNewHealing` + `AddBodyToHeal`；`AddNewCurveSmooth`；`AddNewBoundaryOfSurface`；`AddNewExtract` 的 `PropagationType` 取值（点连续 / 相切 / 曲率 / 无传播）。
- [ ] `AddNewFilletBiTangent`（两面圆角，trim / 方向参数）、`AddNewFilletTriTangent`、`AddNewEdgeFilletWithConstantRadius`。
- [ ] `AddNewHybridScaling`、`AddNewAffinity`（三向比例）、`AddNewAxisToAxis`、`AddNewExtrapolLength`、`AddNewInverse(elem, -1)`、`AddNewNear`。
- [ ] 查询：`InspectShape` / `catia_gsd_inspect` 按属性名读 Radius、Pitch、Offset、Ratio 等——确认这些属性在 R34 上返回 Length / Angle 对象（取 `.Value`）还是数字；`DisplayName` 能否给出输入元素名称。读不到的属性会静默跳过，不报错。

**V5R30 实测（用户用 AI 在 R30 上跑，仅供参考；R34 仍待测）与处理：**

- [x] `catia_gsd_edge_fillet`：`HybridShapeFactory` 没有 `AddNewEdgeFilletWithConstantRadius` → 改用 `ShapeFactory.AddNewSurfaceEdgeFilletWithConstantRadius(edge, 传播, 半径)`，结果放进当前工作的几何图形集。**改后未在真机验证。**
- [x] `catia_gsd_plane_through(point_and_line)`：方法名是 `AddNewPlane1Line1Pt(line, point)`（先直线后点），已改。其他三种模式 R30 通过。
- [x] `catia_gsd_sphere`：球面没有 `SetLimitation` 方法，用属性 `Limitation = 1`（R30 直接调 API 确认可更新），已改。
- [x] `catia_gsd_corner`：方向固定 (1, 1) 时两条相交直线建不出来，只有 (1, -1) 成功 → 新增 `orientation1` / `orientation2` 参数；不给时依次试 (1,-1)、(1,1)、(-1,1)、(-1,-1)，返回用到的方向。`catia_gsd_shape_fillet` 同样处理（不给 flip 时自动试）。
- [ ] `catia_gsd_point_on_plane`：R30 上 `AddNewPointOnPlane` 更新不报错但 `IsUpToDate` 为 false，原因未查明（缺方向还是参考点？）。现在失败时自动按坐标建点（平面原点 + h·U + v·V，读 SPA `GetPlane`），结果带警告“不关联平面”。待查：R34 上是否同样失败；`GetPlane` 给出的 U / V 是否单位向量。
- [x] `catia_gsd_spine`：只有引导线时 CATIA 拒绝 → 现在至少要一个截面，只给引导线直接报参数错误。
- [x] `catia_gsd_point_on_curve`：整圆（闭合曲线）上失败 → 新增 `reference_point`（用 `AddNewPointOnCurveWithReferenceFromPercent / FromDistance`）；没给参考点失败时，提示闭合曲线要给曲线上的参考点。**带参考点的写法未在真机验证。**
- [ ] `catia_gsd_shape_fillet`：有界曲面只有一组方向成功，无限平面作支撑失败，错误只写“Radius too large”——已在说明里写明，并自动试方向。
- [ ] `catia_gsd_tritangent_fillet`：一组几何更新失败，分不清是几何条件还是用法问题，待查。
- [ ] `catia_gsd_extrapolate`：边界用 `edge@…@曲面` 通过；用 `catia_gsd_boundary` 的结果失败——已在参数说明里写明只接受边 token / 端点。
- C# 函数库同步：`AddPlanePointLine` 改用 `AddNewPlane1Line1Pt`；`AddSphere` 用 `Limitation`；`Corner` 自动试方向；新增 `ShapeFilletAuto`、`AddPointOnCurveFrom`；`AddPointOnPlane` 失败时按坐标建；`AddSpine` 要求截面；`EdgeFilletSurface` 改用 ShapeFactory。

未实现（Automation 接口不全或参数太多，后续按需要再加）：可变 / 粗略偏移、扫掠的直线 / 圆 / 二次曲线模式、自适应扫掠、取消修剪、拆解、可变半径圆角、平均平面、螺线、等参数曲线。

## 1.1b 检具设计所需能力（只用模拟 CATIA 验证过；C# 只做了 C# 5 编译检查）

来自 12-19 设计助手日志（R34 现场）：选中的面在装配里读到的名称是 `Selection_RSur:(Face:(Brp:(ThickSurface.1;…)))…`，之前工具不认，模型改用重心坐标（不在曲面上，失败），最后靠列出 566 个面（2 分多钟）按面积匹配才提取成功。

- [ ] 选中元素名称直接作引用：`Part.CreateReferenceFromName("Selection_RSur:…")`，失败再用 `CreateReferenceFromBRepName(去掉 Selection_ 的名称, 特征)`。待确认：在装配中编辑零件（零件设计模式）时，用产品选择集读到的名称在零件上能否建引用；`catia_edit_component` 后用户的选择会被清空（日志中第二次读选择为 0 个），但名称照样可用。
- [ ] `catia_adjacent_faces` / `Kbe.AdjacentFaces`：与选中面距离为 0 的面即相接面（共边或共顶点）。待确认：R34 上 `GetMinimumDistance` 面对面的耗时（566 个面约多久）；共顶点的面是否需要剔除。方向筛选按面中心连线与方向的夹角（≤60°）。
- [ ] 高亮：`Selection.Add(Reference)` 能否把拓扑面加进选择集并在图形区高亮。
- [ ] `catia_copy_to_component` / `Kbe.CopyToComponent`：装配文档选择集 `Copy` → 目标零件几何图形集 `PasteSpecial("CATPrtResultWithOutLink" / "CATPrtResult")`。待确认：粘贴后几何是按两零件在装配中的位置换算（与产品重合），还是按源零件自身坐标（可能错位）；带链接时的行为。
- [ ] `catia_sew_surface` / `Kbe.SewSurface`：`ShapeFactory.AddNewSewSurface(曲面, 侧)` 的侧取值。
- [ ] `catia_face_fillet` / `Kbe.FaceFillet`：方法名依次试 `AddNewSolidFaceFillet`、`AddNewFaceFillet`（参数：面1、面2、半径），现场用 kb_api 查一下 R34 的实际名称。
- [ ] 自适应扫掠（Adaptive Sweep）：V5 Automation 的 `HybridShapeFactory` 没有对应方法（按 pycatia 依据的 V5Automation 文档，扫掠只有 `AddNewSweepExplicit` / `AddNewSweepLine` / `AddNewSweepCircle` / `AddNewSweepConic`）；`catia_diagnose` 里加了 `AddNewAdaptiveSweep` 探测，现场跑一次确认确实没有。替代做法：设计师手工做一次自适应扫掠，发布成 PowerCopy（插入 > 知识工程模板 > PowerCopy 创建，输入起名如 Guide / SurfaceA / SurfaceB），用 `catia_instantiate_template` / `Kbe.InstantiateTemplate` 换输入复用。待确认：`GetCustomerFactory("InstanceFactory")`、`BeginInstanceFactory(名称, 模板文件全路径)` 是否需要先打开模板文档（工具失败时会自动打开一次再试）；`PutInputData` 的输入名大小写；实例化后自适应扫掠草图里的相切 / 垂直约束是否跟着新输入重算（IBM APAR HD99780：草图里用非规则的相交 / 偏移边作约束时不支持）。
- [ ] 直线扫掠 `catia_gsd_sweep_line` / `Kbe.SweepLineNormal` / `Kbe.SweepLineTangent`：`AddNewSweepLine(导线)`，`Mode = 4`（参考曲面成角，`FirstGuideSurf` + `SetAngle(1, 角度)`）或 `Mode = 5`（相切曲面）；`SetLength(1/2)`、`SolutionNo`。待确认：模式 5 的曲面放在 `FirstGuideSurf` 还是 `SecondGuideSurf`（工具两种都试，结果里 `surface_property` 记下了实际用的，请反馈）；解编号 1~4 分别对应哪一侧（工具按 1→4 用第一个能建出的，方向不对时指定 `solution`）。
- [ ] 检具字母框 `catia_projected_frame` / `catia_letters_extent` / `Kbe.ProjectedFrame` / `Kbe.LettersExtent`（12-19，只用模拟器验证过）。做法：字母重心均值投影到后盖 → 该点后盖法向 n → 参考曲线（后盖上沿 Y 的曲线）离该点最近处的切向去掉 n 分量得 u，v = n × u → 沿 ±u、±v 各放一个离中心 5000 mm 的平面，量它到每个字母实体的最小距离，得字母最远处 → 切平面内的矩形外扩余量后沿 n 投影到后盖，得 4 条曲线（U1 / U2 沿 u，V1 / V2 沿 v），轴线 Frame_U / Frame_V 可作平移方向。待确认：① 平面到实体（Body）的 GetMinimumDistance 在 R34 上是否精确（与手工测量对比）；② 点投影到参考曲线（AddNewProject 点→曲线）是否得到最近点；③ 编辑装配中的零件时测量坐标是否是零件自身坐标（与 AddNewPointCoord 一致）；④ 后盖曲率大时，框线投影到曲面上的形状是否满足检具要求。
- [ ] 检具其它工具（12-20，只用模拟器验证过）：① `catia_surface_curvature` / `Kbe.SurfaceCurvature`：沿边界取点（闭合边界用“从参考点起的比例”取点 AddNewPointOnCurveWithReferenceFromPercent）、各点曲面法线两两求圆弧半径，待确认 R34 上翻边 / 外板的数值能否明显区分、默认阈值 50 mm 是否合适；② `catia_cut_by_axis` / `Kbe.CutByAxis`：保留用户指定的一侧（不指定时取元素重心所在一侧），分割方向按结果重心检查后翻转，待确认 GetCOG 对曲线 / 曲面可用、轴系 GetOrigin / GetXAxis 的读法；③ `catia_circles_on_surface` / `Kbe.CirclesOnSurface`：沿外轮廓布圆、所有圆在一个草图中。待确认：带孔曲面的边界用“极值点 + Near”取出最外一圈是否可靠；曲面内平行曲线（AddNewCurvePar，两个方向取较短的）是否在曲面内侧；闭合曲线上从参考点按比例取点；草图绝对轴数据（GetAbsoluteAxisData）换算圆心坐标是否正确；④ `catia_gsd_extrude(up_to1/up_to2)` / `Kbe.ExtrudeUpTo`：FirstLimitType = 2 + FirstUptoElement 在 R34 上是否生效；⑥ CATIA 报错框读取（`catia_read_dialogs`，工具结果里的 `catia_dialogs`，12-20）：按 CNEXT.exe 进程的可见、有所属窗口（owner）且含文字的窗口读取标题和控件文字（WM_GETTEXT）。待确认 CATIA 的报错框（如 “Error Copying Data”）在 R34 上能否这样读到文字、浮动工具栏是否会被误报；实体上的面传给边界 / 分割等会弹出 “Selected element(s) not allowed for this operation”，检具工具已改为先提取（Extract）再用。⑤ `Kbe.PickField` / `Kbe.MultiPickField`：在 CATIA 中选中（Ctrl 多选）后点“选择…”读取；光标停在文本框时每 0.7 秒读一次 CATIA 选择，选择变了就填入（对话框不在前台时也读，待确认不影响 CATIA 操作的流畅度）。
- [ ] 装配中编辑零件（12-20，任务 29，只用模拟器验证过）：当前文档是 CATProduct、设计师双击某个零件进入零件设计时，`Kbe.ActivePart()` 和 catia-mcp 的零件类工具改为取 `CATIA.ActiveEditor.ActiveObject`（应为正在编辑的 Part）。待确认 R34 上 ActiveEditor.ActiveObject 在这种情况下返回的确实是 Part、其 Parent 是零件文档；不是时仍报“当前文档不是 CATPart”。
- [ ] 装配中编辑零件时的删除 / 隐藏（12-20 设计助手日志，只用模拟器验证过）：零件文档的 Selection.Delete 报 “The method Delete failed”，导致曲率工具的临时几何集 `__mcp_tmp__` 残留、下次重名（Curv1_Bnd）。现在先用零件文档的选择集，失败再用当前（装配）文档的选择集；临时集删不掉时隐藏并改名。待确认 R34 上装配文档的选择集能删除 / 隐藏在位编辑零件中的元素。检具建模工具的过程数据（截断平面、圆心点、外轮廓平行线）改为保留并隐藏构造几何集，不再删除；只读分析工具的采样点仍删除（只读工具不改模型）。
- [ ] 字母框草图与重试（12-20，只用模拟器验证过；12-21 外扩变更待验证）：① `catia_frame_sketch` / `Kbe.FrameSketch` 用草图的 GetAbsoluteAxisData 把框角点换算成草图坐标，四条线首尾相接，待确认 R34 上能直接 Pad；② 字母给 Body 中的特征（Solid.1）时取所在 Body，待确认对 Body 测距 / 投影可用；③ C# 程序用 ShowForm 时出错后弹“是否修改输入后重试”，重试前清空已声明的输入项再由程序重新声明（保留上次输入），待确认半自动测试中重试后平台按最后一次运行判定；④ 12-21 新增默认草图 2 外扩 5 mm（原 15 mm）和可选草图 3（offset2，在草图 2 基础上再外扩 D），待确认工具输入默认值、草图 3 四边尺寸和同一个名称前缀下建三个草图正常。
- [ ] 旧翻边曲面支撑配方（12-20，只用模拟器验证过；12-21 起不再是翻边配方主流程，保留用于验证仍在函数库中的外插 / 分割 / 接合 / 加厚函数，见 `FIXTURE_PROMPTS.md` 第 1 节）：① `catia_flange_sides` / `Kbe.FlangeSides` 沿引导线每段取 3 个点，用“点到面距离为 0”找两侧的面，待确认实体边线、曲面边线和首尾相连的几段引导线都能正确分组（每侧多个面提取后接合）；面很窄、取点漏掉时可加大 samples；② 外插延伸的边界用外板在引导线处的边（对接合后的外板做拓扑搜索，`edge#N@Flange_Panel`），待确认 R34 能搜到这些边并被 Extrapolate 接受；③ 加厚：假设 AddNewLineNormal（reverse=false）的方向就是曲面正向、AddNewThickSurface 第二个参数 0 时第一厚度朝正向；整车方向按各级实例的 Position 换算（零件在装配中编辑时），待确认加厚确实朝整车 X+；④ 外板与翻边分不开（某处不是两个面、两侧都像外板或都像翻边）时报错提示设计师调整引导线（设计师 12-20 确认）。⑤ 12-20 现场日志：按曲率分外板 / 翻边时在大外板整圈边界上取点建法线，300 s 超时，且默认在工作中的 Body.3 里找面找不到；改为按面宽度（2 × 面积 / 周长，Measurable.Area 按 m² 换算、Perimeter 假设为 mm，待确认）区分、只查与引导线相接的面、默认取引导线所在的几何体（BRep 名 `Brp:(ThickSurface.1;…` 里的特征所在几何体），待 R34 确认速度和分类结果。
- [ ] 翻边支撑曲面配方（12-21，新流程，尚未在真实 CATIA 上验证，见 `FIXTURE_PROMPTS.md` 第 1 节）：① `SplitKeeping(B, Pra, A)` 得 C 时，待确认选择与 A 相接的一侧、`touching_mm` 接近 0，B 被 Pra 完整切开；② 找 C 在 Pra 处的边界边时，待确认 `catia_list_edges(scope=C)` / `Kbe.Edges(part, C)` 能列出 Split 曲面的边，且用 Pra 中点（`GetCurveEnds` / `GetPointsOnCurve`）能唯一选出该边；③ `Extrapolate(C, boundaryEdge, 用户长度)` 得 D 时，待确认 CATIA 的结果是否包含 C；如果包含，按“Join D、C”是否会出现重叠或接合失败，需在 R34 上确认；④ `Join` 后是否为一个连通曲面，C、D 的边界是否满足接合条件（A 不参与接合）；⑤ `FlangeSides`、反射线、交点 X、平行曲线 Pra 的验证沿用上面的条目，需在新流程下再看一次。
- [ ] 曲面制作圆（12-21，新流程，尚未在真实 CATIA 上验证，见知识库配方 `surface_circles.md`）：① `catia_circle_sketches` / `Kbe.CircleSketches` 按每个圆心一个平面和一个草图创建，待确认 R34 中草图支持面为过该圆心、法向为 dir 的平面；② 每个草图中的圆圆心是否等于该圆心在平面上的投影坐标（Pi 本来就在平面上）；③ 圆心来自 `CircleCentres` 的间距容差（默认 0.5 mm）时，接受结果和 `nearest_gap_mm` / `edge_gap_mm` 是否符合预期；④ `replace=true` 删除旧 `name_SketchN` 和 `name_Construction` 再重建，待确认不会误删其他名称；⑤ 半径 r 与 `CircleCentres` 的 diameter=2r 一致性、草图数量、名称编号和隐藏状态；⑥ 生成后把 centres 中某一个点改掉再 replace 重建，待确认 AI 对话流程可用。
- [ ] 分割自动选侧与编辑已建元素（12-20，只用模拟器验证过）：① 现场日志：PanelExt 按默认方向分割后留的一侧不对，支撑面的“直到元素”没有生效（越过了 PanelExt）；删掉分割重建后接合失败。② `catia_gsd_split(keep_touching)` / `Kbe.SplitKeeping`：分割后量结果到给定元素的距离，> 0 就换另一侧（Python 删掉重建，C# 调 `InvertOrientation`），待确认 R34 的 `HybridShapeSplit.InvertOrientation` 可用。③ `catia_gsd_edit` / `Kbe.FlipSide` / `Kbe.EditExtrudeLimits`：分割 `InvertOrientation`、修剪 `InvertFirstOrientation` / `InvertSecondOrientation`、拉伸 `Orientation`（假设为布尔值）及 `FirstLimitType` / `FirstUptoElement` / `BeginOffset`，待确认这些成员在 R34 上可写、改后后续的接合和加厚能随更新改变。④ C# 的 `Kbe.Split` 与 catia-mcp 的 `catia_gsd_split` 对 keepOtherSide 用的方向值相反（C# false→-1，Python false→1），原因未查清，用 SplitKeeping 规避。
- [ ] 检具包边支撑切点线 `catia_tangent_curve` / `Kbe.TangentCurveParallel` / `TangentCurveSections`（设计师手工验证过等参线法和平行曲线法：在引导线另一端求切点，距离为 0）。切点：引导线上的点 → 垂直于引导线的平面 → 过点垂直于 A 的直线 → B 上沿这条直线的反射线（90°）→ 反射线与平面的交点（12-19 起改为设计师手工验证过的这个做法；之前用“截线沿垂直于法线方向的极值”，现场只得到截线两端点，原因未确认，可能是按测量坐标给的方向与零件坐标不一致，或截线没有转过相切位置。现在只在反射线做不出时退回极值法，并在结果落在截线端点时给出 warning）。`catia_tangent_curve` 默认方法改为 parallel。待确认：
  - 等参线：V5R34 SP3 的 Automation 里没有找到等参线命令（12-19 现场）；项目没有强需求，12-19 起已移除等参线工具和函数，只保留平行曲线法（现场验证：过点偏差 0）和多截面法。
  - 平行曲线：`AddNewCurvePar(引导线, B, 偏移, 反向, 测地线=True)`，偏移量用黄金分割法在 [0.8×弦长, 2×弦长] 内求解，改偏移用 `Offset.Value` + `UpdateObject`（每次约几十次更新，看耗时）；结果中 `deviation_mm` 应接近 0。
  - 多截面：样条投影到 B 的 `SolutionType` / `Normal` 设置。
  - 工具结果里的 `check`（引导线两端的切点到曲线的距离）与手工测量一致。
- [ ] 按顺序选择：`catia_get_selection` 的 `order` 是否就是用户 Ctrl 多选的先后顺序（`Selection.Item(i)` 的顺序）；`catia_pick_in_order` / `Kbe.PickInOrder` 逐个 `SelectElement2`，顺序一定正确，但 catia-mcp 调用会阻塞到用户选完（注意 Bridge 工具调用超时）。
- [ ] 装配中选中元素的引用（12-19 两份设计助手日志）：直接用 `Selection_...` 字符串建的引用在零件建模方法里报“发生意外”（反射线、相交、平行曲线都失败），改用特征名（`Extract.2`、`Line.73`、`Plane.12`）都成功。现在 catia-mcp 与 `Kbe` 依次用：①选中的是整个特征（`Brp:(GSMPlane.12)`、单面提取）时直接用特征；②CATIA 自己保存的零件内形式 `…;WithPermanentBody;WithoutBuildError;WithSelectingFeatureSupport;MFBRepVersion_CXR29)` + 特征（内部名 `GSMLine.73` 先按原名找，找不到去掉 GSM 前缀）；③原字符串。待确认：②对实体面（`ThickSurface.1_ResultOUT`）和提取面的边（`BorderREdge`）是否被建模方法接受；R34 以外版本的 `MFBRepVersion_` 后缀。`catia_get_selection` 新增 `component`（`SelectedElement.LeafProduct`）：元素所属组件，避免编辑错零件（日志中先编辑了 16G_853_689）。
- [ ] `catia_gsd_parallel_curve(through_point=…)` / `Kbe.ParallelCurveThrough`：经过点的平行曲线，偏移量自动求解（日志中模型估算 2.62 mm 后失败）。
- [ ] `Kbe.Agent` 改为对话窗口：设计师可随时发消息（`/api/runtime/agent/message`），待确认的修改点“执行这一步”，有待确认修改时发消息即视为不同意并按新要求调整，结论点“采用结论”。待确认：窗口在 CATIA 前后台切换时的表现；AI 处理期间（窗口不阻塞）设计师操作 CATIA 是否影响 AI 的工具调用。
- 设计助手：模型回复为空（思考内容里有、正文为空）时自动追问一次；`catia_find_tools` 每次提问最多查 3 次，避免把工具调用次数全耗在查找上；maas 档的工具调用上限从 12 次提高到 20 次（12-19 日志中平行曲线一问用完了 12 次）。

## 1.2 干涉、测量、移动 / 转动、属性（R34 实测：全部通过）

2026-12-03 在 R34 SP3 上实测。**几何必须先激活**：组件由 `AddComponentsFromFiles` 加入后几何未加载，`Product.Analyze` 读数为 0、`GetMinimumDistance` 报 `CATIAMeasurable` 失败；对每个组件调用 `ActivateDefaultShape()` 后一切正常（`ApplyWorkMode` 无效）。工具已在测量/干涉前自动激活。

- [x] `catia_check_interference`：**计算配方**（与界面对象逐项对比 + 对照实验得出）：必须显式设置 `FirstGroup` / `SecondGroup`（属性名如此，原代码误写 `Group1` / `Group2` 已修）**且** `ComputationType = CLASH_BETWEEN_ALL (3)`；`BETWEEN_TWO (1)` 静默不出结果，不设分组也不出结果。重叠分组会产生有序重复对（A×B 与 B×A），工具已按无序 pair 去重。`Value` 是 DMU 网格采样估计，非精确过盈深度：2mm 几何过盈读 -1.6184、10mm 全重叠读 -9.6684；间隙检查为正的最小距离（5mm 实测 5.0）。之前"本机缺少 DMU Space Analysis"的结论**错误已撤回**：用户在界面执行 BetweenAll 有结果，API 复刻（同分组、type=3）与其值完全一致（-25.322154998779293）。工作台 id 为 `DMUCheck`，可切入。默认计算后删除临时对象；`keep=true` 时保留干涉对象和两个分组并返回名称（与界面创建的 Interference.N 等价，可在 DMU 中查看）。
- [x] 干涉枚举值：`ComputationType`（`CLASH_BETWEEN_ALL = 3`、`CLASH_BETWEEN_TWO = 1`）、`InterferenceType`（接触 0 / 间隙 1）、冲突类型（干涉 0 / 接触 1 / 间隙 2）与文档一致；`FirstGroup` / `SecondGroup` 用 `GetTechnologicalObject("Groups").Add()` + `AddExplicit(部件)` 设置成功；临时 `Clash` / `Group` 用 `Remove` 可清除。
- [x] `catia_measure_components`：`GetMeasurable(CreateReferenceFromName("Product1/Part1.1/!Product1/Part1.1/"))` 的 `GetMinimumDistance` 在组件几何激活后可用（B/C 间距 5mm 实测正确；移动 C 后间距 0 实测正确）。
- [x] `catia_measure_component`：`Product.Analyze` 的 `Volume` / `WetArea` 返回**零件单位 mm³ / mm²**（10mm 立方体 = 1000 / 600），不要再乘 `CATIA_MCP_VOLUME_SCALE`（已修）；`Mass` 为 kg（默认密度 1000 → 0.001kg）；`GetGravityCenter` 正确 (5,5,5)。
- [x] `catia_move_component`：`Position.GetComponents` / `SetComponents` 相对移动实测正确（-5mm 后与 B 触碰，距离 0）。
- [x] `catia_translate_body` / `catia_rotate_body`：平移 +5、绕轴转 15° 后体积不变（25392.699 mm³）；无阻塞对话框。
- [x] `catia_measure` 测点：`Measurable.GetPoint` 返回坐标。
- [x] `catia_get_properties` / `catia_set_properties`：Revision / Description / 自定义用户属性（`UserRefProperties`）实测读写正确。
- [x] `catia_apply_material`：Steel 从 `...\startup\materials\Catalog.CATMaterial` 应用成功（`ApplyMaterialOnPart` 路径）。
- 另：`catia_save_as` 覆盖已存在文件时 CATIA `SaveAs` 会直接失败（不弹询问框），工具已改为先删除目标文件（`overwrite=true` 语义）；关闭装配中的零件文档要等产品文档关闭后才真正释放。
- [ ] `catia_sketch_translate`（只用模拟 CATIA 验证过）：`Sketch.GetAbsoluteAxisData`（经 `SystemService.Evaluate` 取 9 元数组）/ `SetAbsoluteAxisData` 移动草图原点后 `Part.Update`，建在草图上的凸台随之移动、其他特征不动；草图支撑面是平面引用（如 xy plane）而非轴系时是否仍可设置；更新失败后恢复原位置是否生效。
- [ ] **在新装配中建零件几何**（`catia_add_new_part` / `catia_edit_component`，只用模拟 CATIA 验证过）：组件零件通过 `组件.ReferenceProduct.Parent` 取到零件文档，活动文档仍是产品时草图、凸台、GSD 工具直接用这个零件文档的 `Part` 建模。待确认：没有窗口的零件文档上 `ShapeFactory` / `HybridShapeFactory` / `Sketches.Add` / `Part.Update` 是否正常；用到 `Selection` 的工具（删除、搜索）在这种零件上是否可用；建好后干涉分析（需 `ActivateDefaultShape`）是否看得到新几何。
- [ ] **测试装配的保存和关闭**（平台执行阶段，只用模拟器验证过）：先把新零件逐个 `SaveAs` 到运行目录，再保存产品、关闭产品，零件随产品释放；测试准备失败时同样处理。待确认：未保存零件的产品直接 `SaveAs` 是否弹框；关闭产品后零件文档是否从 `Documents` 中消失（若仍在，再按名称关闭）。
- [ ] **旋转校核 `catia_rotation_sweep`**（只用模拟 CATIA 验证过）：部件绕轴按步长转动，每个角度用 `SetComponents` 设绝对位置后 `GetMinimumDistance`，距离为 0 时复用同一个干涉对象 `Compute` 取穿透深度，二分细化接触角度范围，结束后放回原位。待确认：
  - 改位置后不调用 `Product.Update`，`GetMinimumDistance` 和 `Clash.Compute` 是否已按新位置计算（若读到旧位置，每步加 `product.Update()`）；
  - 每个角度的耗时（决定步长和二分精度的默认值；样本数上限 721）；
  - 装配中直线 / 轴线元素（`axis_element`，如零件里的 `Line.1` 或发布的轴）用 `GetPointsOnCurve` 取到的是**产品坐标系**中的点；无限长的轴（Axis 系统的轴）是否支持；
  - 穿透深度与界面 DMU 干涉分析的数值一致（网格估计，2mm 过盈读 -1.6184 的那种偏差）。
- [ ] **.NET 函数库的旋转校核函数**（`Kbe.GetPosition` / `SetPosition` / `Rotated` / `MinDistance` / `LineAxis`，只用 Mono 和替身对象验证过）：`ComDispatch` 方式下 `GetComponents` / `GetPointsOnCurve` 的数组按引用填写；`dynamic` 方式下同样能取到；根产品的 `Parent` 是产品文档（取不到时改用活动文档的 SPA 工作台）。
- [ ] **DMU Kinematics 自动化接口**（任务 8：现场规范是旋转校核用 DMU Kinematics。已按下面的假设写了 .NET 函数库 `Kbe.AddMechanism` / `AddRevoluteJoint` / `DriveAngle` / `SaveInterference` 和 catia-mcp 只读工具 `catia_list_mechanisms` / `catia_list_clashes`，**只用替身对象和模拟 CATIA 验证过**）。逐项确认：`Mechanism.FixedPart` 可写；`AddJoint("CATKinRevoluteJoint", 数组)` 的连接元素顺序是“直线 1、直线 2、平面 1、平面 2”，数组从 C# 的 `object[]` 传得进去；`AddCommand(joint, "CATKinAngleCmd")` 的参数顺序；`PutCommandValues` 的角度单位是度还是弧度；`PutCommandValues` + `Update()` 之后零件是否真的移动（`catia_list_components` 看位置变化；不移动时要改用 `GetProductMotion` 取位置再 `SetComponents`）；`Joints` / `Commands` / `NbDof` / `Command.CurrentValue` 能否读到（读不到时 `catia_list_mechanisms` 返回 null）；干涉对象 `Name` 能否改名；R34 中能否用 `Product.GetTechnologicalObject("Mechanisms")` 取机构集合、新建机构、加旋转副（Revolute）和角度命令、固定件，按命令值驱动并在每一步做干涉；需要的许可证（KIN）；类型库导出是否包含 KinTypeLib（API 库里查不到就无法给选型和生成代码提供成员说明）；C# 节点的互操作目录中是否有 KinTypeLib 的互操作程序集（没有时只能后期绑定）。
  - **任务 9 现场结果（R34，C# 后期绑定）**：`AddRevoluteJoint` 中 `mechanism.AddCommand(joint, "CATKinAngleCmd")` 报“未能将调用的参数 1 转换为 AddCommand”（动态绑定器按类型库把 joint 转成 Joint 接口失败）。已改为经 IDispatch 调用（`ComDispatch.For(mechanism).AddCommand(...)`），**待现场确认**；仍失败时再查 `AddCommand` 的参数类型和顺序。
  - **任务 14 现场结果（R34，C#）**：`AddJoint("CATKinRevoluteJoint", [直线1, 直线2, 平面1, 平面2])` 用组件中的元素名（`根/实例/!元素名`）**能建出旋转副**；之后经 IDispatch 调用 `AddCommand(joint, "CATKinAngleCmd")` 报“类型不匹配（DISP_E_TYPEMISMATCH）”。两次都是第 1 个参数的类型不对，待用下面的测试宏确认正确调用方式。
  - **已从 Dassault 官方示例确认（2026-12）**：`CAAKiiMechanismCreation.CATScript`（CAA 文档 CAAScdDmuUseCases，CHM 中也有）写的是 `oNewMechanism.AddCommand("CATKinAngleCmd", oNewJoint)`，**类型名在前、运动副在后**；任务 9、14 的“参数 1 转换失败 / 类型不匹配”就是参数写反了。函数库已改为 `AddCommand("CATKinAngleCmd", joint)`（仍经 IDispatch 调用），模拟 CATIA 也改成这个顺序。同一示例中 `FixedPart` 赋值不用 `Set`，引用名格式为 `根产品/实例/!元素名`。驱动示例 `CAAKiiMechanismSolve.CATScript` 用 `GetCommandValues` / `PutCommandValues`（数组，按命令顺序），并用 `GetProductMotion` 读组件位置。待现场确认：改后 AddCommand 成功、`PutCommandValues` 的角度单位（测试宏仍可用来确认单位，第 [2] 种写法即官方顺序）。
  - **开源项目佐证（2026-12，daiemon12/catia-v5-mcp-server，MIT，`catia_mcp/tools/kinematics.py`，注明在 V5-6R2020（B30）上实测）**：与我们的写法一致的有：`Mechanisms.Add()` 后设 `FixedPart`；`AddJoint("CATKinRevoluteJoint", [线A, 线B, 面A, 面B])`，四个引用缺一不可；`AddCommand("CATKinAngleCmd", joint)` 类型在前；`PutCommandValues` 的角度单位是**度**（长度命令为 mm）；引用由根产品的 `ReferenceProduct.CreateReferenceFromName("根/实例/!元素")` 建立。另外几点我们还没有：
    - 运动副的引用必须是**独立的线框元素**，草图里的子元素在 `AddJoint` 中“总是 E_FAIL”；
    - 建机构前先 `ApplyWorkMode(0)`（设计模式），注释说这样求解更可靠；
    - 它的元素路径默认带几何集（`!KinGeo/Line.1`），而我们的函数库只取最后一段（`!Line.1`），任务 14 中只取最后一段能建出旋转副，两种写法哪种更稳待现场确认；
    - pywin32 早绑定（gen_py）会让 `AddCommand` 拒收 joint 指针、`PutCommandValues` 报 Catastrophic failure，要用后期绑定；这与任务 9 的 C# 现象相似；
    - 它驱动后不调用 `Update`，读 `Commands.Item(1).CurrentValue` 核对。
    以上是别人的 R2020 结果，R34 仍以测试宏为准。
  - **组件间最小距离要测主几何体**（任务 19、20）：两个零件拉开后，`Kbe.MinDistance` 和 `catia_measure_components` 仍然每步都是 0，而同一时刻干涉检查是“无冲突”。原因判断为：整个组件的引用（`根/实例/!根/实例/`）会把零件的基准平面、轴线也算进去，这些元素无限延伸，旋转副的两条轴线又重合，所以距离总是 0。现在改为测两个零件的主几何体：引用 `根/实例/!<MainBody.Name>`（名称从零件读取，中文版是“零件几何体”）；读不到主几何体（子装配、零件未加载）时仍测整个组件。**待现场确认**：① `CreateReferenceFromName("根/实例/!零件几何体")` 能建出引用，`GetMinimumDistance` 返回真实距离；② 实体不在主几何体里（在其他几何体或曲面几何集中）时会测不到，需要时再扩展。
  - **每步距离留在 CATIA 中显示（`Kbe.SaveDistance`，任务 20）**：参照设计师找到的程序（Form1），用空间分析的距离对象：`GetTechnologicalObject("Distances").Add()`，两个分组各 `AddExplicit` 一个组件，`ComputationType = 1`（两组之间）、`MeasureType = 0`（最小距离），`Compute()` 后读 `Value`，对象留在特征树中、3D 中显示距离线。catia-mcp 新增 `catia_list_distances` 核对。**待现场确认**：① 枚举值 `catDistanceComputationTypeBetweenTwo = 1`、`catDistanceMeasureTypeMinimum = 0` 是否正确（Form1 用的是带宽 Band）；② 零件转到下一个角度后，前面各步的距离对象会不会重新计算成当前位置的距离；③ 几百个距离对象时 CATIA 是否明显变慢；④ `Group.CountExplicit` / `ItemExplicit` 能否读出分组成员（读不到时 `catia_list_distances` 的 first / second 为空，不影响数值）。
  - **函数库第一批扩充（17 个，参考 catia-v5-mcp-server 的写法，只用替身对象测过）**：文档 `OpenDocument` / `SaveAs` / `Export`；装配 `AddComponent` / `AddNewPart` / `FixComponent` / `AddConstraint`；参数 `GetParam` / `SetParamText` / `SetAngle` / `AddFormula`；几何 `FindElement` / `AddPlaneOffset` / `AddPlaneNormal`；测量 `MeasureBetween` / `GetMassProps`；清理 `RemoveKbeObjects`。**待现场确认**：① 约束类型枚举值：固定 0、偏移 1、相合 2、角度 6 来自参考项目（R2020 实测），面接触 20 是按 CATIA 枚举顺序推断的；② `AddComponentsFromFiles` 的第二个参数 "All" 在 R34 上可用；③ `GetMassProps`：`Volume` / `Area` 是国际单位（m³ / m²，参考项目实测）、`GetCOG` 是 mm，`Inertias.Add(组件)` 能读出质量（未赋材料时为 0）；④ `Export` 的格式名（"stp"、"igs"、"3dxml"）与许可证；⑤ `SaveAs` 关闭 `DisplayFileAlerts` 后覆盖同名文件不再弹框。
  - **函数库第二批扩充（约 90 个，补齐 `FUNCLIB_GAP.md` 中函数库缺少和部分有的项，只用记录调用的替身对象测过，没有一个在真实 CATIA 上跑过）**：文档（新建零件 / 装配、保存、关闭、截图、视角）、装配（平移、列组件、列约束）、运动机构（移动副 `AddPrismaticJoint`、`DriveLength`、`DriveCommands`、`ListJoints`）、知识工程（整数 / 字符串 / 布尔参数、列出和删除关系、设计表）、测量（`MeasureInPart`、`BoundingBox`、惯性矩阵）、线框与曲面（17 个）、零件设计（凸台到布尔运算 25 个）、草图（`SketchBegin` … `SketchEnd`，11 个）、工程图（视图、投影、剖视、局部放大、尺寸、文字、表格，13 个）。目录 `kbe_lib.json` 每项新增 `module`（所属 CATIA 模块）。**待现场确认**（每项先在 R34 上各跑一次最简单的调用）：① 投影视图方向枚举（left 0 / right 1 / top 2 / bottom 3 / rear 4）、`DefineSectionView` 的参数顺序和 "SectionView" / "SectionCut" 字符串、`DefineFrontView` 三个平面的向量；② 草图约束类型枚举（距离 1、相合 2、相切 4、长度 5、角度 6、平行 8、水平 10、垂直 11、竖直 13、半径 14）是按 CATIA 枚举顺序推断的；③ `Selection.Search("Topology.Edge,sel")` / `"Topology.Face,sel"` / `"Topology.Vertex,sel"` 在中文界面下是否可用（可能要写英文类型名）；④ `AddNewHybridSplit` 的保留侧（1 / -1）、`AddNewSplit`（实体分割）的侧向（0 / 1）、`AddNewHybridTrim` 的方向参数；⑤ `AddNewChamfer` / `AddNewDraft` / `AddNewRectPattern` / `AddNewCircPattern` 的参数个数（按 V5Automation 文档写，未实测）；⑥ `Dimensions.Add` 的参数（类型、几何数组、坐标数组、0）和 `GetValue().Value`；⑦ `CaptureToFile` 格式 5 = JPEG、4 = BMP、2 = TIFF；⑧ `GetInertiaMatrix` 的单位（按 kg·m² 写）；⑨ `BoundingBox` 用顶点求，曲面实体会偏小。
  - **catia-mcp 补齐工具（运动机构、工程图、知识工程、零件设计，只用模拟器测过）**：**待现场确认**：① 工程图文字和表格默认放在 `sheet.Views.Item("Background View")`，中文界面下这个视图名是否相同（不同则要按序号取第 2 个视图）；② 装配惯性矩阵用 `Analyze.GetInertia`（9 个值）是否可用；③ `catia_create_design_table` 读取的制表符分隔文本、`CreateDesignTable` 第 3 个参数 false（不复制数据到模型）是否正确；④ `catia_kin_create_mechanism` 先 `ApplyWorkMode(0)` 在 R34 上是否需要（R2020 参考代码这样写）。
  - **AddCommand 测试宏**（`stacks/catia/poc/KbeTest_AddCommand.CATScript`，纯 ASCII）：在 CATScript 中（不经过 .NET）每次新建一个机构和旋转副，分别试 `AddCommand(joint, "CATKinAngleCmd")`、参数对调、用 `Joints.Item(n)` 取回的旋转副、类型名 `CATKinAngleCommand` / `Angle`（以及预期失败的 `CATKinLengthCmd`），再用第一种成功的写法 `PutCommandValues(30)` + `Update`，按位置矩阵算出转动件实际转了多少度（30 = 单位是度，81.127 = 单位是弧度，0 = 零件没动）。顺带记录 `FixedPart` 要不要用 `Set` 赋值。结果写到 `%TEMP%\KbeTest_AddCommand.txt`。用法：
    1. 新建或打开一个测试产品，含两个零件实例（默认 `A.1` 固定、`B.1` 转动），每个零件中有一条在转轴上的直线和一个与转轴垂直、两件重合的平面；
    2. 用记事本打开宏，按实际改开头 6 个常量（实例名、直线名、平面名，与特征树中一致）；
    3. 工具 → 宏 → 宏…（Alt+F8）→“选择”这个文件 →“运行”；
    4. 把日志文件发回来；产品**不要保存**（测试机构留在产品中）。
    - 判断：CATScript 中第 [1] 种就成功 → 是 .NET 传参的问题，改函数库的调用方式；只有 [2]～[5] 中的某种成功 → 按那种改函数库；全部失败 → 记下报错，再查 KinTypeLib 文档或换 `GetProductMotion` + `SetComponents` 的做法（同时确认 `DMU Kinematics` 中手动建旋转副时勾选“角度驱动”能否成功）。
    - 录制宏不能代替这个测试：DMU Kinematics 的机构、运动副、命令一般不在宏录制范围内（设计师询问公司大模型得到的说法，待现场确认）。
  - **任务 15**：两版都报 `建旋转副失败：The method AddJoint failed`。原因是生成的代码把两个平面传成空字符串（`AddRevoluteJoint(m, p, "Part1.1", "L1", "", "Part2.1", "L1", "")`）：需求只让用户选轴，选型已把“平面能否留空”列为风险，手动操作参考也写了“平面 1/平面 2 留空”（与 DMU Kinematics 的旋转副要求不符，待现场确认）。函数库已改为平面或直线为空时直接报“不能为空”；元素名带实例名和几何集（`Part1.1/Inputs/L1`）时只取最后一段。待确认：圆柱面能否代替直线（目前按不能处理）。
  - **任务 9**：`Kbe.LineAxis(product, "Part1.1", "AxisLine")`（AxisLine 是几何集中的两点直线）报 `GetPointsOnCurve failed`。待确认：产品上下文中 `CreateReferenceFromName("根/实例/!AxisLine")` 能否引用几何集中未发布的特征（还是要写成 `!零件号/几何集/AxisLine` 或先发布）；同一写法也用于 `AddRevoluteJoint` 的直线和平面、catia-mcp 的 `_component_ref`。报错信息已改为提示改用 3D 直线、实体直边或轴上一点和方向。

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
  - 2026-12-06 现场（R30 SP0）：任务 5 的 `KbeTool.exe` 连接成功，但 `ActiveDocument` 返回 E_FAIL，而测试装配此时在 catia-mcp 连接的 CATIA 中是打开的。怀疑程序连到了另一个 CATIA 进程（或权限级别不同）。`Kbe.ActiveDocument()` 现在会报出“这个 CATIA 有 N 个打开的文档”，N = 0 时平台按环境问题停下。现场确认只有一个 CATIA 进程，另一个可能是测试装配不是活动窗口：平台现在在运行程序前用 `catia_activate_document` 激活测试模型（setup 第一步建的文档），报错中也列出打开的文档和活动窗口。待确认：激活后 `ActiveDocument` 是否正常；若仍失败，按报错中的文档和窗口判断原因。
- [ ] **C# / VB.NET 传空对象参数**（任务 1“生成随机曲面”：`loft.AddSectionToLoft(r, 1, null)` 在 R30 上连续报 DISP_E_TYPEMISMATCH，修复 7 版没有改对）：推测 `dynamic` / 后期绑定把 `null` 传成 VT_EMPTY，CATIA 需要空的 IDispatch。函数库新增 `Kbe.Nothing`（`DispatchWrapper(null)`），检查阶段对 CATIA 方法参数中的 `null` / `Nothing` 报错（`com-null`）。待确认：`Kbe.Nothing` 在 R30 上可用于 `AddSectionToLoft` 的第 3 个参数，以及“方法 Update 失败”是否由随机点退化引起。
- [ ] `ActiveDocument` 偶发 E_FAIL（任务 1：06:28、06:38 两次失败，09:12 以后同样的 `Kbe.ActivePart()` 正常；任务 5 在 14:21–14:31 失败）：同一 CATIA 进程中时好时坏，说明与 CATIA 当时的状态（活动窗口）有关。平台已在运行前激活测试模型；报错会列出打开的文档和活动窗口，再次出现时据此判断。
- [ ] **.NET 程序完全无法使用 CATIA**（2026-12-07，任务 1 和任务 5 各 3 版代码）：激活测试模型后，`KbeTool.exe` 读 `ActiveDocument`、`Documents.Count`、`ActiveWindow` 全部 E_FAIL；同一时刻 catia-mcp（Python 后期绑定）正常操作同一个 CATIA。Bridge 工作目录从 `E:\tools\MCP` 换到 `E:\MCP` 之后的每一次运行都这样，旧目录下 09:12–11:57 的运行能正常访问 CATIA。原因未确认，推测：C# `dynamic` 会先向 CATIA 取类型信息（GetTypeInfo / 类型库），catia-mcp 只用 IDispatch 调用、不需要类型信息；也可能是有多个 CNEXT 进程，或权限级别不同。处理：
  - 运行时在工具代码之前连接并自检（步骤“连接 CATIA”）：先用 IDispatch 读 `Documents.Count`，再试 `dynamic`；`dynamic` 不行就改用 `ComDispatch`（只用 IDispatch，与 CATScript 相同），日志写“调用方式 IDispatch（C# dynamic 不可用：…；GetTypeInfo 0x…）”。
  - 两种方式都不行：重试 20 秒后报 `KbeEnvironmentException`，附 CNEXT 进程数量、启动时间、是否响应和程序位数；平台按环境问题停下，不再做代码修复。
  - 注册 COM 消息过滤器：CATIA 忙时拒绝的调用（RPC_E_CALL_REJECTED）在 60 秒内自动重试。
  - 待确认：日志中的“调用方式”和 GetTypeInfo 结果；`ComDispatch` 下数组参数按引用传（`GetCoordinates` 等由 CATIA 填写的数组）在 R30 上是否正常。
- [ ] `Kbe.Update` 失败时用 `Part.IsUpToDate` 列出没能更新的元素（任务 1 的“方法 Update 失败”）。待确认：R30 上 `IsUpToDate` 对更新失败的曲面返回 False。
- [ ] `Kbe.CheckInterference`（.NET 函数库，只用 Mono 编译过）：与 catia-mcp 的 `catia_check_interference` 同一做法（`FirstGroup` / `SecondGroup` + `ComputationType = 3`，先 `ActivateDefaultShape`）。待确认：从外部 exe 调用结果与 catia-mcp 一致，临时 Clash / Group 被删除；`Products.Item("Part1.1")` 按实例名取组件可用。
- [ ] 确认编译器输出的中文错误信息没有乱码（Bridge 用 `-utf8output` 参数，并对代码页做了兜底）。
- [ ] 用 `kbe-bridge gen-interop` 生成互操作程序集，配置 `dotnet_interop_dir`，确认强类型代码（如 `MECMOD.Part`）能编译，写错的成员名会被编译器拦下。
- [ ] 公司安全策略是否允许在工作目录中运行新编译的 exe；如有要求，需要评估代码签名。
- [ ] **服务器编译 + 内存运行**（只在 Linux 上用 Mono 和模拟器验证过）：服务器（Windows）上确认 `Framework64\v4.0.30319\csc.exe` 能编译运行时和工具，中文错误信息不乱码；设计师电脑上第一次运行时 Bridge 编译出 `.kbe_cache\loader-*\KbeLoader.exe`；跑一次自动测试和一次代码页“运行”，确认对话框、点选、CATIA 连接与以前相同，工作目录 `kbe_runs\…` 下没有 `KbeTool.exe` 和源码。重点看现场的防护软件是否拦截“从标准输入收到程序再在内存中加载”（`Assembly.Load(byte[])`）；被拦时先把 `KbeLoader.exe` 加入白名单或做代码签名，仍不行就设 `KBE_DOTNET_COMPILER=node` 回到旧方式。
- [ ] 参数对话框（`Kbe.Field` + `Kbe.ShowForm`）：用 Windows 自带的 csc 编译运行时（新增引用 System.Windows.Forms、System.Drawing），双击 `KbeTool.exe` 确认对话框显示在 CATIA 前面、中文标签不乱码、高 DPI 下布局正常、回车 = 确定、Esc = 取消，取消后模型没有变化；VB.NET 工具同样验证一次。（Linux 上只用 Mono 验证了编译和测试模式，没有看到真实界面。）
- [ ] **对话框中的“在 CATIA 中选择”（`Kbe.PickField`，任务 6 的选择零件需求）**：点“选择…”后对话框保持显示（输入项变灰，可拖开），运行时在主线程调用 `ActiveDocument.Selection.SelectElement2(["Product"], 提示, False)`，选中后取 `Selection.Item(1).Value.Name` 填入。（以前是先关闭对话框再重新显示，现场反馈像是“最小化”，已改。）待确认：从外部 exe 调用 `SelectElement2` 时 CATIA 是否进入点选状态并在状态栏显示提示（可能需要先把 CATIA 窗口切到前台）；装配中点选零件时 `Value` 是实例 Product、`Name` 是实例名（如 `Part2.1`），而不是零件里的几何；Esc 取消返回 "Cancel"；`ComDispatch` 方式下数组参数是否可用。若 `SelectElement2` 不可用，改试 `SelectElement3`。对话框打开时在最前，但不再始终置顶（现场反馈影响调试），用户可以切到 CATIA 或其他窗口。待确认：对话框留在屏幕上时，CATIA 能否正常接收点选（若被挡住，把对话框拖开即可）。（只用 Mono + Xvfb 验证了对话框在选择期间保持显示、选择在主线程执行、结果填入；未连真实 CATIA。）
- [ ] **对话框的选项、按钮和图表（`Kbe.ChoiceField` / `Kbe.ActionButton` / `Kbe.Chart`，任务 26 的单选 / 下拉、“上一步 / 下一步”、距离曲线）**：选项不超过 3 个显示为单选按钮，更多为下拉框；自定义按钮点击后读取输入、在主线程执行（可以操作 CATIA），对话框带着结果和图表重新显示；图表用 GDI+ 自绘折线（不依赖图表控件）。自动测试时选项值必须是选项之一（不给则取默认项），`KBE_Actions` 在“运行”之后依次“点”按钮。待确认：Windows 上的字体、高 DPI 下的图表大小和对话框布局；按钮操作 CATIA 后对话框回到原位置。（只用 Mono + Xvfb 看过对话框和图表，未连真实 CATIA。）
- [ ] 代码页的“运行”按钮（手动运行）：Bridge 在设计师电脑上启动 `KbeTool.exe 日志 "" --interactive`，确认对话框显示在 CATIA 前面、1 小时内完成即可，日志与结果回到任务页；用户关闭对话框（取消）时显示 CANCELLED。
- [ ] **半自动 / 手动测试**（12-25 改版，只用模拟 CATIA 和替身模型验证过）：设计师先在 CATIA 中打开自己的数模，任务页测试方式为半自动时，确认平台不建测试模型、直接以 `--interactive` 启动程序，设计师操作对话框、关闭程序后，任务页显示日志分析（运行情况、每条功能 ✓/✗/?、问题）；确认分析与实际一致、日志信息足够判断（不够时调整 `generate.md` 的日志要求）。手动方式同样走一遍（不做日志分析）。另：`catia_new_elements` 在真实 CATIA 中 mark / 列出新增元素是否完整（草图、几何集中的几何集）。
- [ ] **run.log 12-25 两处修正**（只用编译检查和模拟器验证过）：① 对话框中点选的文字实体名称是 `Body.3` / `Solid.1`，`SplitKeeping` 判断保留侧时按名称找不到（`FindElement` 只查几何图形集和草图），现在也查几何体及其中的特征；待确认 SPA 测量对整个几何体（Body）求最小距离可用。② LTA / VALIDAT 的浮动工具栏仍被记成“CATIA 弹窗”（没有 DockBarFloat 子窗口）：现在窗口类或子窗口类含 toolbar / dockbar / rebar 的都跳过，日志的弹窗行带上窗口类；若仍出现，按日志中的窗口类再补规则。
- [x] **方向对照测试**（12-26，V5R32 SP6，设计师现场跑 `catia_direction_probe`）：凸台 DirectionOrientation 0 → 沿草图法向（H×V）拉伸，1 → 反向；凹槽 0 → 沿草图法向切，1 → 反向；实体分割 SplittingSide 0 → 保留平面法向（GetPlane）一侧，1 → 另一侧；加厚（XY 平面内的平面曲面）方向 0 → 第一厚度在测量法向一侧，1 → 另一侧，对调两个厚度 → 换到另一侧。已写成规则（`_side_value` / `Kbe.SideValue`）：参考点投影到草图平面 / 切割平面，建之前直接设方向，建好后用增减材料核对一次，不符时反转并写警告。加厚仍用预期距离核对（曲面的测量法向与加厚方向不一定一致，task 82）。只测过 XY 平面：其他平面（偏移平面、三点平面）上规则是否成立由“建好后核对”兜底，出现警告请反馈。
- [x] **实体特征的测量结果是别的几何体的**（12-26 / 12-27 日志，修复只用替身验证过）：文字实体 Solid.1（实体.1）在 Body.3（FAW-VW）中。测 `Body.3`：体积 5862 mm³，重心 (3616.9, -397.1, 403.2)；测特征 `Solid.1`：体积 180058 mm³，重心 (3614.7, 0.0, 452.9)，与 PartBody 及其中的 ThickSurface.1 完全相同，也就是测到了整个后盖。因此 toward=实体.1 的参考点（点.52）落在车身对称面附近，离多重提取.1 224.218 mm，不在文字上，投影不到曲面，方向核对也失效。之前写的“实体.1 很可能是整个后盖”是误判。现在测量、测距、取重心时，实体特征一律换成所在几何体（`refs.solid_owner` / `Kbe` 的 `SolidOwner`）。待确认：(1) 重新加厚时 `*_Toward` 点落在文字上；(2) CATIA 为什么这样返回（可能与当前工作对象有关：12-26 新建的 ThickSurface_Body3Side 按特征测量是对的）。参考点真的在曲面旁边时，仍在加厚之前报错并保留投影点。12-27 设计师在设计助手中复现：测“实体.1”得 180.06 cm³，指明几何体后得 5.86 cm³；同日补上 `catia_measure_body` 传入特征名的情况，待重新发布 catia-mcp 后确认测“实体.1”得 5.86 cm³。**12-27 03:16 现场确认**：测“实体.1”得 5862 mm³（实际测 FAW-VW），朝它加厚 10 mm、按平面.12 截断并保留它一侧、反方向加厚 5 mm 都正确（设计师核对）
- [ ] **三个容器**（设计师 12-27，部分已现场确认）：实体在 KBE_Body，点线面在 KBE_Geo（过程元素在 KBE_Process），草图在 KBE_Sketch（`HybridBody.HybridSketches.Add`）。已确认（12-27，V5R32 SP6，`catia_direction_probe`）：几何图形集中的草图可以给几何体里的凸台和凹槽用（Pad +32000 mm³，Pocket −500 mm³）。待确认：(2) 建草图、几何图形集后还原 `InWorkObject`，下一个凹槽切在上一个实体所在的几何体；(3) 几何图形集的子集能用 `HybridBody.HybridBodies.Add()` 新建；(4) 在同一零件上运行两次，第二次三个容器都带 `_2`。
- [ ] **停用《后盖文字检具》后的对比**（设计师 12-27）：三个配方直接组合做同一个检具需求，步骤见 `stacks/catia/stack/docs/retired_recipes/README.md`。
- [ ] **加厚后树上的待更新标识**（设计师 12-27，修复只用替身验证过）：朝向核对后对调厚度时只执行了 `UpdateObject(加厚)`，几何体和零件仍标记为待更新（Local Update 后消失；连续建两个时，第一个的标识被第二个建立时的整体更新清掉，只看得到最后一个的）。现在对调后再执行一次 `part.Update()`（`_refresh` / `Kbe` 的 `Refresh`）。待确认标识不再出现
- [ ] **方向线**（12-26，只用替身验证过）：各种方向判断共用（`_direction_line` / `Kbe.DirectionLine`）。凸台 / 凹槽 / 实体分割：从参考点在草图平面 / 切割平面上的投影点出发，沿实际的拉伸 / 切除方向（或指向保留一侧），20 mm；加厚：从参考点在曲面上的投影点指向参考点（核对失败时也建，便于查看）。放在 KBE_Process 下的 KBE_Directions，名称“特征名_Dir”，端点和投影点一起隐藏。待确认：显示后方向与 Preview 箭头一致；投影点（AddNewProject）在曲面边界外时会失败（只写警告）
- [ ] **通用方向判断 OrientToward**（12-26，只用替身验证过）：`Kbe.OrientToward` / `catia_orient_toward`。凸台 / 凹槽 / 实体分割用“特征停用前后几何体体积和重心之差”求出增加或去除的材料重心，再看它在草图平面 / 切割平面的哪一侧。已确认（12-27 方向对照测试）：停用 / 启用前后量体积、0 / 1 互换即反向、SplittingSide。待确认：(4) 曲面分割的 CuttingElem 属性能取到切割元素
- [ ] **朝某个元素一侧加厚**（12-26 改，只用替身验证过）：`Kbe.ThickSurfaceSideOf` / `catia_thick_surface(toward=...)` 不再用偏移探针（设计师认为不合适）。改为（12-26 设计师确认“按预期距离”）：先按曲面自身方向（方向 0）建加厚，目标点到曲面距离 d，朝向时“实体到目标点”应为 max(d − 第一厚度, 0)（厚度等于 d 时点正好在加厚后的面上），背向时为 max(d − 第二厚度, 0)；是后者就对调 TopOffset / BotOffset 再测，必须符合前者；两者都不符（点不在曲面正上方等）报错并写明三个距离。待确认：(1) TopOffset 就是界面上的 First Offset；(2) 对调两个值后几何确实移到曲面另一侧；(3) 对 ThickSurface 特征直接 GetMinimumDistance 能测到它的实体结果。设计助手日志 12-26 14:42：toward 给的是 Solid.1，它的体积、面积、重心和 ThickSurface.1 完全相同（重心 Y≈0，在对称面上），像是整个后盖实体而不是文字，用它的重心判断“文字一侧”不可靠
- [ ] **两个凹槽是否重叠**（12-25，只用替身验证过）：`Kbe.PocketOverlap` / `catia_pocket_overlap` 用凹槽的草图、限制和方向做凸台再相交。12-27 方向对照测试：DirectionOrientation 的 0 / 1 对凸台和凹槽含义相同（只是新建时的默认值不同）；代码原来按“相反”处理，切除材料建到了反侧，已改为取相同的值。待确认：②已被凹槽使用的草图能再给别的几何体里的凸台用；③两块不重叠时相交特征更新失败（代码按不重叠处理并停用该特征）；④GetMinimumDistance 能直接量两个几何体。
- [ ] **KBE 实体都建在本次运行的几何体中**（12-25，只用替身验证过；12-27 起名称固定为 KBE_Body）：Pad / Pocket 等在 `InWorkObject` 为新几何体时建在其中；新几何体里第一个特征是 Pocket（没有实体可切）时 CATIA 会报错，需确认提示是否清楚；ThickSurfaceToward 用加厚前后几何体的体积和重心求新增实体重心来核对朝向。
- [ ] **凹槽 Second Limit 可为负**（12-25，只用替身验证过）：`Kbe.Pocket(..., secondDepthMm)` / `catia_pocket(second_depth)` 设 `SecondLimit.LimitMode = 0`（长度）和 `SecondLimit.Dimension.Value`。待确认：负值在真实 CATIA 中被接受且方向与对话框里 Second Limit 一致。
- [ ] **任意元素上取点**（12-25，只用编译和替身验证过）：`Kbe.AnyPointOn` / `catia_point_on_element` 按 Measurable 的 Volume / Area / Length 判断类型。待确认：实体特征（如 Solid.1）的 Parent.Parent 是所在 Body；AddNewPointOnSurface（无参考点、距离 0）落在提取面的中间。
- [ ] **加厚建在新几何体并核对朝向**（task 82，12-25，只用编译和替身验证过）：`Kbe.ThickSurfaceToward` / `catia_thick_surface` 默认在空的 KBE_Body 或新几何体 name_Body 中加厚（在 PartBody 中与后盖实体相切时更新失败，弹出 “Tangent configurations have been created during boolean operation”），朝向判断 12-28 起改为第 4 节“先判断方向再加厚”。待确认：新几何体中加厚能一次更新成功。
- [ ] **按外部点判断曲面方向 / 保留侧**（12-25，只用替身验证过）：`Kbe.SurfaceNormalToward` / `catia_surface_normal_toward`（点投影到曲面 → 垂足处切平面法向 → 翻到点一侧），`Kbe.SplitKeepingSideOf` / `catia_gsd_split_keep_side`（截断平面：保留部分重心与点同侧；其他截断元素：保留离点较近一侧）。待确认：点投影到曲面（垂足在曲面边界外时）是否失败；分割后曲面的 GetCOG 可读；翻转后重心随之更新。
- [ ] **布圆草图平面垂直于圆心处曲面法向**（12-25，只用替身验证过）：`Kbe.CircleSketches` / `catia_circle_sketches` 在每个圆心处做曲面切平面取法向，圆心沿法向偏离 offset，草图平面过圆心、法向为该法向；direction 只定外侧。待确认：圆心点在后盖（含挖孔后的曲面）上时 AddNewPlaneTangent 能建出来；切平面法向的朝向在各圆心是否一致（不给外侧方向时可能有的朝里）。
- [ ] **接合曲面默认 Check tangency**（12-25，只用替身验证过）：`Kbe.Join` / `catia_gsd_join` 对有面积的元素调用 `HybridShapeAssemble.SetTangencyContinuity(True)`。待确认：方法名与录制宏一致；后盖、翻边各片在真实模型上是否相切（不相切时接合会更新失败，需要再决定是否对这类接合关掉）。
- [ ] **后盖截断保留侧与翻边支撑一致**（12-25，只用编译检查验证过）：`FlangeSupport` 有截断时在截断后的引导线中点建 `name_Keep`（`r.KeepPoint`，catia-mcp 结果的 `keep_point`），`Kbe.CutLikeSupport` 用 `r.CutPlanes` 依次截断后盖并保留与它相接的一侧。待确认：后盖所选面在引导线中点处与引导线相接（测距为 0），另一侧不为 0；引导线中点恰在两个面的接缝上时是否仍可判断。
- [ ] **`Kbe.ShowTool`（输入和结果在同一个对话框，只用 Mono 验证过测试模式）**：在设计师电脑上确认点“运行”后对话框短暂关闭、计算完成后在原位置带着结果重新出现；结果项只读可复制；出错信息显示在底部；“选择…”与 ShowForm 相同；VB.NET 用 `AddressOf` 传计算过程可以编译。
- [x] R34 的 `SaveAs` 把文档名改为文件名的大写（任务 6 日志：`TestAsm.CATProduct` 另存后为 `TESTASM.CATProduct`）。平台关闭测试模型时已按此处理。

## 2.2 Python 程序（Automation，pywin32）

只用替身 pywin32（Linux）和模拟 CATIA 验证过。

- [ ] 设计师电脑上的 Python：版本（运行时按 Python 3.8 语法写）、`pip install pywin32` 是否允许；catia-mcp 是打包版（exe）时，设置 `CATIA_MCP_PYTHON` 指向这个 python.exe。
- [ ] `win32com.client.GetActiveObject("CATIA.Application")` 能连上设计师启动的 CATIA（R34 SP3），`Documents.Count`、`ActiveDocument.Part` 正常；与 catia-mcp 连到的是同一个 CATIA。
- [ ] pywin32 后期绑定的细节：无参数方法要不要加括号（`part.Update()`）、`HybridBodies.Item("名称")` 按名称取、属性赋值（`hb.Name = ...`）、传 `None` 给对象参数时 CATIA 收到的是什么（VT_EMPTY 还是空 IDispatch，对应 .NET 的 `Kbe.Nothing` 问题）。
- [ ] `Kbe.array_call(point, "GetCoordinates", 3)`：经 `SystemService.Evaluate` 调 VBScript 填数组，与 catia-mcp `vbs_array` 相同，确认返回 3 个数。
- [ ] 中文：日志按 UTF-8 写，`python -X utf8` 运行；交互运行时 tkinter 对话框的中文、打开时在最前（不再始终置顶）和高 DPI。
- [ ] 公司安全策略是否允许在工作目录中运行 Python 脚本。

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

## 4.1 catia-mcp 编译包（Linux 上已验证编译、加载和热替换；Windows 待验证）

- [ ] 在 Windows 构建机上 `python scripts\build_package.py --version x` 编译成功（Nuitka + MSVC），生成 `cp3xx-win_amd64` 包。
- [ ] PyInstaller 打包的 kbe-bridge.exe（`--exclude-module catia_mcp`）能加载下发的 `.pyd`：`kbe-bridge.exe mcp` 启动，节点页显示工具数量。
- [ ] 编译后的 catia-mcp 在真实 R34 上运行 1.1 / 1.2 节的用例（重点：pywin32 COM 调用、`catia_run_macro`）。
- [ ] 发布新版本时，正在运行的测试结束后才更新；更新过程中 CATIA 不受影响（只重启 catia-mcp 进程）。
- [ ] 杀毒软件 / 应用白名单是否拦截 `%APPDATA%\KBE\mcp_packages` 下的 `.pyd`（如拦截，需要 IT 加白名单或改目录）。
- [ ] Python（catia-mcp 工具）需求的 CATIA 测试：真实 catia-mcp（编译包）在 `CATIA_MCP_EXTRA_TOOLS` 下导入源码形式的 `gen_*.py`（Nuitka 编译的包能否导入未编译的模块、相对导入 `..registry` 是否成立）；Bridge 重启 catia-mcp 的耗时；测试后卸载是否干净。
- [ ] 平台服务器上直接构建（“AI 生成工具 → 构建”）：服务器 Python 与 kbe-bridge.exe 的 Python 版本一致，Nuitka + MSVC 在服务账户下能运行（编译耗时、杀毒软件）。
- [ ] AI 生成的工具在真实 R34 上的正确率：用 3～5 个真实能力需求试生成，记录通过检查的比例、管理员修改量、在 CATIA 中实际运行的结果。

## 4.2 多用户版：Bridge 安装包、自动更新、登录（只在 Linux 上用替身验证过）

- [ ] `deploy\windows\build-bridge.ps1` 在 Windows 构建机上生成 `kbe-bridge-版本.zip`（PyInstaller `--onedir`），解压后 `app\kbe-bridge.exe` 能启动。
- [ ] `-WithPython`：嵌入式 Python 修改 `._pth`（`import site`、`Lib\site-packages`）后能 `import win32com.client`，pywin32 的 DLL（`pywintypes3x.dll`）不需要 `pywin32_postinstall` 也能加载；Python 工具经 `CATIA_MCP_PYTHON` 运行正常。
- [ ] 网页“程序发布”在 Windows 服务器上打包：`build-bridge.ps1 -Version x -Python <平台 python>` 从平台进程中启动能成功（PowerShell 执行策略、服务账户能访问 PyPI / python.org、杀毒软件）；打包期间平台照常响应。
- [x] 旧的 .cmd 安装程序（PowerShell 解出 base64 脚本并下载）被现场杀毒软件拦截 → 改为“下载安装包（含 bridge.toml）+ 解压 + install.cmd”。
- [ ] 个人安装包：浏览器下载 zip、资源管理器解压后，杀毒软件是否放行 `install.cmd`、`kbe-bridge.cmd` 和 `app\kbe-bridge.exe`（PyInstaller 打包、没有代码签名的 exe 有时会被误报；被拦时请 IT 把安装文件夹加入信任，或考虑给 exe 做代码签名）。
- [ ] `install.cmd` 在普通用户权限下运行：桌面（含 OneDrive 重定向的桌面）出现“KBE Bridge”并能启动；选择开机启动后，重新登录 Windows 时自动启动。
- [ ] 启动器 `kbe-bridge.cmd`：收到更新后退出码 3 → 换上 `staged`、保留 `app.old` → 新版本连接成功；把新版本故意做坏（启动即退出），确认自动回滚到旧版本。杀毒软件是否拦截替换 exe。
- [ ] 现场（0.1.3 → 0.1.6，两台电脑）：自动更新报 `[WinError 5] 拒绝访问`，`staged.part` 改名为 `staged` 失败。推测是杀毒软件正在扫描刚解压的文件（未在现场确认）。已改为直接解压到 `staged`、不再改名，启动器换文件夹时重试；待确认：手动装上新版本后，再发布一个版本能自动更新成功。
- [ ] 更新时机：CATIA 正在执行测试或工具时不更新，空闲后才更新；更新期间平台任务进入 `waiting_node`，Bridge 重连后继续。
- [ ] 内网 HTTP（无 https）下登录 Cookie 正常保存（SameSite=Lax，不带 Secure）；接 nginx + https 后带 `X-Forwarded-Proto: https` 时 Cookie 带 Secure。
- [ ] 工具库“运行”：普通用户在自己的电脑上运行 C# 工具（平台下发代码、Bridge 本机编译），对话框显示在 CATIA 之上，结果回到网页。
- [ ] 多人同时使用：两三个用户同时跑流水线和运行工具，各自的任务只用自己的电脑（`hub.for_user`），不会占用别人的 CATIA。
- [ ] 操作记录（执行节点页，管理员）：计算机名靠 IP 反查 DNS 得到，公司 DNS 没有反查记录时只显示 IP；以后接 nginx 时要传 `X-Forwarded-For`，否则所有人都显示 nginx 的地址。
- [x] 现场（服务器）：CATIA 普通权限运行，cmd / PowerShell 默认以管理员身份打开，从中启动的平台连不上 CATIA（0x800401E3，ROT 中看不到 CATIA）；普通权限下 .NET 与平台 Python 都能连上。平台和 Bridge 现在以管理员身份启动时会在窗口中提醒。
- [x] 现场（客户端）：解压在 C 盘用户目录时连不上，改装到 D 盘后正常（疑为企业对 C 盘用户目录的管控）。
- [ ] 现场：客户端 PowerShell 能 `GetActiveObject("CATIA.Application")`（返回 34），Bridge 却报 0x800401E3，且 Bridge 与 CNEXT 都不是“提升的权限”。待用 `kbe-bridge.exe doctor` 查 Bridge 的完整性级别 / 受限令牌（怀疑企业安全软件对用户目录下未签名的 exe 受限运行）。
- [ ] 先启动 Bridge（catia-mcp）、后启动 CATIA：catia-mcp 每次调用时才连 CATIA，连不上不缓存；CATIA 关掉重开后，第一次调用遇到断开会自动重连重试一次。现场确认：CATIA 刚打开、还在加载时调用会失败，稍等再试；**Bridge 和 CATIA 必须以相同权限启动**（一个“以管理员身份运行”、另一个不是时，`GetActiveObject` 找不到 CATIA）。

## 4.3 程序运行中使用 AI（只用模拟 CATIA 和替身模型验证过）

- [ ] 程序运行（对话框打开、等待设计师确认）期间，catia-mcp 同时调用 CATIA 的其他工具（`Kbe.Agent` 的查询和修改）：两个 COM 客户端同时操作同一个 CATIA 是否稳定；程序的对话框是否挡住 CATIA 的响应。
- [ ] 设计师电脑上的程序能直接访问 `KBE_SERVER`（Bridge 连接服务器用的地址）：公司代理、防火墙、杀毒软件是否拦截程序发出的 HTTP 请求（程序不使用系统代理）。
- [ ] `Kbe.Look`：`ActiveViewer.CaptureToFile(5, …)`（JPEG）在 R34 中从外部程序调用能截图；截图大小是否合适（太大时视觉模型可能拒绝）。
- [ ] 公司视觉模型接收 `data:image/jpeg;base64,…` 形式的图片。

- [ ] `catia_analyze_part` 的关系：R34 中各类元素的输入属性名（`HybridShapeLinePtPt.PtOrigin`、`HybridShapePlaneOffset.Plane`、`Pad.FirstLimit.LimitingElement`、`RectPattern.ItemToCopy` 等）能读出、`Reference.DisplayName` 的格式；公式的 `NbInParameters` / `GetInParameter` 是否可用（不可用时只有表达式文字）。草图的支持面：Automation 没有直接属性，改为用 `Sketch.GetAbsoluteAxisData`（树上的 AbsoluteAxis：原点 + H/V 方向）算出草图平面，再与原点平面和几何图形集里的平面元素（`SPAWorkbench.GetMeasurable(...).GetPlane`）比几何，重合的就是支持面；要验证：R34 中这两个调用都可用、坐标是零件坐标（mm）、平面元素的 `GetPlane` 原点是否在平面上。草图建在实体面上时匹配不到（`support` 为空，只给平面几何）。
- [ ] `catia_set_visibility`：`Selection.VisProperties.SetShow(1)` 隐藏、`SetShow(0)` 显示；投影时 `hide_input=true` 隐藏投影前的点。

- [ ] 曲面布圆的均分：闭合的一排上用“参考点 + 比例 j/m”取 m+1 个采样点（比例 1 应回到参考点），按直线距离均分后再按比例建点。确认 V5R34 上比例 1 确实回到参考点（否则判为不闭合，退回按弧长等分），以及 48 到 160 个采样点的耗时可接受。

- [ ] KBE 函数库收到 CATIA 的 Reference（`Kbe.Faces` / `Kbe.Edges` / `FlangeSides` 找出的面和边）时原样使用，不再 `CreateReferenceFromObject`（任务 34：`FlangeSides` 合并外板、翻边的面时报 “The method CreateReferenceFromObject failed”）；按 `DisplayName` 属性判断是不是 Reference：R34 中特征对象读 `DisplayName` 会报错、Reference 能读到。现场用设计师选的几段引导线再跑一次 `Kbe.FlangeSides` / `Kbe.FlangeSupport` 确认。
- [ ] 工具对话框的新布局（左侧输入、结果和按钮宽 l，按钮多时换行；图表在右侧再宽 l；高度不超过 l；AI 对话窗口 l × l 开在工具对话框右边）在 Windows 和设计师的屏幕缩放（125% / 150%）下的效果；只在 Linux 的 Mono 上截图看过。
- [ ] 经过点的平行曲线（`ParallelCurveThrough` / `catia_gsd_parallel_curve` 的 through_point / `catia_tangent_curve`）：先用 `HybridShapeCurvePar.PassingPoint`（对话框里的“点”方式，定义为引导线 + 曲面 + 切点）。确认 R34 接受这个属性、更新后曲线经过切点（偏差 ≤ 0.01 mm）；不接受时日志写 “passing point refused”，退回为求解距离。
- [ ] 工具运行中的窗口（C# / VB.NET 运行时 `Busy`）：点“运行”或步骤按钮后，对话框原位置显示变灰的画面（`Graphics.CopyFromScreen` 截取），不置顶（打开时在前面一次，调试时可以切到别的窗口），只能点“强制关闭”（结束程序进程）。在 Windows 上确认：截图位置正确（125% / 150% 缩放）；CATIA 弹出选择提示、AI 对话框、消息框时它会让开；强制关闭后 CATIA 不受影响，未完成的操作可以撤销。

## 4.4 任务 40 修复的待验证项（只用模拟器验证过）

- [ ] FlangeSides 传入接合 / 截断后的引导线时，`Search("Topology.Edge,sel")` 能把它拆回各段边。拆不开时会沿全长每 20 mm 取点，需确认取点在 Ctrl 多选 2～3 段时都能找到两侧面。
- [ ] 取点落在两段引导线接点（多于两个面）时跳过后，外板 / 翻边各段能接合（任务 40 曾报 KBE_Panel 接合 UpdateObject 失败）。
- [ ] 文字走向参考选的是实体边（Selection_REdge）时：点投影到边失败 → 提取成曲线后再投影能否成功；不行时用起点到终点方向是否够准。
- [ ] 切点：交线后取离引导线点最近的解（Near），整条 547 mm 引导线时整体更新不再在 Intersect 处失败（任务 44）。
- [ ] Kbe.Join / catia_gsd_join：实体上选的面先逐个提取再接合，接合面积等于所选面积之和（任务 40/43/44：77560 对 399909 mm²）；实体上选的几条相连的边同样先提取再接合，接合长度等于各边长度之和。
- [ ] Bridge 测试确认窗口超时（MessageBoxTimeoutW 返回 32000）报为“无人响应”，不再报为“用户拒绝”。
- [ ] 翻边支撑截断：经过截断点、垂直于 Z（Y）轴的平面能截断接合后的引导线和翻边曲面；保留引导线中点一侧是否符合设计师意图；截断平面作为输出可见。
- [ ] 文字框线：给了垂直于文字的方向时先做平面，不投影到后盖，框尺寸与原方法一致。
- [ ] Kbe 函数建元素时立即 UpdateObject：真实 CATIA 中是否有元素需要后续步骤才能更新（若有，这些函数要改回只追加）；建不出来时删除并报错是否正确。
- [ ] 装配中选别的零件上的元素：`LeafProduct.ReferenceProduct.Parent.Name` 能否取到元素所在零件的文档名；在零件文档中直接选时是否等于当前零件。
- [ ] 接合后的翻边支撑曲面整体测面积报 `The method Area failed`（任务 45）的原因；`Kbe.GetArea` 改为失败时逐个面测量再相加，需确认结果正确。
- [ ] 文字框平面（任务 49，设计师 12-23）：经过字母重心沿文字法向的直线与后盖曲面相交（直线、交点、切平面分别为 TextNormalAxis / TextNormalOnPanel / TextTangentPlane），在交点处做后盖切平面，三个草图建在这个平面上。需确认：交点唯一，切平面的法向与给定文字法向基本一致（日志会记夹角）；直线没碰到后盖时退回“经过重心的平面”。模拟器没有曲面几何，这条路径只能在真机上验证。
- [ ] `Kbe.ProjectAlong`：整个草图沿草图平面法向投影到接合后的后盖曲面，结果是否闭合。
- [ ] 建不出来的元素保留并停用（`Part.Inactivate`）：停用后零件整体更新是否不再因它失败；`Part.IsInactive` / `Part.IsUpToDate` 是否能对几何图形集中的元素、实体中的特征给出正确状态（日志中的 TREE 行）；零件很大时记录树状态会不会太慢。
- [ ] 新建测试零件时零件号已被打开的文档占用（任务 50）：自动改用 `_2` 等后缀。
- [ ] FlangeSupport 失败时不再删除本次生成的元素（任务 44 曾因残留元素导致后续整体更新失败）：建不出来的元素已停用，需确认后续 `Part.Update` 不再因它们失败。
- [ ] 文字框线（任务 51/56）：文字法线改为无限长直线。任务 56 现场没有 `LengthType` 属性（“System.__ComObject 未包含 LengthType 的定义”），现在先调用 `SetLengthType(1)`，再试属性，都不行时用两侧各 50 m 的直线（日志中会说明）。需确认哪种方式生效，且与后盖求交得到一个点。
- [ ] 草图轴先设定再画（12-24，任务 61：草图圆没有落在空间圆心上，只用模拟器验证过）：原来在 `Sketches.Add` 之后立即读 `GetAbsoluteAxisData` 换算坐标，怀疑 CATIA 此时还没算出草图轴（读到默认值），圆因此偏离。现在 `CircleSketches` / `CirclesOnSurface` / `FrameSketch`（C#）和 `catia_circle_sketches` / `catia_circles_on_surface` / `catia_frame_sketch`（catia-mcp）都像录制宏一样，先 `SetAbsoluteAxisData`（原点 = 圆心或框中心，H 在平面内，V = 法向 × H）再画，每个圆在自己草图的 (0, 0)；C# 关闭草图后读回轴，与设定不一致时写日志。待确认：R34 上 `SetAbsoluteAxisData` 在 `OpenEdition` 之前调用有效、读回的轴与设定一致、圆心与空间点重合。任务 66（12-24）的日志：C# 通过 dynamic 调 `sk.GetAbsoluteAxisData(arr)` 读回全 0（`SetAbsoluteAxisData` 有效，草图本身正确），原先圆偏离、`SketchToCurve` 的空间直线建不出来（所有角点都换算到原点）都是这个原因；现在 C# 优先用本次设定的轴，否则像 catia-mcp 一样用 VBScript（`SystemService.Evaluate`）读，全 0 时停止报告。待确认：VBScript 读法在 R34 上读得到非零的轴。
- [ ] 测试时 CATIA 弹出许可证报错“license file does not support this version Feature: CV5_RPS”（12-24，任务 61）：设计师确认与 FlexLM 4.8.3（基于 FlexNET 11.19.6.0）有关。当时日志里没有记录到；现在 C# 和 Python 运行时每秒读一次 CATIA 进程（CNEXT.exe）的弹窗并写进 run.log（“CATIA 弹窗 step=[…] 「标题」 内容”，出错时再读一次），catia-mcp 也读无所属窗口的标准对话框。待确认：R34 上这个许可证弹窗属于 CNEXT.exe 进程（不是许可证管理器的独立进程）、能读到文字；它在哪一步、哪个命令时弹出，CV5_RPS 对应的产品模块。
- [ ] 草图投影前先转成空间曲线（`SketchToCurve`）：直线草图按 `Line2D.GetEndPoints` 和 `GetAbsoluteAxisData` 重建空间直线再接合，需确认坐标与草图重合；含圆弧的草图用 `AddNewCurveDatum`，需确认 CATIA 接受草图作为输入。
- [ ] 走向参考是直线或直边时直接取其方向，不再向它投影（任务 51 中“投影到走向参考失败”）。
- [ ] 任务 51 中后盖接合面积只有所选面面积和的约 19%（77560 / 399909 mm²，与任务 40/43/44 相同）：需确认所选面是否包含厚曲面两侧的面，或接合只保留了其中一部分。
- [ ] 曲面布圆的内部边界（设计师 12-23）：用曲面上的封闭曲线分割曲面挖孔，保留与原外边界相连的一侧（离外边界距离 > 0.01 mm 时翻转）。需确认 R30 / R34 的分割能用封闭曲线挖孔，以及哪一侧被保留。
- [ ] 曲面布圆（任务 57）：曲面重心投影不到曲面上时，改用重心在曲面边界上的最近点和该处曲面法线（`AddLineNormal`），需确认边界点处的法线能建出来，且布圆结果与原来一致。
- [ ] **引导线两侧的面先量距离找，量不出时才按边的名称取**（12-28，只用替身对象测过；12-27 曾改为名称优先）：按名称取面后，SP6 任务 4 和 SP3 任务 87 都得到不合理的宽度（157.5 / 246.8、1217 / 1814 mm），改动前 SP3 正常；按名称取到的面是否就是边两侧的面，没有确认。现在恢复 SP3 验证过的做法：量引导线到面的距离；SP6 量不出选中的边时改用引导线上的点；都量不出才按名称取。需确认 SP6 上用点能找到正确的面。
- [ ] **加厚参考点先更新再测距**（12-28，只用替身对象测过）：SP3 上 `GetMinimumDistance failed` 的原因已由 run.log 查明：`ThickSurfaceToward` 新建的参考点 `Text_Thick_Toward` 没有更新就去量曲面到它的距离。现在建点后立即更新（`ThickSurfaceSideOf`、`OrientToward` 同改；catia-mcp 建点时已更新）。另外 `MeasureInPart` 量不出时更新元素再量、再交换方向量，仍失败写明是哪两个元素；加厚实体整体量不出时逐面量。需确认“后盖文字检具设计-9.0”按钮 3 能加厚并做完凹槽，日志没有“第一次量不出”。
- [ ] **面的宽度：先用 2 × 面积 / 周长，分不出时用面积 / 该面所邻引导线的长度**（12-28，只用替身对象测过）：只用引导线长度时（12-27 的改法），SP3 上任务 87 同样 11 段引导线由成功（12-28 00:22，旧函数库）变为报错“1217 / 1814 mm”。日志写出每个面的面积、周长、沿引导线长度和两种宽度。需确认 SP3 上任务 87 恢复成功；SP6 上零件 014 的 11 段都能分出翻边。
- [ ] **翻边向外多取一层**（12-29，只用替身对象测过）：`FlangeSides` / `FlangeSupport` 和 catia_flange_sides / catia_flange_support 在引导线旁的窄面之外再取一层相邻的面。需在 SP3 上用零件 014（原来能做）和 019（窄面约 1.4～1.7 mm）确认：`Text_Support_Outer1..` 是想要的翻边面；与窄面能接合；014 的支撑曲面位置不变；外侧面比引导线长、切点落在外侧面上时，平行曲线能把翻边切成两部分。
- [ ] **先判断方向再加厚**（12-28，任务 87，只用替身对象测过；代替 12-26 的“先建好再对调厚度”）：接合曲面按自身方向加厚 15 mm 更新失败，方向没有核对，程序却继续。现在同一个加厚特征先给 0.1 mm，量它到参考点的距离定下哪一侧，再设成要求的厚度；做不出来时报错停止，特征停用保留。需确认：接合曲面试加厚 0.1 mm 能更新；朝文字一侧 15 mm 能做出来；`TopOffset` / `BotOffset` 可在更新失败前后改写。用方向向量指定（`direction` + `point`、`Kbe.ThickSurfaceToward`）时也一样：沿法线在给定方向一侧 1 mm 处建隐藏参考点，再试 0.1 mm。旧版“先加厚再对调”在 V5R34 SP3 上对 Multiple Extract.1 朝文字 15 mm、反向 5 mm 均成功（12-28 设计助手日志）。
- [ ] **凸台 / 凹槽朝向**（12-28，任务 87，只用替身对象测过）：`SketchPlane` 直接读 `GetAbsoluteAxisData` 在 R34 上得到全 0，误报“在平面上，判断不了方向”。已改用 `SketchAxis`（任务 66 的读法）。需确认草图 2、圆草图、草图 3 的凹槽方向正确。
- [ ] 同一个对话框第二次运行前撤销 / 删除过 `KBE_Geo` 时，重新按名称查找或新建，不再用到设计师的几何图形集（任务 3 曾用到 `Open_body.13`）。

## 5. 模型

- [ ] 运行 `kbe-local check`（或使用相同配置），确认对话、JSON 结构化输出、平台模拟的工具调用三项都通过。MaaS 不支持 guided decoding 和 function calling，档案使用 `maas`。
- [ ] Embedding 模型的维度与 `KBE_EMBED_DIM` 一致。Rerank 接口的格式为 `POST /rerank {model, query, documents}`。
- [ ] 用 `pipeline/eval/run_eval.py` 跑 3 到 5 个真实需求，记录通过率、修复轮数和 token 消耗，作为基线。
