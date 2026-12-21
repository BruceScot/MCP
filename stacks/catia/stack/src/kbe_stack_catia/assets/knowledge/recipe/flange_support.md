配方：检具翻边曲面支撑（切点 + 切边 + 外插 + 接合）
标题：检具翻边曲面支撑
适用：CATIA V5 零件；后盖外板与翻边（整段圆弧，圆角无法与翻边分开）相接，设计师选二者的交线作为引导线（一条或首尾相连的几条）；做后续支撑用的曲面
调用链：
1. 读取输入：catia_get_selection / Kbe.MultiPickField → 引导线 guides（一条或首尾相连的几条）；外插延伸长度（mm，用户给定）；结果名称前缀 name（默认 Flange_Support）
2. 引导线副本、外板、翻边：catia_flange_sides(guides, name="Flange") / Kbe.FlangeSides(guides, "Flange") → Flange_Guide（几条时接合）、外板 Flange_Panel（A）、翻边 Flange_Flange（B）；每侧沿引导线的多个面提取后接合，两侧按面宽区分，只测量、不建点或法线
3. 中点、截面、法线：catia_gsd_point_on_curve / Kbe.AddPointOnCurve(Flange_Guide, 0.5) → MidPoint（P）；catia_gsd_plane_normal / Kbe.AddPlaneNormal(Flange_Guide, MidPoint) → SectionPlane（PL）；catia_gsd_line_normal / Kbe.AddLineNormal(Flange_Panel, MidPoint) → PanelNormal（L）
4. 反射线：catia_gsd_reflect_line / Kbe.ReflectLine(Flange_Flange, PanelNormal 方向, 90°) → ReflectLine（R）
5. 交点：catia_gsd_intersection / Kbe.Intersect(ReflectLine, SectionPlane) → TangentPoint（X）；反射线建不出来或求交失败时，沿用 catia_tangent_point / Kbe.TangentPoint 的极值备用，并给 warning
6. 平行曲线：catia_gsd_parallel_curve(curve=Flange_Guide, support=Flange_Flange, through_point=TangentPoint) / Kbe.ParallelCurveThrough(Flange_Guide, Flange_Flange, TangentPoint) → name_Pra；报告到 X 的偏差（> 0.01 mm 时提示）
7. 切 B：catia_gsd_split(element=Flange_Flange, cutting=name_Pra, keep_touching=Flange_Panel) / Kbe.SplitKeeping(Flange_Flange, name_Pra, Flange_Panel) → name_C（只保留与 A 相连的一侧；把 flipped、touching_mm 报出；两侧都不与 A 相接时停止）
8. 找 C 在 Pra 上的边界边：先建 Pra 的中点 catia_gsd_point_on_curve(curve=name_Pra, value=0.5) / Kbe.AddPointOnCurve(name_Pra, 0.5) → name_PraMid；列出 C 的边 catia_list_edges(scope=name_C) / Kbe.Edges(part, C 对象)（Kbe.Edges 要传切出的曲面对象，不能只传名称字符串），取经过 name_PraMid（到该点距离约为 0）的那一条边，作为外插的边界 boundaryEdge。CATIA 的 Extrapolate 需要曲面边界边，不能直接传 Pra 曲线
9. 延长：catia_gsd_extrapolate(boundary=<boundaryEdge 的 edge token>, element=name_C, length=外插延伸长度) / Kbe.Extrapolate(part, geoSet, boundaryEdge, name_C, 外插延伸长度) → name_D
10. 接合：catia_gsd_join(elements=[name_D, name_C]) / Kbe.Join(part, geoSet, [name_D, name_C]) → name_Result；检查为一个连通曲面。A（Flange_Panel）不参与接合
11. 隐藏过程数据（A、B、G 副本、MidPoint、SectionPlane、PanelNormal、ReflectLine、TangentPoint、Pra、PraMid、C、D 等）保留并隐藏，不删除；保留 name_Result 可见
要点：
- 由引导线找 A/B 必须用 FlangeSides；某处不是两侧各一个面、两面宽度分不开、引导线不相连时，提示设计师调整引导线，不猜。
- P 保持在引导线中点（0.5）；反射线在 B（翻边）上做；X 是 R 与 PL 的交点；Pra 是引导线在 B 上经过 X 的平行曲线。
- C 只保留与 A 相接的一侧；切割方向不对时用 SplitKeeping 的自动翻转，不删除重建。
- Extrapolate 的边界必须是 C 在 Pra 处的边界边；用 Pra 中点选边。若找不到唯一符合条件的边，停下来告诉设计师，不要用 Pra 曲线直接替代。
- D 是从 C 在 Pra 的边界向外插延伸得到的曲面；结果只由 D、C 接合，A 不参与接合（C 仍按与 A 相连的一侧切出）。不要调用旧的支撑面拉伸步骤（SupportFace / SupportSurface / 加厚）。
- 过程数据保留并隐藏，不删除；结果名称和中间对象的名称按上面的 name 前缀。
