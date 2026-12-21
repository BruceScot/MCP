# CATIA 模块卡片（内置初稿）

每个模块一张卡片：能做什么、工作台与许可证、从哪个对象进入、核心接口、KBE 函数库、核对工具、常见的坑。
平台首次启动时导入知识库（类型“模块卡片”），之后在知识库中编辑，这个文件不再覆盖。
标“待现场确认”的内容来自文档或参考项目，没有在 R34 上实测。

## document｜基础对象与文档（INFITF）
能做什么：连接 CATIA，新建、打开、保存、关闭、导出文档，用户选择，窗口视角和截图。
入口：`CATIA`（Application）→ `Documents`、`ActiveDocument`、`ActiveWindow.ActiveViewer`；文档的 `Selection`。
核心接口：Application、Documents、Document、Selection、SelectedElement、Window、Viewer、SystemService。
KBE 函数库：`Kbe.ActiveDocument` `Kbe.OpenDocument` `Kbe.NewPart` `Kbe.NewProduct` `Kbe.Save` `Kbe.SaveAs` `Kbe.CloseDocument` `Kbe.Export` `Kbe.SetView` `Kbe.FitAll` `Kbe.CaptureImage`。
核对工具：`catia_list_documents` `catia_status` `catia_get_selection`。
常见的坑：
- 另存为、关闭时的提示框会卡住程序：函数库先关掉 `DisplayFileAlerts` 再恢复。
- 截图只能存 JPG / BMP / TIFF。
- 零件号与已打开文档重复时，新建会失败。

## product｜装配设计（ProductStructureTypeLib）
能做什么：组件的插入、新建、定位（平移、旋转）、装配约束，遍历装配结构。
入口：装配文档的 `Product` → `Products`；约束 `Product.Connections("CATIAConstraints")`。
核心接口：Product、Products、Position（`GetComponents` / `SetComponents`，12 个数）、Constraints、Constraint。
KBE 函数库：`Kbe.ActiveProduct` `Kbe.AddComponent` `Kbe.AddNewPart` `Kbe.GetPosition` `Kbe.SetPosition` `Kbe.Rotated` `Kbe.TranslateComponent` `Kbe.FixComponent` `Kbe.AddConstraint` `Kbe.ListComponents` `Kbe.ListConstraints`；跨零件复制（检具设计取产品曲面）`Kbe.CopyToComponent`（catia-mcp：`catia_copy_to_component`）。
核对工具：`catia_list_components` `catia_list_constraints` `catia_measure_component`。
常见的坑：
- 位置矩阵是按引用填写的数组，直接用后期绑定读出来是 0：用函数库或 catia-mcp 的读法。
- 引用名格式 `根产品/实例名/!元素名`，元素名是零件里的名称（不带几何集路径）。
- 约束类型枚举：固定 0、偏移 1、相合 2、角度 6（参考项目实测），面接触 20 待现场确认。

## part｜零件设计（MECMOD、PARTITF）
能做什么：几何体、基于草图的特征（凸台、凹槽、旋转体、孔）、修饰特征（圆角、倒角、抽壳、拔模、加厚）、阵列、镜像、布尔运算、分割。
入口：零件文档的 `Part` → `ShapeFactory`、`Bodies`、`MainBody`、`InWorkObject`。
核心接口：Part、Body、Shapes、ShapeFactory、Pad、Pocket、Shaft、Hole、ConstRadEdgeFillet、Chamfer、Limit。
KBE 函数库：`Kbe.NewBody` `Kbe.SetInWork` `Kbe.Pad` `Kbe.Pocket` `Kbe.Shaft` `Kbe.Groove` `Kbe.Hole` `Kbe.Fillet` `Kbe.Chamfer` `Kbe.Shell` `Kbe.Draft` `Kbe.Thickness` `Kbe.RectPattern` `Kbe.CircPattern` `Kbe.UserPattern` `Kbe.Mirror` `Kbe.SplitSolid` `Kbe.Boolean` `Kbe.Edges` `Kbe.Faces` `Kbe.AdjacentFaces` `Kbe.AdjacentFacesToward` `Kbe.Highlight` `Kbe.SewSurface` `Kbe.FaceFillet` `Kbe.ListFeatures` `Kbe.DeleteObject` `Kbe.Update`。
核对工具：`catia_get_tree` `catia_measure_body` `catia_list_edges` `catia_list_faces` `catia_bounding_box`。
常见的坑：
- 建完特征必须 `Update`，失败时函数库会列出更新失败的特征。
- 圆角、倒角、抽壳要的是边 / 面的 Reference：用 `Kbe.Edges` / `Kbe.Faces` 取，不要拼 BRep 名称。
- 特征建在 `InWorkObject` 之后：先设好工作对象。

## sketch｜草图（Sketcher）
能做什么：在平面上画直线、矩形、圆、圆弧、点、样条，加几何和尺寸约束。
入口：`Body.Sketches.Add(平面引用)` → `OpenEdition()` 得到 Factory2D，画完 `CloseEdition()`。
核心接口：Sketches、Sketch、Factory2D、GeometricElements、Constraints、Line2D、Circle2D、Point2D。
KBE 函数库：`Kbe.SketchBegin` `Kbe.SketchLine` `Kbe.SketchRectangle` `Kbe.SketchCenteredRectangle` `Kbe.SketchCircle` `Kbe.SketchArc` `Kbe.SketchPoint` `Kbe.SketchSpline` `Kbe.SketchConstraint` `Kbe.SketchEnd`。
核对工具：`catia_sketch_info`。
常见的坑：
- 必须先 `OpenEdition` 再画，画完 `CloseEdition` 并更新零件，否则凸台读不到轮廓。
- 坐标是草图的 H / V 方向，单位 mm；圆弧角度是弧度（函数库收度）。
- 草图约束类型枚举是按顺序推断的，待现场确认。

## gsd｜创成式外形（线框与曲面，HybridShapeTypeLib）
能做什么：点、线、面、圆、样条、折线、螺旋线、平行曲线、连接曲线、圆角曲线、组合 / 反射线，拉伸 / 旋转 / 扫掠（显式、直线扫掠：参考曲面成角 / 相切曲面）/ 多截面 / 填充 / 桥接 / 球面 / 圆柱面，接合、愈合、平滑、边界、提取、分割、修剪、曲面圆角 / 倒圆角、对称、平移、旋转、缩放、仿射、定位变换、外插延伸、反转方向、最近，投影、相交；Automation 没有的命令（自适应扫掠等）用 PowerCopy / UDF 模板实例化（catia_instantiate_template）。检具包边支撑：catia_tangent_curve（平行曲线 / 多截面两种方法求“垂直于 A、与包边 B 相切”的切点线，结果带校验距离），再 catia_gsd_sweep_line(切点线, A, 90°) 出支撑面；检具字母框：catia_projected_frame / Kbe.ProjectedFrame（包含所有字母实体的最小框，在字母中心处后盖切平面内、沿后盖上的参考曲线方向，沿法向投影到后盖得 4 条曲线 U1/U2/V1/V2；轴线 Frame_U / Frame_V 作平移方向），查询 catia_letters_extent / Kbe.LettersExtent；按顺序选面用 catia_pick_in_order / Kbe.PickInOrder（已选的按顺序读：catia_get_selection / Kbe.SelectedNames；对话框里选择统一为“在 CATIA 中选中一个或 Ctrl 多选后点选择…，或光标停在文本框时直接带入”：单个 Kbe.PickField，多个 Kbe.MultiPickField + Kbe.ArgList）。检具其它：判断翻边 catia_surface_curvature / Kbe.SurfaceCurvature、Kbe.MostCurved（曲面整体曲率，翻边半径小）；按坐标轴截断 catia_cut_by_axis / Kbe.CutByAxis（保留用户指定的一侧，不指定时保留重心所在一侧，查询 catia_extent_along_axis / Kbe.ExtentAlongAxis）；曲面上布圆 catia_circles_on_surface / Kbe.CirclesOnSurface（沿外轮廓生成圆心点并检查到边界（含孔）和圆与圆的距离，再在垂直于给定方向的平面上用一个草图画所有圆，查询 catia_circle_centres / Kbe.CircleCentres）；每个圆心单独一个草图用 catia_circle_sketches / Kbe.CircleSketches（每个草图平面过圆心、垂直于方向，支持 replace 重建）；拉伸一侧“直到元素”：catia_gsd_extrude(up_to1/up_to2) / Kbe.ExtrudeUpTo。
入口：`Part.HybridShapeFactory`；结果放进几何图形集 `HybridBody.AppendHybridShape`。
核心接口：HybridShapeFactory、HybridBody、HybridShapes、HybridShapePointCoord、HybridShapeLinePtPt、HybridShapePlaneOffset、HybridShapeExtrude、HybridShapeDirection。
KBE 函数库：`Kbe.GetOrCreateGeoSet` `Kbe.FindElement` `Kbe.AddPoint` `Kbe.AddLine` `Kbe.AddLinePtDir` `Kbe.AddPlaneOffset` `Kbe.AddPlaneNormal` `Kbe.AddPlane3Points` `Kbe.AddCircle` `Kbe.AddSpline` `Kbe.Extrude` `Kbe.Revolve` `Kbe.AddSweep` `Kbe.SweepLineNormal` `Kbe.SweepLineTangent` `Kbe.SweepLineSolution` `Kbe.InstantiateTemplate` `Kbe.TangentPoint` `Kbe.TangentCurveParallel` `Kbe.TangentCurveSections` `Kbe.TangentDeviation` `Kbe.ProjectedFrame` `Kbe.LettersExtent` `Kbe.SurfaceCurvature` `Kbe.MostCurved` `Kbe.CutByAxis` `Kbe.ExtentAlongAxis` `Kbe.CirclesOnSurface` `Kbe.CircleCentres` `Kbe.CircleSketches` `Kbe.ExtrudeUpTo` `Kbe.AddLoft` `Kbe.Fill` `Kbe.Blend` `Kbe.OffsetSurface` `Kbe.Join` `Kbe.Split` `Kbe.Trim` `Kbe.Symmetry` `Kbe.Project` `Kbe.Intersect`；其余工具条命令 `Kbe.AddPointOnPlane` `Kbe.AddPointBetween` `Kbe.AddLineAngle` `Kbe.AddLineNormal` `Kbe.AddPolyline` `Kbe.AddPlaneTangent` `Kbe.Combine` `Kbe.ParallelCurve` `Kbe.Corner` `Kbe.ConnectCurve` `Kbe.AddHelix` `Kbe.AddSphere` `Kbe.AddCylinder` `Kbe.Healing` `Kbe.Boundary` `Kbe.Extract` `Kbe.ShapeFillet` `Kbe.EdgeFilletSurface` `Kbe.Scaling` `Kbe.Affinity` `Kbe.AxisToAxis` `Kbe.Extrapolate` `Kbe.Near` 等；查询 `Kbe.InspectShape` `Kbe.ListGeoSetElements` `Kbe.GetPointCoords` `Kbe.GetLength` `Kbe.GetArea` `Kbe.GetPlaneNormal` `Kbe.GetLineDirection` `Kbe.GetCurveEnds`；曲面变实体 `Kbe.ThickSurface` `Kbe.CloseSurface`（零件设计）。
核对工具：`catia_gsd_inspect`（读回类型、定义参数、输入元素、几何量）`catia_list_points` `catia_measure` `catia_get_tree`。
常见的坑：
- 建完元素用查询函数核对（`Kbe.InspectShape` 看参数，`Kbe.GetPointCoords` / `GetLength` / `GetPlaneNormal` 看几何），不要只凭没报错就认为对了。
- 新建的元素要 `AppendHybridShape` 放进几何图形集，再更新。
- 运动副、测量要用的直线 / 平面应是独立的线框元素，不要用草图里的线。
- 分割、修剪保留哪一侧要看结果再定，不对就取反。

## spa｜空间分析（测量、干涉、距离，SPATypeLib）
能做什么：测距离、角度、长度、面积、体积、重心、惯量；干涉 / 接触 / 间隙检查；保留在产品中的距离对象（3D 中显示）。
工作台与许可证：DMU Space Analysis（干涉、距离对象需要 SPA 许可证）。
入口：`Document.GetWorkbench("SPAWorkbench")` → `GetMeasurable(引用)`；干涉 `Product.GetTechnologicalObject("Clashes")`，距离 `("Distances")`，分组 `("Groups")`。
核心接口：SPAWorkbench、Measurable、Clashes、Clash、Conflicts、Distances、Distance、Groups、Inertias。
KBE 函数库：`Kbe.MinDistance` `Kbe.SaveDistance` `Kbe.CheckInterference` `Kbe.SaveInterference` `Kbe.MeasureBetween` `Kbe.MeasureInPart` `Kbe.GetMassProps` `Kbe.BoundingBox` `Kbe.RemoveKbeObjects`。
核对工具：`catia_measure_components` `catia_check_interference` `catia_list_clashes` `catia_list_distances` `catia_measure_component`。
常见的坑：
- 整个组件测距离会把基准面、轴线算进去，结果总是 0：测主几何体（函数库已处理）。
- 测量前组件要激活形状（`ActivateDefaultShape`），否则读到 0。
- `Volume` / `Area` 是国际单位（m³ / m²），重心是 mm。
- 每步留下的干涉 / 距离对象要命名，重算前用 `Kbe.RemoveKbeObjects` 清掉上次的。

## kin｜DMU 运动机构（KinTypeLib）
能做什么：建机构、固定件、旋转副 / 移动副，加角度 / 长度命令，按命令值驱动零件运动。
工作台与许可证：DMU Kinematics（需要 KIN 许可证）。
入口：`Product.GetTechnologicalObject("Mechanisms").Add()`；`Mechanism.AddJoint`、`AddCommand`、`PutCommandValues` + `Update`。
核心接口：Mechanisms、Mechanism、Joints、Joint、Commands、Command。
KBE 函数库：`Kbe.AddMechanism` `Kbe.AddRevoluteJoint` `Kbe.AddPrismaticJoint` `Kbe.DriveAngle` `Kbe.DriveLength` `Kbe.DriveCommands` `Kbe.ListJoints`。
核对工具：`catia_list_mechanisms` `catia_kin_create_mechanism` `catia_kin_add_joint` `catia_kin_drive` `catia_rotation_sweep`。
常见的坑：
- 旋转副要两个零件各一条直线（共线）和一个平面（与轴垂直并重合）；平面不能为空，也不能包含转轴。
- 移动副的平面要包含运动方向。
- 连接元素必须是三维线框元素，草图里的线会失败。
- `AddCommand` 的写法以现场测试宏结果为准（参考项目：类型名在前）；角度单位是度，长度 mm，按绝对值驱动。

## knowledge｜知识工程（参数、公式、规则、设计表，KnowledgewareTypeLib）
能做什么：新建和修改参数（长度、角度、实数、整数、字符串、布尔），公式，规则 / 检查，设计表（表格驱动多种配置）。
入口：`Part.Parameters`、`Part.Relations`（装配用 `Product.Parameters` / `Relations`）。
核心接口：Parameters、Parameter、RealParam、Length、IntParam、StrParam、BoolParam、Relations、Formula、Rule、Check、DesignTable。
KBE 函数库：`Kbe.FindParam` `Kbe.GetParam` `Kbe.SetLength` `Kbe.SetAngle` `Kbe.SetReal` `Kbe.SetInteger` `Kbe.SetString` `Kbe.SetBoolean` `Kbe.SetParamText` `Kbe.AddFormula` `Kbe.ListRelations` `Kbe.DeleteRelation` `Kbe.AddDesignTable` `Kbe.SetDesignTableRow`。
核对工具：`catia_list_parameters` `catia_list_relations`。
常见的坑：
- 参数全名带路径（`Part1\PartBody\Pad.1\FirstLimit\Length`），按名称找要比较结尾。
- 带单位的值用 `ValuateFromString("25mm")`；`Value` 写的是内部单位。
- 改参数后要更新；更新失败时恢复原值。

## drafting｜工程图（DraftingInterfaces）
能做什么：新建工程图，主视图、投影视图、剖视图、局部放大图，尺寸，文字，表格（标题栏、明细表）。
入口：`Documents.Add("Drawing")` → `Sheets.ActiveSheet.Views`；视图的 `GenerativeBehavior` 关联 3D 文档。
核心接口：DrawingDocument、DrawingSheet、DrawingViews、DrawingView、DrawingViewGenerativeBehavior、DrawingDimensions、DrawingTexts、DrawingTables。
KBE 函数库：`Kbe.NewDrawing` `Kbe.AddView` `Kbe.AddProjectionView` `Kbe.AddSectionView` `Kbe.AddDetailView` `Kbe.GenerateDimensions` `Kbe.ListDimensions` `Kbe.AddDimension` `Kbe.AddText` `Kbe.AddTable` `Kbe.UpdateDrawing`。
核对工具：`catia_drawing_list_dimensions` `catia_drawing_list_view_geometry`；逐步出图工具 `catia_new_drawing` 等。
常见的坑：
- 视图建好要 `GenerativeBehavior.Update()` 才有投影。
- 生成的投影几何不能直接标尺寸；`AddDimension` 只能标手工画的 2D 元素，自动尺寸用 `GenerateDimensions`。
- 投影方向、剖视参数的枚举待现场确认；背景视图名在中文界面可能不同。
