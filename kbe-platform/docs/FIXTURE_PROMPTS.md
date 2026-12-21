# 检具测试提示词（设计助手 / KBE 流水线）

两个场景：自动化翻边、字母实体在曲面上的外轮廓框。每个场景给两段：

- **设计助手**：在“设计助手”里直接发，AI 调用 catia-mcp 一步步做；
- **KBE 需求**：作为流水线的需求描述，生成 C# 工具（用 Kbe 函数库）。

方括号 `[...]` 里的数值按实际改。工具和函数都只用模拟器验证过，真机待测（见 `M0_POC.md`）。

---

## 1. 自动化翻边（翻边曲面支撑）

名称约定（代替单个字母，程序和对话里都用这些名称）：

| 代号 | 名称 | 含义 |
| --- | --- | --- |
| G | 引导线 Flange_Guide | 设计师选的外板与翻边的交线，一条或首尾相连的几条；FlangeSides 提取、接合后的副本 |
| A | 外板 Flange_Panel | 引导线一侧、宽的面（沿引导线可能有多个，提取后接合） |
| B | 翻边 Flange_Flange | 引导线另一侧、窄的面（整段圆弧；多个时提取后接合） |
| P | 中点 MidPoint | G 的中点 |
| L | 法线 PanelNormal | 过 MidPoint 垂直于 A 的直线 |
| PL | 截面 SectionPlane | 过 MidPoint 垂直于 G 的平面 |
| R | 反射线 ReflectLine | B 上沿 L 的方向、90° 的反射线 |
| X | 交点 TangentPoint | R 与 PL 的交点 |
| Pra | 平行曲线 name_Pra | G 在 B 上经过 X 的平行曲线 |
| C | 切出的曲面 name_C | 用 Pra 切 B，只保留与 A 相连的一侧 |
| — | 边界边 boundaryEdge | C 在 Pra 处的边界边，用 Pra 的中点选出 |
| D | 外插曲面 name_D | 用 Extrapolate 沿 boundaryEdge 把 C 延长用户指定的距离 |
| — | 结果曲面 name_Result | 把 D、C 接合后的曲面（A 不参与接合） |

其中 `name` 是结果名称前缀，默认 `Flange_Support`；A、B、G 的名称由 FlangeSides 的 `name="Flange"` 得到。

### 1.1 设计助手

```text
做翻边支撑曲面，按下面步骤一步一步做，每步做完告诉我结果再继续；任何一步失败先停下来说明原因，不要自己换做法。
所有新元素放在几何集 FlangeSupport 中，构造元素（引导线副本、A/B、中点、法线、截面、反射线、交点、切出的面和边界边）做完后隐藏，不删除。
任何一步结果里有 catia_dialogs（CATIA 弹出的报错框），把内容原样告诉我。

1. 用 catia_get_selection 读我选的引导线 G（A 与 B 的交线；可能是首尾相连的几条，按选择顺序全部读出）。
2. catia_flange_sides(guides=[全部引导线]) 一次得到：Flange_Guide（G 副本）、外板 Flange_Panel（A）、翻边 Flange_Flange（B）。
   两侧按面宽度区分，窄的是翻边，只测量、不建点或法线。报错要求调整引导线时，把原因告诉我并停下。
   后面用 G=Flange_Guide、A=Flange_Panel、B=Flange_Flange。
3. catia_gsd_point_on_curve(curve=G, value=0.5) → MidPoint（P）；
   catia_gsd_line_normal(surface=A, point=MidPoint, length=20, length_back=20) → PanelNormal（L）；
   catia_gsd_plane_normal(curve=G, point=MidPoint) → SectionPlane（PL）。
4. catia_gsd_reflect_line(support=B, direction=PanelNormal, angle=90) → ReflectLine（R）；
   catia_gsd_intersection(ReflectLine, SectionPlane) → TangentPoint（X）。
   反射线失败时改用 catia_tangent_point（带极值备用）并告诉我。
5. catia_gsd_parallel_curve(curve=G, support=B, through_point=TangentPoint) → Flange_Support_Pra，
   报告它到 X 的偏差。
6. catia_gsd_split(element=B, cutting=Flange_Support_Pra, keep_touching=A) → Flange_Support_C，
   只保留与 A 相连的一侧；把 flipped、touching_mm 报给我。
7. 找 C 在 Pra 上的边界边：catia_gsd_point_on_curve(curve=Flange_Support_Pra, value=0.5) → Flange_Support_PraMid；
   catia_list_edges(scope=Flange_Support_C)，取经过 Flange_Support_PraMid 的那条边（用 catia_measure_distance 检查距离约为 0），
   把它的 edge token 作为 boundaryEdge。CATIA 的 Extrapolate 需要 C 的边界边，不能直接把 Pra 曲线传进去。
8. catia_gsd_extrapolate(boundary=<boundaryEdge 的 edge token>, element=Flange_Support_C, length=外插长度) → Flange_Support_D。
   外插长度用我指定的值；如果没给，先问我。
9. catia_gsd_join(elements=[Flange_Support_D, Flange_Support_C]) → Flange_Support_Result，
   用 catia_gsd_inspect 确认是一个连通曲面。A（Flange_Panel）不参与接合。
10. 隐藏构造元素（包括 Flange_Guide、Flange_Panel、Flange_Flange、MidPoint、SectionPlane、PanelNormal、ReflectLine、TangentPoint、Flange_Support_Pra、Flange_Support_PraMid、Flange_Support_C、Flange_Support_D），
    保留 Flange_Support_Result 可见；catia_screenshot 截图给我看。
```

### 1.2 KBE 需求（流水线）

```text
检具翻边曲面支撑工具（C#）。

输入（参数对话框）：
- 引导线：MultiPickField（外板与翻边的交线，一条或首尾相连的几条）；
- 外插延伸长度（mm，必填，> 0）；
- 结果名称前缀（默认 Flange_Support；下文用 name 表示此前缀）。

处理（按知识库配方“检具翻边曲面支撑”）：
1. Kbe.FlangeSides 由引导线得到 Flange_Guide、外板 Flange_Panel（A）、翻边 Flange_Flange（B）；
   它报错（要求调整引导线、引导线不相连）时把原因显示给设计师并停止。
2. 中点 MidPoint、外板法线 PanelNormal（L）、截面 SectionPlane（PL）；
   Kbe.ReflectLine（B 上沿 L 方向、90°）与 SectionPlane 求交得 TangentPoint（X）；
   Kbe.ParallelCurveThrough 得引导线在 B 上经过 X 的平行曲线 name_Pra；偏差 > 0.01 mm 时提示。
3. Kbe.SplitKeeping(B, Pra, A) 得 name_C（用 Pra 切 B，只保留与 A 相连的一侧）；
   记下 flipped / touching_mm，两侧都不与 A 相接时报错。
4. 建 Pra 的中点 name_PraMid；用 Kbe.Edges(part, C 对象)（传 Kbe.SplitKeeping 返回的曲面对象，不要只传名称）取 C 的边，
   配合 Kbe.MeasureInPart(edge, name_PraMid) 找到经过中点的边界边 boundaryEdge；找不到或不止一条时报错，
   不要直接把 Pra 当边界传给外插。
5. Kbe.Extrapolate(part, geoSet, boundaryEdge, name_C, 外插延伸长度) 得 name_D。
6. Kbe.Join 接合 [name_D, name_C] 得 name_Result；确认是一个连通曲面。A 不参与接合。
7. Kbe.SetVisible 隐藏构造元素（P、PL、L、R、X、Pra、PraMid、C、D、A/B/G 副本等），不删除；
   保留 name_Result。新元素放在几何集 FlangeSupport 中。

输出：结果曲面 name_Result、切出的 C 和外插的 D 名称与检查结果。任何一步失败时提示是哪一步、原因，不修改已有元素。
```

### 1.3 操作配方（代码库）

配方放在代码库中：[`flange_support.md`](../../stacks/catia/stack/src/kbe_stack_catia/assets/knowledge/recipe/flange_support.md)。平台启动时和每分钟检查一次，自动同步进知识库（类型“操作配方”，来源“代码库”），
网页上只能查看、启用 / 停用，修改请改这个文件并提交，服务器拉代码后自动生效。

### 1.4 与上一版的区别

- 去掉旧的支撑面拉伸、加厚；结果改为“Pra 切 B 得 C → 沿 Pra 边界外插得 D → D、C 接合”的曲面，A 不参与接合；
- P、PL、L、R、X、Pra 的构造沿用上一版；P 仍是引导线中点；
- C 用 `SplitKeeping` 保留与 A 相连的一侧；D 用 C 在 Pra 处的边界边做 Extrapolate，外插长度由用户输入；
- Extrapolate 的边界边从 C 的边中按 Pra 中点选出；MCP 用 `catia_list_edges`，KBE 用 `Kbe.Edges` + `Kbe.MeasureInPart`，不新增函数；
- 过程数据保留并隐藏；结果曲面由 D、C 接合，A 仍用于判定 C 的保留侧但不接合。

---

## 2. 字母实体在曲面上的外轮廓框

12-20 设计助手测试基本得到想要的效果，已按测试中的问题调整（见 2.4）。提示词里的参数直接写值，不要写成 `[0]`、`[Logo]`
这样带方括号的形式：模型会照抄成数组，工具报“类型应为 number”。

### 2.1 设计助手

```text
后盖上有一组字母实体（在 Body.3 下），做一个包含全部字母的最小外轮廓框。我要的是平面上的框线草图，不是投影到后盖上的曲线。

1. 用 catia_get_selection 读我已选的对象：按选择顺序，第 1 个是后盖外板曲面，第 2 个是后盖上沿 Y 向的参考曲线，
   第 3 个起是字母实体（可以选 Body，也可以选 Body 里的特征，如 Solid.1，工具会取所在的 Body）。
   字母和后盖不在同一个零件里时，先告诉我，按我的确认用 catia_copy_to_component 复制过来。
2. 先只读：catia_letters_extent(solids=字母, panel=后盖, reference=参考曲线)，把框的尺寸 size_mm 和各方向范围报给我，等我确认。
3. 确认后：catia_frame_sketch(solids=字母, panel=后盖, reference=参考曲线, margin=0, offset=5, name="Logo")，
   一次得到同一平面（过字母中心、垂直于后盖法向）上的草图：草图 1 Logo_Sketch1 是框本身，
   草图 2 Logo_Sketch2 是框四边各向外扩 5 mm。我要别的外扩距离时改 offset。
   如果我给了第二个外扩距离 D，同时传 offset2=D，软件在草图 2 的基础上再外扩 D 生成 Logo_Sketch3；
   没给 D 就不要传 offset2，也不要建草图 3。这一步只调用一次；已经建好就不要再建。
4. 不要调用 catia_projected_frame（那是投影到后盖上的曲线），除非我明确要投影线。
5. catia_screenshot 截图给我看。过程中的构造元素（中心点、法线、草图平面）保留并隐藏，不要删除。
```

### 2.2 KBE 需求（流水线）

```text
检具字母外轮廓框工具（C#）。

输入（参数对话框）：
- 后盖外板曲面：PickField；
- 参考曲线（后盖上沿 Y 向的曲线）：PickField；
- 字母实体：MultiPickField（在 CATIA 中 Ctrl 选中全部字母实体后点“选择…”，或光标停在该框时直接在 CATIA 中选；
  选 Body 或 Body 里的特征都可以）；
- 草图 2 外扩距离（mm，默认 5；0 表示只建草图 1）；
- 第二个外扩距离 D（mm，可选；不填或 0 时不建草图 3；填写时在草图 2 基础上再外扩 D）；
- 名称前缀（默认 Logo）。

处理：
1. Kbe.LettersExtent 读出框的中心、方向和范围，在结果项显示框的尺寸（u × v）。
2. Kbe.FrameSketch（marginMm = 0，offsetMm = 5，offset2Mm = D 或 0）在主几何体中、同一草图平面上建
   草图 1“名称前缀_Sketch1”（框本身的闭合矩形）、草图 2“名称前缀_Sketch2”（草图 1 四边各外扩指定距离）；
   如果给了第二个外扩距离 D（D > 0），再建草图 3“名称前缀_Sketch3”（草图 2 四边各再外扩 D）。框线在平面上，不投影到后盖。
3. 构造元素保留并隐藏，不删除。

输出：框的尺寸、草图 1、草图 2（以及给了 D 时的草图 3）的名称。字母和后盖不在同一零件时提示先复制过来，不修改模型。
```

### 2.3 操作配方（代码库）

配方放在代码库中：[`lettering_frame.md`](../../stacks/catia/stack/src/kbe_stack_catia/assets/knowledge/recipe/lettering_frame.md)。平台启动时和每分钟检查一次，自动同步进知识库（类型“操作配方”，来源“代码库”），
网页上只能查看、启用 / 停用，修改请改这个文件并提交，服务器拉代码后自动生效。

### 2.4 12-20 测试中的问题和调整

| 问题 | 原因 | 调整 |
| --- | --- | --- |
| 助手回复里出现 `<｜DSML｜ calls>…` 原文，需要重发同一句话 | 模型用自己的工具调用格式写了调用（名称后有多余属性、参数是 JSON），平台没识别 | 平台识别这种写法并执行 |
| `margin` 类型应为 number；`solids` 类型应为 array | 提示词写了 `margin=[0]`；模型把参数写成字符串 `"0"`、`'["Body.3"]'` | 提示词去掉方括号；平台把字符串形式的 JSON 按参数类型转换 |
| `solids=["Solid.1"]` 时投影失败 | Body 里的特征不能单独测量 / 投影 | 自动改用所在的 Body（catia-mcp 和 KBE 函数） |
| 第二次调用报 “Logo_Cog already exists” | 框已经建好，模型又调用了一次 | 先检查同名框，提示“已经建好，换一个名称”，不会建一半 |
| 框线进草图要靠模型自己算矩形坐标 | 没有对应工具 | 新增 `catia_frame_sketch` / `Kbe.FrameSketch` |
| 结果是投影到后盖上的框线，设计师要的是平面上的框线（草图 1）和外扩草图 2 | 配方以投影曲线为主 | `catia_frame_sketch` / `Kbe.FrameSketch` 一次建草图 1、草图 2（offset 默认 5，同一草图平面）；配方和提示词改为默认只建草图 |
| 需要第二个外扩距离 D 生成草图 3 | 原来只有草图 1、草图 2 | `catia_frame_sketch(..., offset2=D)` / `Kbe.FrameSketch(..., D, name)` 建草图 3（草图 2 四边再外扩 D）；不指定 D（传 0）时不建 |

---

## 3. 用到的新工具 / 函数

| 功能 | catia-mcp（建模 / 查询） | KBE 函数（建模 / 查询） |
| --- | --- | --- |
| 曲面整体曲率（判断翻边） | `catia_surface_curvature`（只读） | `Kbe.SurfaceCurvature` / `Kbe.MostCurved` |
| 选中（单个或 Ctrl 多选）后点选择 / 光标在文本框时直接带入 | `catia_get_selection`（按选择顺序） | `Kbe.PickField`（单个）、`Kbe.MultiPickField` + `Kbe.ArgList`（多个） |
| 按坐标轴截断，保留指定一侧（不指定按重心） | `catia_cut_by_axis` / `catia_extent_along_axis` | `Kbe.CutByAxis` / `Kbe.ExtentAlongAxis` |
| 曲面上沿外轮廓布圆（圆心点 → 检查 → 一个草图） | `catia_circles_on_surface` / `catia_circle_centres` | `Kbe.CirclesOnSurface` / `Kbe.CircleCentres` |
| 曲面布圆，每个圆心一个草图（平面过圆心、垂直于方向；支持 replace 重建） | `catia_circle_sketches` / `catia_circle_centres` | `Kbe.CircleSketches` / `Kbe.CircleCentres` |
| 拉伸一侧“直到元素” | `catia_gsd_extrude(up_to1, up_to2)` | `Kbe.ExtrudeUpTo` |
| 字母外轮廓框：草图 1 + 外扩草图 2 / 可选草图 3 / 投影曲线 | `catia_projected_frame` / `catia_frame_sketch`；查询 `catia_letters_extent` | `Kbe.ProjectedFrame` / `Kbe.FrameSketch`；查询 `Kbe.LettersExtent` |
| 过程数据隐藏（不删除） | `catia_set_visibility` | `Kbe.SetVisible` |
| 按 Pra 中点从 C 的边中找出外插边界边 | `catia_list_edges` + `catia_measure_distance` | `Kbe.Edges` + `Kbe.MeasureInPart` |
| 引导线两侧的面（多段引导线，每侧多个面） | `catia_edge_faces`（只读） | `Kbe.EdgeFaces` |
| 翻边支撑输入：引导线副本、外板、翻边（每侧接合）、外板沿引导线的边 | `catia_flange_sides`；查询 `catia_edge_faces` / `catia_surface_curvature` | `Kbe.FlangeSides`；查询 `Kbe.EdgeFaces` / `Kbe.SurfaceCurvature` |
| 翻边曲面支撑一次完成（几段引导线先接合，只做一组截面） | `catia_flange_support`；查询 `catia_gsd_inspect` / `catia_measure_distance` | `Kbe.FlangeSupport`；查询 `Kbe.InspectShape` / `Kbe.MeasureInPart` |
| 曲面加厚，按整车坐标系方向（默认 X+） | `catia_thick_surface(direction, axes, point)`；查询 `catia_measure_body` | `Kbe.VehicleDirection` + `Kbe.ThickSurfaceToward`；查询 `Kbe.GetMassProps` |
