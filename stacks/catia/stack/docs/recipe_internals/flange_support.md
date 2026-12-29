# 翻边支撑：函数内部的步骤

给开发者看的资料，不进知识库和提示词：使用时一次调用函数 / 工具即可（见配方 `flange_support.md`），这里用来排查函数内部哪一步出错。改了函数的做法要同时改这里。

0. 首选一次完成：catia_flange_support(guides=[全部引导线], length=外插延伸长度, name, cut_z_point=Z 向截断点, cut_y_point=Y 向截断点) / Kbe.FlangeSupport(part, body, geoSet, guides, 外插延伸长度, 0.5, name, Z 向截断点, Y 向截断点) 按下面 2～10 步做完（含截断）并返回各步结果（截断点没有时传 null）；只有它报错、需要逐步排查时才按 1～11 步手工调用
1. 读取输入：catia_get_selection / Kbe.MultiPickField → 引导线 guides（一条或首尾相连的几条）；外插延伸长度（mm，用户给定）；结果名称 name（默认 Flange_Support）；可选的 Z 向截断点、Y 向截断点（用户在 CATIA 中选的点，PickField）
2. 引导线副本、外板、翻边：catia_flange_sides(guides, name="Flange") / Kbe.FlangeSides(guides, "Flange") → Flange_Guide（几条时接合）、外板 Flange_Panel（A）、翻边 Flange_Flange（B）；每侧沿引导线的多个面提取后接合，两侧按面宽区分，只测量、不建点或法线。翻边再向外多取一层：引导线旁的窄面接合成 name_Strip，在它的每条边（不含经过引导线两端的边）中点处找还没用到的面，提取为 name_Outer1..，与 name_Strip 接合成 Flange_Flange；找不到或接合失败时写警告，只用窄面
2a. 截断（只在给了截断点时做）：Z 向截断点 → 经过它、垂直于 Z 轴的平面 CP（catia_gsd_plane_equation(0,0,1,点的 Z) / Kbe.AddPlaneEquation(part, cons, 0, 0, 1, 点的 Z)），用 CP 截断引导线（保留引导线中点一侧，SplitKeeping 的 touching 用引导线中点）得到新引导线，再用 CP 截断翻边曲面 B（保留与新引导线相接的一侧，touching 用新引导线的中点）得到新的 B（即 F0）。Y 向截断点同理（平面垂直于 Y 轴，0,1,0,点的 Y）。两个都给时先 Z 后 Y：Y 在 Z 截断后的引导线和翻边曲面上截。截断平面 name_CPZ / name_CPY 是输出（放在结果几何集、不隐藏；Kbe 结果的 CutPlanes、catia-mcp 结果的 cuts），下一步文字框线截断后盖曲面时也要用它。后面 3～10 步全部用截断后的引导线和 B
3. 中点、截面、法线：catia_gsd_point_on_curve / Kbe.AddPointOnCurve(Flange_Guide, 0.5) → MidPoint（P）；catia_gsd_plane_normal / Kbe.AddPlaneNormal(Flange_Guide, MidPoint) → SectionPlane（PL）；catia_gsd_line_normal / Kbe.AddLineNormal(Flange_Panel, MidPoint) → PanelNormal（L）
4. 反射线：catia_gsd_reflect_line / Kbe.ReflectLine(Flange_Flange, PanelNormal 方向, 90°) → ReflectLine（R）
5. 交点：catia_gsd_intersection / Kbe.Intersect(ReflectLine, SectionPlane) → TangentPoint（X）；反射线建不出来或求交失败时，先只用 name_Strip 再试一次，仍不行才沿用 catia_tangent_point / Kbe.TangentPoint 的极值备用，并给 warning
6. 平行曲线：catia_gsd_parallel_curve(curve=Flange_Guide, support=Flange_Flange, through_point=TangentPoint) / Kbe.ParallelCurveThrough(Flange_Guide, Flange_Flange, TangentPoint) → name_Pra；报告到 X 的偏差（> 0.01 mm 时提示）
7. 切 B：catia_gsd_split(element=Flange_Flange, cutting=name_Pra, keep_touching=Flange_Panel) / Kbe.SplitKeeping(Flange_Flange, name_Pra, Flange_Panel) → name_C（只保留与 A 相连的一侧；把 flipped、touching_mm 报出；两侧都不与 A 相接时停止）
8. 找 C 在 Pra 上的边：列出 C 的边 catia_list_edges(scope=name_C) / Kbe.Edges(part, C 对象)（Kbe.Edges 要传切出的曲面对象，不能只传名称字符串），取与 name_Pra 距离约为 0、且不与 A 相接的边（两端从引导线到 Pra 的短边与 A 相接，不要）。翻边由几个面接合时每个面一条，几条都要。这些边用于确认切口存在，以及外插的第 2、3 种退回做法
9. 延长：沿 Pra 的整条切口一次外插，边界直接用平行曲线 name_Pra：catia_gsd_extrapolate(boundary=name_Pra, element=name_C, length=外插延伸长度) / Kbe.Extrapolate(part, geoSet, name_Pra, name_C, 外插延伸长度) → name_D。不要逐段外插（翻边由多个面组成时切口有很多段边，短的一段常常更新失败）；Pra 不被接受时，先把这些边接合成一条曲线再外插
10. 接合：catia_gsd_join(elements=[name_D, name_C]) / Kbe.Join(part, geoSet, [...]) → name（结果直接用调用时给的名称）；检查为一个连通曲面。A（Flange_Panel）不参与接合
11. 过程数据（A、B、引导线副本、点、截面、法线、反射线、切点 name_X、Pra、C、D 等，在 nameConstruction 中）保留并隐藏，不删除；结果 name 和截断平面保持可见
