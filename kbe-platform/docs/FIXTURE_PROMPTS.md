# 检具测试提示词（设计助手 / KBE 流水线）

两个场景：自动化翻边、字母实体在曲面上的外轮廓框。每个场景给两段：

- **设计助手**：在“设计助手”里直接发，AI 调用 catia-mcp 一步步做；
- **KBE 需求**：作为流水线的需求描述，生成 C# 工具（用 Kbe 函数库）。

方括号 `[...]` 里的数值按实际改。工具和函数都只用模拟器验证过，真机待测（见 `M0_POC.md`）。

---

## 1. 自动化翻边（翻边曲面支撑）

名称约定（代替单个字母，程序和对话里都用这些名称）：

| 原写法 | 名称 | 含义 |
| --- | --- | --- |
| g | 引导线 guide | 设计师选的外板与翻边的交线：一条，或首尾相连的几条 |
| g1 | 引导线副本 Flange_Guide | 提取出的曲线（几条时提取后接合），后面都用它 |
| k | 外板 Flange_Panel | 引导线一侧、宽的面（沿引导线可能有多个，提取后接合） |
| s | 翻边 Flange_Flange | 引导线另一侧、窄的面（整段圆弧；多个时提取后接合） |
| P | 中点 MidPoint | GuideCopy 的中点 |
| T | 法线 PanelNormal | 过 MidPoint 垂直于 Panel 的直线，后面的拉伸方向 |
| tp | 截面 SectionPlane | 过 MidPoint 垂直于 GuideCopy 的平面 |
| r | 反射线 ReflectLine | Flange 上相对 PanelNormal 方向 90° 的反射线 |
| tt | 切点 TangentPoint | ReflectLine 与 SectionPlane 的交点 |
| ps | 切点线 TangentCurve | Flange 上经过 TangentPoint、与 GuideCopy 平行的曲线 |
| ex1 | 外板延伸面 PanelExt | Panel 沿 GuideCopy 外插延伸 |
| et1 | 支撑面 SupportFace | TangentCurve 沿 PanelNormal 双向拉伸，靠 PanelExt 一侧直到 PanelExt |
| comb | 合并面 SupportSurface | Panel + 剪过的 PanelExt + SupportFace 接合 |
| — | 支撑实体 SupportSolid | SupportSurface 加厚 |

### 1.1 设计助手

```text
做翻边的曲面支撑，按下面步骤一步一步做，每步做完告诉我结果再继续；任何一步失败先停下来说明原因，不要自己换做法。
所有新元素放在几何集 FlangeSupport 中，构造元素（中点、法线、截面、反射线、切点）做完后隐藏，不删除。
任何一步结果里有 catia_dialogs（CATIA 弹出的报错框），把内容原样告诉我。

1. 用 catia_get_selection 读我选的引导线 guide（外板与翻边的交线；可能是首尾相连的几条，按选择顺序全部读出）。
2. catia_flange_sides(guides=[全部引导线]) 一次得到：引导线副本 Flange_Guide、外板 Flange_Panel、翻边 Flange_Flange
   （每侧沿引导线有多个面时已提取并接合；两侧按面宽度区分，窄的是翻边，只测量、不建点或法线）。
   把 panel_faces / flange_faces 及宽度、panel_boundary 报给我。不要自己沿外板轮廓取点或建法线。
   它报错要求调整引导线时（某处不是两个面、两侧都像外板或都像翻边、几段引导线不相连），把原因原样告诉我，停下来等我调整。
   下面 GuideCopy = Flange_Guide，Panel = Flange_Panel，Flange = Flange_Flange。
   只想看两侧有哪些面、不建任何元素时用 catia_edge_faces(edges=[全部引导线])。
3. catia_gsd_point_on_curve(curve=GuideCopy, value=0.5) → MidPoint；
   catia_gsd_line_normal(surface=Panel, point=MidPoint, length=20, length_back=20) → PanelNormal；
   catia_gsd_plane_normal(curve=GuideCopy, point=MidPoint) → SectionPlane。
4. catia_gsd_reflect_line(support=Flange, direction=PanelNormal, angle=90) → ReflectLine；
   catia_gsd_intersection(ReflectLine, SectionPlane) → TangentPoint。反射线失败时改用 catia_tangent_point（带极值备用）并告诉我。
5. catia_gsd_parallel_curve(curve=GuideCopy, support=Flange, through_point=TangentPoint) → TangentCurve，
   报告它到 TangentPoint 的偏差。
6. catia_gsd_extrapolate(boundary=panel_boundary 中的边, element=Panel, length=20) → PanelExt（延伸 20 mm）。
   panel_boundary 不止一条时先试 boundary=GuideCopy；不被接受就停下来告诉我。
7. catia_gsd_extrude(profile=TangentCurve, direction=PanelNormal, length1=15, length2=15) → SupportFaceRaw；
   catia_gsd_split(element=SupportFaceRaw, cutting=PanelExt, keep_touching=TangentCurve) → SupportFace
   （去掉越过 PanelExt 的部分；把结果里的 flipped 报给我）。
8. catia_gsd_split(element=PanelExt, cutting=SupportFace, keep_touching=Flange_Guide) → PanelExtTrimmed
   （只留引导线与支撑面之间的部分；把 flipped、touching_mm 报给我）。
   某一步方向或保留侧不对时，用 catia_gsd_edit(target=该元素, flip=true) 在原元素上翻转，不要删除重建。
9. catia_gsd_join(elements=[Panel, PanelExtTrimmed, SupportFace]) → SupportSurface，catia_gsd_inspect 确认是一个连通曲面。
10. catia_thick_surface(surface=SupportSurface, thickness=10, direction=[1,0,0], axes="vehicle", point=MidPoint) → SupportSolid
   （朝整车坐标系 X+ 加厚；把结果里的 axes、reversed 报给我）。
11. catia_set_visibility 隐藏构造元素；catia_screenshot 截图给我看。
```

### 1.2 KBE 需求（流水线）

```text
检具翻边曲面支撑工具（C#）。

输入（参数对话框）：
- 引导线：MultiPickField（外板与翻边的交线，一条或首尾相连的几条；在 CATIA 中选中或 Ctrl 多选后点“选择…”）；
- 外板延伸长度（mm，默认 20）、支撑面长度（mm，默认 15）、厚度（mm，默认 10）；
- 加厚方向：ChoiceField（整车坐标系 X+ / X- / Y+ / Y- / Z+ / Z-，默认 X+）；
- 结果名称（默认 Flange_Support）。

处理（按知识库配方“检具翻边曲面支撑”）：
1. Kbe.FlangeSides 由引导线得到 GuideCopy、外板 Panel、翻边 Flange（每侧多个面已接合），两侧各面的宽度输出到结果项；
   它报错（要求调整引导线、引导线不相连）时把原因显示给设计师并停止，设计师调整后可重试。
2. 中点 MidPoint、外板法线 PanelNormal、截面 SectionPlane；Kbe.ReflectLine（方向取 PanelNormal，90°）与 SectionPlane 求交得切点 TangentPoint
   （反射线失败时改用 Kbe.TangentPoint）。
3. Kbe.ParallelCurveThrough 得切点线 TangentCurve；偏差 > 0.01 mm 时提示。
4. Kbe.Extrapolate 把 Panel 延伸得 PanelExt：边界用 FlangeSides 结果的 PanelBoundary（只有 1 条时）；多条时用 GuideCopy，失败则提示。
5. Kbe.Extrude 沿 PanelNormal 双向拉伸 TangentCurve（两侧都按“支撑面长度”）得 SupportFaceRaw；
   Kbe.SplitKeeping(SupportFaceRaw, PanelExt, TangentCurve) 去掉越过 PanelExt 的部分，得 SupportFace。
6. Kbe.SplitKeeping(PanelExt, SupportFace, GuideCopy) 只留引导线与支撑面之间的部分，得 PanelExtTrimmed（留反了自动翻转）。
7. Kbe.Join 接合 Panel、PanelExtTrimmed、SupportFace 得 SupportSurface；Kbe.VehicleDirection 把“加厚方向”从整车坐标系换算到零件坐标系，
   再 Kbe.ThickSurfaceToward 加厚（点用 MidPoint）。
8. 构造元素用 Kbe.SetVisible 隐藏，不删除；新元素都放在几何集 FlangeSupport 中。

输出：翻边 / 外板的宽度、切点线偏差、结果曲面和实体名称。任何一步失败时提示是哪一步、原因，不修改已有元素。
```

### 1.3 操作配方（代码库）

配方放在代码库中：[`flange_support.md`](../../stacks/catia/stack/src/kbe_stack_catia/assets/knowledge/recipe/flange_support.md)。平台启动时和每分钟检查一次，自动同步进知识库（类型“操作配方”，来源“代码库”），
网页上只能查看、启用 / 停用，修改请改这个文件并提交，服务器拉代码后自动生效。

### 1.4 与上一版的区别

- 引导线可以是首尾相连的几条；新的 `catia_flange_sides` / `Kbe.FlangeSides` 一步得到引导线副本、外板、翻边（每侧多个面时提取后接合），引导线不合适时提示设计师调整；
- 切点按设计师的手工做法逐步做（法线、截面、反射线、交点），法线 PanelNormal 同时作为拉伸方向；
- 剪的是外板延伸面 PanelExt（越过支撑面的部分），不是支撑面；
- 外板延伸的边界用外板在引导线处的边（`panel_boundary` / `PanelBoundary`）；
- 增加加厚：`catia_thick_surface(direction, axes="vehicle", point)` / `Kbe.VehicleDirection` + `Kbe.ThickSurfaceToward`，默认整车 X+。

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
3. 确认后：catia_frame_sketch(solids=字母, panel=后盖, reference=参考曲线, margin=0, offset=15, name="Logo")，
   一次得到同一平面（过字母中心、垂直于后盖法向）上的两个草图：草图 1 Logo_Sketch1 是框本身，
   草图 2 Logo_Sketch2 是框四边各向外扩 15 mm。我要别的外扩距离时改 offset。这一步只调用一次；已经建好就不要再建。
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
- 草图 2 外扩距离（mm，默认 15；0 表示只建草图 1）、名称前缀（默认 Logo）。

处理：
1. Kbe.LettersExtent 读出框的中心、方向和范围，在结果项显示框的尺寸（u × v）。
2. Kbe.FrameSketch（marginMm = 0）在主几何体中、同一草图平面上建草图 1“名称前缀_Sketch1”（框本身的闭合矩形）和
   草图 2“名称前缀_Sketch2”（草图 1 四边各外扩指定距离）。框线在平面上，不投影到后盖。
3. 构造元素保留并隐藏，不删除。

输出：框的尺寸、草图 1 和草图 2 的名称。字母和后盖不在同一零件时提示先复制过来，不修改模型。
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
| 结果是投影到后盖上的框线，设计师要的是平面上的框线（草图 1）和外扩 15 mm 的草图 2 | 配方以投影曲线为主 | `catia_frame_sketch` / `Kbe.FrameSketch` 一次建草图 1、草图 2（offset 默认 15，同一草图平面）；配方和提示词改为默认只建草图 |

---

## 3. 用到的新工具 / 函数

| 功能 | catia-mcp（建模 / 查询） | KBE 函数（建模 / 查询） |
| --- | --- | --- |
| 曲面整体曲率（判断翻边） | `catia_surface_curvature`（只读） | `Kbe.SurfaceCurvature` / `Kbe.MostCurved` |
| 选中（单个或 Ctrl 多选）后点选择 / 光标在文本框时直接带入 | `catia_get_selection`（按选择顺序） | `Kbe.PickField`（单个）、`Kbe.MultiPickField` + `Kbe.ArgList`（多个） |
| 按坐标轴截断，保留指定一侧（不指定按重心） | `catia_cut_by_axis` / `catia_extent_along_axis` | `Kbe.CutByAxis` / `Kbe.ExtentAlongAxis` |
| 曲面上沿外轮廓布圆（圆心点 → 检查 → 一个草图） | `catia_circles_on_surface` / `catia_circle_centres` | `Kbe.CirclesOnSurface` / `Kbe.CircleCentres` |
| 拉伸一侧“直到元素” | `catia_gsd_extrude(up_to1, up_to2)` | `Kbe.ExtrudeUpTo` |
| 字母外轮廓框：草图 1 + 外扩草图 2 / 投影曲线 | `catia_projected_frame` / `catia_frame_sketch`；查询 `catia_letters_extent` | `Kbe.ProjectedFrame` / `Kbe.FrameSketch`；查询 `Kbe.LettersExtent` |
| 过程数据隐藏（不删除） | `catia_set_visibility` | `Kbe.SetVisible` |
| 引导线两侧的面（多段引导线，每侧多个面） | `catia_edge_faces`（只读） | `Kbe.EdgeFaces` |
| 翻边支撑输入：引导线副本、外板、翻边（每侧接合）、外板沿引导线的边 | `catia_flange_sides`；查询 `catia_edge_faces` / `catia_surface_curvature` | `Kbe.FlangeSides`；查询 `Kbe.EdgeFaces` / `Kbe.SurfaceCurvature` |
| 曲面加厚，按整车坐标系方向（默认 X+） | `catia_thick_surface(direction, axes, point)`；查询 `catia_measure_body` | `Kbe.VehicleDirection` + `Kbe.ThickSurfaceToward`；查询 `Kbe.GetMassProps` |
