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

### 2.1 设计助手

```text
后盖上有一组字母实体，做一个包含全部字母的最小外轮廓框，投影到后盖上。

1. 用 catia_get_selection 读我已选的对象：按选择顺序，第 1 个是后盖外板曲面，第 2 个是后盖上沿 Y 向的参考曲线，其余是字母实体。
   字母和后盖不在同一个零件里时，先告诉我，按我的确认用 catia_copy_to_component 复制过来。
2. 先只读：catia_letters_extent(solids=字母, panel=后盖, reference=参考曲线)，把框的尺寸 size_mm 和各方向范围报给我，等我确认。
3. 确认后：catia_projected_frame(solids=字母, panel=后盖, reference=参考曲线, margin=[0], name=[Logo], geo_set=[LogoFrame])，
   得到 4 条曲线 Logo_U1 / Logo_U2 / Logo_V1 / Logo_V2。
4. 按我的要求平移某条边，例如“左边向外 5 mm”：catia_gsd_translate(element=Logo_V1, direction=Logo_U, distance=-5)。
   方向用框自己的轴线 Logo_U / Logo_V，不要用整车坐标轴。
5. catia_screenshot 截图给我看。
```

### 2.2 KBE 需求（流水线）

```text
检具字母外轮廓框工具（C#）。

输入（参数对话框）：
- 后盖外板曲面：PickField；
- 参考曲线（后盖上沿 Y 向的曲线）：PickField；
- 字母实体：MultiPickField（在 CATIA 中 Ctrl 选中全部字母实体后点“选择…”，或光标停在该框时直接在 CATIA 中选）；
- 外扩余量（mm，默认 0）、四条边各自的平移量（mm，默认 0；正值向框外）、名称前缀（默认 Logo）。

处理：
1. Kbe.LettersExtent 读出框的中心、方向和范围，在结果项显示框的尺寸（u × v）。
2. Kbe.ProjectedFrame 生成投影到后盖上的 4 条曲线（U1 / U2 沿参考曲线方向，V1 / V2 垂直于它），放在几何集 LogoFrame。
3. 平移量不为 0 的边，用 Kbe.Translate 沿框自己的轴线（名称前缀_U / 名称前缀_V）平移到框外侧。

输出：框的尺寸、4 条曲线名称。字母和后盖不在同一零件时提示先复制过来，不修改模型。
```

---

## 3. 用到的新工具 / 函数

| 功能 | catia-mcp（建模 / 查询） | KBE 函数（建模 / 查询） |
| --- | --- | --- |
| 曲面整体曲率（判断翻边） | `catia_surface_curvature`（只读） | `Kbe.SurfaceCurvature` / `Kbe.MostCurved` |
| 选中（单个或 Ctrl 多选）后点选择 / 光标在文本框时直接带入 | `catia_get_selection`（按选择顺序） | `Kbe.PickField`（单个）、`Kbe.MultiPickField` + `Kbe.ArgList`（多个） |
| 按坐标轴截断，保留指定一侧（不指定按重心） | `catia_cut_by_axis` / `catia_extent_along_axis` | `Kbe.CutByAxis` / `Kbe.ExtentAlongAxis` |
| 曲面上沿外轮廓布圆（圆心点 → 检查 → 一个草图） | `catia_circles_on_surface` / `catia_circle_centres` | `Kbe.CirclesOnSurface` / `Kbe.CircleCentres` |
| 拉伸一侧“直到元素” | `catia_gsd_extrude(up_to1, up_to2)` | `Kbe.ExtrudeUpTo` |
