配方：文字实体最小外框（平面框线草图 1 + 外扩草图 2/3，默认投影到后盖）
标题：文字实体最小外框
适用：文字（字母）实体的最小外框，如检测文字位置的检具；CATIA V5 零件（后盖外板曲面、后盖上沿字母排列方向的参考曲线、字母实体在同一零件中）；检具设计中定位字母的检测框
输入：
- 后盖曲面 panel｜曲面，可多选（实体上的面、一个曲面或多个曲面）｜必选｜先整理成一个曲面（Kbe.Join）
- 文字实体 textSolids｜实体（Body 或 Body 中的特征），可多选｜必选
- 文字法向 normal｜直线或平面｜必选｜决定草图平面朝向和投影方向；有限长的直线也可以
- 文字走向 reference｜曲线或直边｜必选｜起点、终点投影到草图平面后的连线为框的长边方向；不能与文字法向平行
- 截断平面 cutPlanes｜平面列表｜可选｜通常是上一步翻边支撑的 r.CutPlanes；给了才截断后盖曲面
- 保留侧参考点 keepPoint｜点｜可选｜上一步翻边支撑的 r.KeepPoint（截断后引导线的中点）；给了时后盖截断保留与翻边支撑相同的一侧
- 外扩距离 offset｜数值 mm｜可选，默认 5｜草图 2 相对草图 1 外扩
- 第二个外扩距离 D｜数值 mm｜可选，0 为不建草图 3｜草图 3 相对草图 2 外扩
- 名称前缀 name｜文字｜可选，默认 FrameSketch
输出：
- 后盖曲面 panel（截断后为 S2，否则 S1）｜一个曲面｜框线投影、后续布圆都用它
- 草图 1/2/3（name_Sketch1..3）｜草图，同在一个平面 name_Plane 上｜各为 4 条线的矩形
- 投影曲线 name_SketchN_Projected｜曲线（每个草图一条，在后盖曲面上）｜草图 3 的投影曲线可作为曲面分布圆的内部边界 TY0
调用链：
1. 读取输入：Kbe.MultiPickField("PanelFaces", "后盖曲面（可多选）")、Kbe.MultiPickField("TextSolids", "文字实体（可多选）")、Kbe.PickField("Normal", "垂直于文字的方向（直线或平面）", "AnyObject")、Kbe.PickField("Reference", "文字走向参考曲线", "AnyObject")；可选 Kbe.MultiPickField("CutPlanes", "截断平面（可选）")；Kbe.Field 外扩距离 offset（默认 5 mm）、第二个外扩距离 D（可选，0 为不建草图 3）、名称前缀 name（默认 FrameSketch）
2. 后盖曲面：var panel = Kbe.Join(part, geoSet, panelFaces, "Panel")（实体上的面自动逐个提取再接合；只选 1 个面时直接用它）
3. 截断（只在给了截断平面时）：接在翻边支撑后面时用 panel = Kbe.CutLikeSupport(part, geoSet, panel, r, "Panel_Cut")（保留与翻边支撑相同的一侧，设计师 12-25）；单独使用、只有截断平面时，每个截断平面 cp：panel = Kbe.SplitKeeping(part, geoSet, panel, cp, keepPoint 或文字实体, "Panel_Cut")（有 keepPoint 时用它，否则保留字母所在一侧）
4. 框线草图，一次调用：var sketches = Kbe.FrameSketch(part, constructionSet, body, textSolids, panel, reference, normal, 0, offset, D, name) → [name_Sketch1, name_Sketch2, (name_Sketch3)]，都在同一个草图平面 name_Plane 上（平面经过文字法线与后盖的交点、垂直于文字法向；长边方向为参考曲线起点、终点投影到该平面后的连线）
5. 投影到后盖（默认做，需求明确说不要时才跳过）：每个草图 sk 两步：var curve = Kbe.SketchToCurve(part, geoSet, sk, sk.Name + "_Curve")；Kbe.ProjectAlong(part, geoSet, curve, panel, normal, sk.Name + "_Projected")。CATIA 不能直接投影草图，必须先转成空间曲线
6. 读回检查：Kbe.ListSketchGeometry(sk) 每个草图是 4 条线；Kbe.InspectShape(part, 投影结果) 建出来且闭合；把框尺寸、草图名称、投影曲线名称写进日志
7. 输出：草图 1、草图 2（有 D 时加草图 3）、它们在后盖上的投影曲线（name_SketchN_Projected，可作为曲面分布圆的内部边界）
要点：
- 有垂直于文字的方向时一定先做平面（经过文字法线与后盖的交点、垂直于文字法向）再算框、再投影；草图平面不用后盖法向；草图投影到后盖曲面时沿文字法向投影。
- 文字法线和后盖求交一定用无限长直线（设计师选的方向线是有限长的，可能碰不到后盖）。
- 框的长边方向：给了文字法向时取参考曲线起点、终点在草图平面上投影的连线；没给时取参考曲线在字母中心附近的切向（参考是直线或直边时直接用它的方向）。不按整车 Y 向摆正；参考曲线不能与文字法向平行。
- 框的范围用远处平面到实体的最小距离求得，包含整个实体（不是包围盒近似）。
- 字母给 Body 里的特征（如 Solid.1）时取所在的 Body。
- 跨零件复制只在装配体（CATProduct）里才检查和做：字母和后盖不在同一零件时先 catia_copy_to_component / Kbe 的复制函数复制到目标零件；当前文档是零件（CATPart）时跳过这一步，不报警告。
- 截断平面是明确的输入（设计师选或上一步传入），不按名称去模型里找。
- 需要的结果：平面上的草图 1、草图 2（有 D 时加草图 3），以及它们在后盖上的投影曲线。
- 草图 2 的外扩距离没有指定时用 5 mm；草图 3 必须指定 D 才建（D > 0），且必须先有草图 2（offset > 0）。
- 同一个名称前缀再次运行时：旧的草图和草图平面改名为 name_Old<k>_... 并隐藏（不删除），新结果用原名称；投影曲线等其他结果也按同样方式处理。
- 过程数据（构造元素）保留并隐藏，不删除；建不出来的元素保留并停用，供设计师查看原因。
原理（函数内部的步骤，供设计助手 / catia-mcp 逐步排查用；生成程序时不要逐步调用这些函数）：
1. 读取输入：catia_get_selection / Kbe.PickField + Kbe.MultiPickField → 后盖曲面 panel（可多选）、参考曲线 reference、字母实体 solids（Body 或 Body 中的特征）、垂直于文字的方向 normal（直线、平面，可选）、截断平面 cutPlanes（可选，可多选：设计师选，或上一步翻边支撑输出的截断平面）、外扩距离 offset（默认 5 mm）和 D（可选）、名称前缀 name
1a. 后盖曲面：设计师在实体上选的多个面，先逐个提取再接合成一个曲面：Kbe.Join(part, geoSet, faces, name) / catia_gsd_join（遇到实体上的面会自动逐个提取；只选了 1 个面时不接合，直接用它）。不要把选中的面直接接合。接合后可以把面积和所选各面之和对比，只作提示：相差超过 5% 时提醒设计师检查是否漏选、重复选或有重叠，不要因为面积不等中断（测量失败时也只记日志）
1b. 截断：给了截断平面 cutPlanes 时，逐个用它截断上一步的后盖曲面，保留与翻边支撑相同的一侧（与翻边支撑的 KeepPoint 相接，Kbe.CutLikeSupport / catia_gsd_split keep_touching=keep_point；设计师 12-25）；没有翻边支撑结果时才保留字母所在一侧：Kbe.SplitKeeping(part, geoSet, 曲面, 截断平面, 字母实体或字母重心点, name) / catia_gsd_split。字母实体不与后盖相接时两侧都判不出（run.log 12-25），尽量给 KeepPoint。没给就不截断，不要按名称（name_CPZ / name_CPY）去模型里找
1c. 先做平面：给了垂直于文字的方向 normal 时，经过字母重心沿 normal 做无限长直线（TextNormalAxis；设计师选的方向线是有限长的，直接用会碰不到后盖：Kbe.AddLineInfinite / catia_gsd_line_pt_dir(infinite=true)），与后盖曲面求交点（TextNormalOnPanel，即框中心）；经过这个交点、垂直于 normal 做平面（TextFramePlane）：这就是三个草图所在的平面，不用后盖法向，平面朝向只由 normal 决定，normal 也是投影方向。下面的 LettersExtent / FrameSketch 传 normal 和 panel 参数即可，函数内部完成；交点做不出来（直线没有碰到后盖曲面）时，函数改用经过字母重心、垂直于 normal 的平面，并在日志中说明
1d. 文字走向（框的长边方向）：给了 normal 时，把参考曲线的起点、终点投影到文字框平面上（TextRunStart / TextRunEnd，保留并隐藏），两点连线就是长边方向 u，短边方向 v = normal × u。不把框中心投影到参考曲线上（参考曲线没有覆盖到字母位置时做不出来）。没给 normal 时才用后盖法向和参考曲线在中心附近的切线
2. 只读测量：catia_letters_extent(solids, panel, reference, normal) / Kbe.LettersExtent(part, geoSet, solids, panel, reference, normal) → 框中心（给了 normal 时为文字法线与后盖的交点，否则为字母重心在后盖上的投影）、平面法向 n（给了 normal 时就是 normal，否则为后盖法向）、长边方向 u、短边方向 v = n × u、四个方向的范围和框尺寸
3. 框线草图：catia_frame_sketch(solids, panel, reference, margin=0, offset=5, offset2=D, name, normal) / Kbe.FrameSketch(part, constructionSet, body, solids, panel, reference, normal, 0, offset, D, name) → 过框中心、垂直于 n 的同一平面上的闭合矩形草图：草图 1 name_Sketch1（框本身）、草图 2 name_Sketch2（四边各外扩 offset，默认 5 mm）；给了第二个外扩距离 D（> 0）时再建草图 3 name_Sketch3（在草图 2 的基础上四边各再外扩 D）；草图平面 name_Plane 放在构造几何集并隐藏。body 为 null 时建在主几何体
4. 投影到后盖（默认做，需求明确说不要投影时才跳过）。CATIA 不能直接投影草图，每个草图（1、2，有草图 3 时也做）分两步：
   4a. 先把草图转成空间曲线：Kbe.SketchToCurve(part, geoSet, 草图, 草图名_Curve) / catia_gsd_sketch_to_curve → 草图名_Curve（四个角点、四条空间直线再接合；建不出来时停止报告，不用草图的基准曲线副本 草图名_Curve_Datum：它投影后为空或只剩一段）
   4b. 再把这条空间曲线整体投影到后盖：Kbe.ProjectAlong(part, geoSet, 草图名_Curve, 后盖曲面, 草图平面 name_Plane（沿它的法向，即 normal）, 草图名_Projected) / catia_gsd_project(element=草图名_Curve, support=后盖, direction=n)；不要逐条边投影。投影结果不闭合或建不出来时保留（停用）供设计师检查，不要删除。只用这一种投影方法（不用 ProjectedFrame 的四条边投影）
5. 读回：catia_sketch_info / Kbe.ListSketchGeometry 检查每个草图是 4 条线的闭合矩形；投影结果用 InspectShape / MeasureInPart 检查是否建出来、是否闭合；输出草图名称、投影曲线名称和框尺寸
