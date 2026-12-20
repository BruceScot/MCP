# 检具测试提示词（设计助手 / KBE 流水线）

两个场景：自动化翻边、字母实体在曲面上的外轮廓框。每个场景给两段：

- **设计助手**：在“设计助手”里直接发，AI 调用 catia-mcp 一步步做；
- **KBE 需求**：作为流水线的需求描述，生成 C# 工具（用 Kbe 函数库）。

方括号 `[...]` 里的数值按实际改。工具和函数都只用模拟器验证过，真机待测（见 `M0_POC.md`）。

---

## 1. 自动化翻边

### 1.1 设计助手

```text
做一个翻边的随形支撑面，按下面步骤一步一步做，每步做完告诉我结果再继续；任何一步失败先停下来说明原因，不要自己换做法。

输入：
1. 用 catia_get_selection 读我已选的对象（我会先选引导线，即后盖外板与翻边的交线；如果我同时选了两个曲面，按选择顺序读）。
   如果只选了引导线：引导线是某个曲面的边时，用 catia_adjacent_faces / catia_gsd_extract 找出引导线两侧的两个曲面；
   找不到就请我再选两个曲面。
   两个曲面如果是实体上的面（face#N、Selection_RSur:(Face:...)），先用 catia_gsd_extract(propagation="none") 各自提取成曲面，
   后面所有步骤都用提取出的曲面（实体上的面不能直接做边界、延伸、分割，CATIA 会弹出 “Selected element(s) not allowed for this operation”）。
   任何一步的结果里如果有 catia_dialogs（CATIA 弹出的报错框），把内容原样告诉我。

步骤：
2. 判断哪边是翻边：catia_surface_curvature(surfaces=[两个曲面])。最小半径小的（most_curved）是翻边曲面 B，另一个是外板曲面 A。
   把两个曲面各自的 min_radius_mm、median_radius_mm 报给我；如果两个都是 panel 或都是 flange，停下来问我。
3. 外板延伸：catia_gsd_extrapolate(boundary=引导线所在的 A 的边, element=A, length=[20]) 沿引导线把 A 延伸 [20] mm。
4. 翻边上的切线：catia_tangent_curve(guide=引导线, surface_a=A, surface_b=B, method="parallel")，
   即翻边上“垂直于 A 的直线与 B 相切”的那条线；把 check 结果（各位置到真实切点的距离）报给我，超过 0.01 mm 就停下来。
5. 拉伸：在引导线中点用 catia_gsd_line_normal 做 A 的法线作为方向，catia_gsd_extrude(profile=切线, direction=法线)，
   双向拉伸：朝向延伸面的一侧用 up_to（直到元素）= 第 3 步的延伸面，另一侧长度 [15] mm。
6. 剪掉多余部分：延伸面与拉伸面相交后，把拉伸面越过延伸面的部分剪掉
   （catia_gsd_split(element=拉伸面, cutting=延伸面)，保留切线所在的一侧；用 catia_measure_distance 检查切线到保留部分的距离为 0，
   不为 0 说明留反了，改用 keep_other_side=true 重做）。如果延伸面也越过交线多出来，用 catia_gsd_trim(延伸面, 拉伸面) 互剪，并告诉我。
7. 接合：catia_gsd_join(elements=[A, 延伸面, 剪过的拉伸面])，命名 [Flange_Support]。用 catia_gsd_inspect 确认接合成功（是一个连通曲面）。
8. catia_screenshot 截图给我看结果。

所有新元素放在几何集 [FlangeSupport] 中。
```

### 1.2 KBE 需求（流水线）

```text
检具翻边随形支撑面工具（C#）。

输入（参数对话框）：
- 引导线：PickField（外板与翻边的交线）；
- 两侧曲面：MultiPickField（在 CATIA 中 Ctrl 选中引导线两侧的两个曲面后点“选择…”，或光标停在该框时直接在 CATIA 中选）；
- 延伸长度（mm，默认 20）、拉伸另一侧长度（mm，默认 15）、结果名称（默认 Flange_Support）。

处理：
1. Kbe.MostCurved 判断两个曲面中哪个是翻边曲面 B（最小半径小），另一个为外板曲面 A；用 Kbe.SurfaceCurvature 把两个曲面的
   最小半径输出到结果项。两者无法区分（都 < 50 mm 或都 > 50 mm）时提示并停止。
2. Kbe.Extrapolate 沿引导线把 A 延伸“延伸长度”。
3. Kbe.TangentCurveParallel 在 B 上求“垂直于 A、与 B 相切”的切线；Kbe.TangentDeviation 检查两端，> 0.01 mm 时提示。
4. 在引导线中点取 A 的法向，Kbe.ExtrudeUpTo 双向拉伸切线：朝延伸面一侧直到延伸面，另一侧按“拉伸另一侧长度”。
5. 延伸面与拉伸面相交后，用 Kbe.Split 把拉伸面越过延伸面的部分剪掉，保留切线所在一侧（Kbe.MeasureInPart 检查切线到保留部分距离为 0，
   不为 0 则反向重做）。
6. Kbe.Join 接合 A、延伸面、剪过的拉伸面，命名为“结果名称”，放在几何集 FlangeSupport 中。

输出：翻边 / 外板的最小半径、切线校验距离、结果曲面名称。任何一步失败时提示是哪一步、原因，不修改已有元素。
```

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
