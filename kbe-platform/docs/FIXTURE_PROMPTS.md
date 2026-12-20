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
7. catia_gsd_extrude(profile=TangentCurve, direction=PanelNormal, length1=0, up_to1=PanelExt, length2=15) → SupportFace
   （靠 PanelExt 一侧直到 PanelExt，另一侧 15 mm；方向反了就交换 up_to1 / length2 两侧）。
8. catia_gsd_split(element=PanelExt, cutting=SupportFace) 剪掉 PanelExt 越过 SupportFace 的部分，保留与 Panel 相连的一侧；
   用 catia_measure_distance 检查 GuideCopy 到保留部分距离为 0，不为 0 说明留反了，用 keep_other_side=true 重做。
9. catia_gsd_join(elements=[Panel, 剪过的 PanelExt, SupportFace]) → SupportSurface，catia_gsd_inspect 确认是一个连通曲面。
10. catia_thick_surface(surface=SupportSurface, thickness=10, direction=[1,0,0], axes="vehicle", point=MidPoint) → SupportSolid
   （朝整车坐标系 X+ 加厚；把结果里的 axes、reversed 报给我）。
11. catia_set_visibility 隐藏构造元素；catia_screenshot 截图给我看。
```

### 1.2 KBE 需求（流水线）

```text
检具翻边曲面支撑工具（C#）。

输入（参数对话框）：
- 引导线：MultiPickField（外板与翻边的交线，一条或首尾相连的几条；在 CATIA 中选中或 Ctrl 多选后点“选择…”）；
- 外板延伸长度（mm，默认 20）、支撑面另一侧长度（mm，默认 15）、厚度（mm，默认 10）；
- 加厚方向：ChoiceField（整车坐标系 X+ / X- / Y+ / Y- / Z+ / Z-，默认 X+）；
- 结果名称（默认 Flange_Support）。

处理（按知识库配方“检具翻边曲面支撑”）：
1. Kbe.FlangeSides 由引导线得到 GuideCopy、外板 Panel、翻边 Flange（每侧多个面已接合），两侧各面的宽度输出到结果项；
   它报错（要求调整引导线、引导线不相连）时把原因显示给设计师并停止，设计师调整后可重试。
2. 中点 MidPoint、外板法线 PanelNormal、截面 SectionPlane；Kbe.ReflectLine（方向取 PanelNormal，90°）与 SectionPlane 求交得切点 TangentPoint
   （反射线失败时改用 Kbe.TangentPoint）。
3. Kbe.ParallelCurveThrough 得切点线 TangentCurve；偏差 > 0.01 mm 时提示。
4. Kbe.Extrapolate 把 Panel 延伸得 PanelExt：边界用 FlangeSides 结果的 PanelBoundary（只有 1 条时）；多条时用 GuideCopy，失败则提示。
5. Kbe.ExtrudeUpTo 沿 PanelNormal 双向拉伸 TangentCurve：靠 PanelExt 一侧直到 PanelExt，另一侧按“支撑面另一侧长度”，得 SupportFace。
6. Kbe.Split 用 SupportFace 剪 PanelExt，保留与 Panel 相连的一侧（Kbe.MeasureInPart 检查 GuideCopy 到保留部分距离为 0，不为 0 则反向重做）。
7. Kbe.Join 接合 Panel、剪过的 PanelExt、SupportFace 得 SupportSurface；Kbe.VehicleDirection 把“加厚方向”从整车坐标系换算到零件坐标系，
   再 Kbe.ThickSurfaceToward 加厚（点用 MidPoint）。
8. 构造元素用 Kbe.SetVisible 隐藏，不删除；新元素都放在几何集 FlangeSupport 中。

输出：翻边 / 外板的宽度、切点线偏差、结果曲面和实体名称。任何一步失败时提示是哪一步、原因，不修改已有元素。
```

### 1.3 操作配方（存入知识库）

在“知识库”中新建一条知识，类型选“操作配方”，内容如下。

```text
配方：检具翻边曲面支撑（切点线 + 拉伸 + 加厚）
标题：检具翻边曲面支撑
适用：CATIA V5 零件；后盖外板与翻边（整段圆弧，圆角无法与翻边分开）相接，设计师选二者的交线作为引导线（一条或首尾相连的几条）；做垂直于外板、与翻边相切的随形支撑
调用链：
1. 读取引导线：catia_get_selection / Kbe.MultiPickField → guides（一条或首尾相连的几条）
2. 引导线副本、外板、翻边：catia_flange_sides(guides) / Kbe.FlangeSides(guides, "Flange") → GuideCopy（几条时接合）、外板 Panel、翻边 Flange（每侧沿引导线的多个面提取后接合；每处两个面中窄的是翻边，宽度 = 2 × 面积 / 周长，外板至少宽 3 倍；只测量，不建点或法线；整个配方只在引导线中点建一个点、一条法线）、PanelBoundary（外板沿引导线的边）；只看不建：catia_edge_faces / Kbe.EdgeFaces
3. 中点和法线：catia_gsd_point_on_curve / Kbe.AddPointOnCurve(GuideCopy, 0.5) → MidPoint；catia_gsd_line_normal / Kbe.AddLineNormal(Panel, MidPoint) → PanelNormal
4. 截面：catia_gsd_plane_normal / Kbe.AddPlaneNormal(GuideCopy, MidPoint) → SectionPlane
5. 切点：catia_gsd_reflect_line / Kbe.ReflectLine(Flange, PanelNormal 方向, 90°) → ReflectLine；catia_gsd_intersection / Kbe.Intersect(ReflectLine, SectionPlane) → TangentPoint（失败时 catia_tangent_point / Kbe.TangentPoint，带极值备用）
6. 切点线：catia_gsd_parallel_curve(through_point) / Kbe.ParallelCurveThrough(GuideCopy, Flange, TangentPoint) → TangentCurve
7. 外板延伸：catia_gsd_extrapolate / Kbe.Extrapolate(PanelBoundary 中的边, Panel, 长度) → PanelExt（PanelBoundary 多条时用 GuideCopy）
8. 支撑面：catia_gsd_extrude(direction=PanelNormal, up_to1=PanelExt, length2) / Kbe.ExtrudeUpTo(TangentCurve, PanelNormal 方向, PanelExt, 0, null, 另一侧长度) → SupportFace
9. 剪外板延伸面：catia_gsd_split / Kbe.Split(PanelExt, SupportFace) → 保留与 Panel 相连的一侧
10. 接合：catia_gsd_join / Kbe.Join(Panel, 剪过的 PanelExt, SupportFace) → SupportSurface
11. 加厚：catia_thick_surface(direction, axes=vehicle, point=MidPoint) / Kbe.VehicleDirection + Kbe.ThickSurfaceToward(SupportSurface, MidPoint, 方向, 厚度) → SupportSolid（方向按整车坐标系，由设计师指定，默认 X+）
要点：
- 实体上的面、边先提取再用：直接用 BRep 做延伸、分割会弹出 “Selected element(s) not allowed for this operation”。
- 提取用 propagation=none：外板与翻边通常相切，按相切传播会把两个面提成一个。
- 两侧的面沿引导线取点找（每段 3 个点，经过点的面），不用 AdjacentFaces（会带上只在端点相碰的面）；每侧可能有多个面，提取后接合成一个。
- 每处两侧必须正好各一个面、一个像翻边一个像外板；否则（引导线不在交界上、外板与翻边分不开）提示设计师调整引导线，不猜。
- 几段引导线必须首尾相连，接合失败时提示设计师。
- 切点线用平行曲线（经过切点）：现场测试另一端到真实切点距离 0；反射线在当前截面无解时用 TangentPoint 的极值备用。
- 支撑面一侧“直到元素”选 PanelExt，所以 SupportFace 刚好止于 PanelExt；随后剪的是 PanelExt 越过交线的部分，这样 Panel、PanelExt、SupportFace 能接成一个曲面。
- 剪切后检查 GuideCopy 到保留部分距离为 0，不为 0 说明保留侧反了。
- 加厚方向是整车坐标系（装配顶层产品）的方向：零件在装配中编辑时按实例位置换算到零件坐标系；按 MidPoint 处的曲面法线判断加厚侧，与曲面自身朝向无关；方向与曲面相切时报错。
- 过程数据（中点、法线、截面、反射线、切点）保留并隐藏，不删除。
```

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
后盖上有一组字母实体（在 Body.3 下），做一个包含全部字母的最小外轮廓框。

1. 用 catia_get_selection 读我已选的对象：按选择顺序，第 1 个是后盖外板曲面，第 2 个是后盖上沿 Y 向的参考曲线，
   第 3 个起是字母实体（可以选 Body，也可以选 Body 里的特征，如 Solid.1，工具会取所在的 Body）。
   字母和后盖不在同一个零件里时，先告诉我，按我的确认用 catia_copy_to_component 复制过来。
2. 先只读：catia_letters_extent(solids=字母, panel=后盖, reference=参考曲线)，把框的尺寸 size_mm 和各方向范围报给我，等我确认。
3. 确认后：catia_projected_frame(solids=字母, panel=后盖, reference=参考曲线, margin=0, name="Logo", geo_set="LogoFrame")，
   得到投影到后盖上的 4 条曲线 Logo_U1 / Logo_U2 / Logo_V1 / Logo_V2。这一步只调用一次；已经建好就不要再建。
4. 需要草图时：catia_frame_sketch(solids=字母, panel=后盖, reference=参考曲线, margin=5, name="Logo5")，
   得到草图 Logo5_Sketch（外扩 5 mm 的闭合矩形）；再外扩 10 mm 就再调用一次 margin=10, name="Logo10"。
   要实体时用 catia_pad(sketch="Logo5_Sketch", length=5, symmetric=true)。
5. 只平移某一条边时，例如“左边向外 5 mm”：catia_gsd_translate(element="Logo_V1", direction="Logo_U", distance=-5)。
   方向用框自己的轴线 Logo_U / Logo_V，不要用整车坐标轴。
6. catia_screenshot 截图给我看。过程中的构造元素（中心点、法线、角点、草图平面）保留并隐藏，不要删除。
```

### 2.2 KBE 需求（流水线）

```text
检具字母外轮廓框工具（C#）。

输入（参数对话框）：
- 后盖外板曲面：PickField；
- 参考曲线（后盖上沿 Y 向的曲线）：PickField；
- 字母实体：MultiPickField（在 CATIA 中 Ctrl 选中全部字母实体后点“选择…”，或光标停在该框时直接在 CATIA 中选；
  选 Body 或 Body 里的特征都可以）；
- 外扩余量（mm，默认 0）、草图外扩距离（mm，默认 5；0 表示不建草图）、是否拉伸成实体（是 / 否，默认否）、
  拉伸厚度（mm，默认 5）、名称前缀（默认 Logo）。

处理：
1. Kbe.LettersExtent 读出框的中心、方向和范围，在结果项显示框的尺寸（u × v）。
2. Kbe.ProjectedFrame 生成投影到后盖上的 4 条曲线（U1 / U2 沿参考曲线方向，V1 / V2 垂直于它），放在几何集 LogoFrame。
3. 草图外扩距离不为 0 时，Kbe.FrameSketch 在主几何体中建草图“名称前缀_Sketch”（外扩后的闭合矩形）；
   选择拉伸时，用 Kbe.Pad 按拉伸厚度拉伸成实体。
4. 构造元素保留并隐藏，不删除。

输出：框的尺寸、4 条曲线名称、草图名称（和实体名称）。字母和后盖不在同一零件时提示先复制过来，不修改模型。
```

### 2.3 操作配方（存入知识库）

在“知识库”中新建一条知识，类型选“操作配方”，内容如下。配方与语言无关，C# 程序和设计助手都会参考它。

```text
配方：检具字母外轮廓框（投影曲线 + 草图）
标题：检具字母外轮廓框
适用：CATIA V5 零件（后盖外板曲面、后盖上沿字母排列方向的参考曲线、字母实体在同一零件中）；检具设计中定位字母的检测框
调用链：
1. 读取输入：catia_get_selection / Kbe.PickField + Kbe.MultiPickField → 后盖曲面 panel、参考曲线 reference、字母实体 solids（Body 或 Body 中的特征）
2. 只读测量：catia_letters_extent / Kbe.LettersExtent(solids, panel, reference) → 框中心（字母重心在后盖上的投影）、该处后盖法向 n、方向 u（参考曲线切向去掉 n 分量）、v = n × u、四个方向的范围和框尺寸
3. 投影框线：catia_projected_frame / Kbe.ProjectedFrame(solids, panel, reference, margin, name) → 切平面内的矩形四边沿 n 投影到后盖上：name_U1 / name_U2 / name_V1 / name_V2；构造元素（中心、法线、角点、轴线 name_U / name_V）放在构造几何集并隐藏
4. 框线草图：catia_frame_sketch / Kbe.FrameSketch(solids, panel, reference, margin, name) → 过框中心、垂直于 n 的平面上的闭合矩形草图 name_Sketch（每个外扩距离调用一次）
5. 拉伸（可选）：catia_pad(sketch=name_Sketch, length, symmetric=true) / Kbe.Pad(name_Sketch, 厚度) → 框板实体
6. 单边平移（可选）：catia_gsd_translate(element=name_V1, direction=name_U, distance) / Kbe.Translate(name_V1, 第 2 步的 u 或 v 分量, 距离) → 沿框自己的轴线平移
要点：
- 框方向取参考曲线在字母中心附近的切向，不按整车 Y 向摆正；参考曲线不能与后盖法向平行。
- 框的范围用远处平面到实体的最小距离求得，包含整个实体（不是包围盒近似）。
- 字母给 Body 里的特征（如 Solid.1）时取所在的 Body；字母和后盖不在同一零件时先 catia_copy_to_component 复制。
- 同一个名称前缀只建一次；外扩不同距离时换名称（Logo5、Logo10）。
- 投影曲线在曲面上，草图在切平面上：要拉伸实体用草图，要贴合后盖的线用投影曲线。
- 过程数据（构造元素）保留并隐藏，不删除。
```

### 2.4 12-20 测试中的问题和调整

| 问题 | 原因 | 调整 |
| --- | --- | --- |
| 助手回复里出现 `<｜DSML｜ calls>…` 原文，需要重发同一句话 | 模型用自己的工具调用格式写了调用（名称后有多余属性、参数是 JSON），平台没识别 | 平台识别这种写法并执行 |
| `margin` 类型应为 number；`solids` 类型应为 array | 提示词写了 `margin=[0]`；模型把参数写成字符串 `"0"`、`'["Body.3"]'` | 提示词去掉方括号；平台把字符串形式的 JSON 按参数类型转换 |
| `solids=["Solid.1"]` 时投影失败 | Body 里的特征不能单独测量 / 投影 | 自动改用所在的 Body（catia-mcp 和 KBE 函数） |
| 第二次调用报 “Logo_Cog already exists” | 框已经建好，模型又调用了一次 | 先检查同名框，提示“已经建好，换一个名称”，不会建一半 |
| 框线进草图要靠模型自己算矩形坐标 | 没有对应工具 | 新增 `catia_frame_sketch` / `Kbe.FrameSketch` |

---

## 3. 用到的新工具 / 函数

| 功能 | catia-mcp（建模 / 查询） | KBE 函数（建模 / 查询） |
| --- | --- | --- |
| 曲面整体曲率（判断翻边） | `catia_surface_curvature`（只读） | `Kbe.SurfaceCurvature` / `Kbe.MostCurved` |
| 选中（单个或 Ctrl 多选）后点选择 / 光标在文本框时直接带入 | `catia_get_selection`（按选择顺序） | `Kbe.PickField`（单个）、`Kbe.MultiPickField` + `Kbe.ArgList`（多个） |
| 按坐标轴截断，保留指定一侧（不指定按重心） | `catia_cut_by_axis` / `catia_extent_along_axis` | `Kbe.CutByAxis` / `Kbe.ExtentAlongAxis` |
| 曲面上沿外轮廓布圆（圆心点 → 检查 → 一个草图） | `catia_circles_on_surface` / `catia_circle_centres` | `Kbe.CirclesOnSurface` / `Kbe.CircleCentres` |
| 拉伸一侧“直到元素” | `catia_gsd_extrude(up_to1, up_to2)` | `Kbe.ExtrudeUpTo` |
| 字母外轮廓框：投影曲线 / 草图 | `catia_projected_frame` / `catia_frame_sketch`；查询 `catia_letters_extent` | `Kbe.ProjectedFrame` / `Kbe.FrameSketch`；查询 `Kbe.LettersExtent` |
| 过程数据隐藏（不删除） | `catia_set_visibility` | `Kbe.SetVisible` |
| 引导线两侧的面（多段引导线，每侧多个面） | `catia_edge_faces`（只读） | `Kbe.EdgeFaces` |
| 翻边支撑输入：引导线副本、外板、翻边（每侧接合）、外板沿引导线的边 | `catia_flange_sides`；查询 `catia_edge_faces` / `catia_surface_curvature` | `Kbe.FlangeSides`；查询 `Kbe.EdgeFaces` / `Kbe.SurfaceCurvature` |
| 曲面加厚，按整车坐标系方向（默认 X+） | `catia_thick_surface(direction, axes, point)`；查询 `catia_measure_body` | `Kbe.VehicleDirection` + `Kbe.ThickSurfaceToward`；查询 `Kbe.GetMassProps` |
