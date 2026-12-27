# 文字实体最小外框：函数内部的步骤

给开发者看的资料，不进知识库和提示词：使用时一次调用函数 / 工具即可（见配方 `lettering_frame.md`），这里用来排查函数内部哪一步出错。改了函数的做法要同时改这里。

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
