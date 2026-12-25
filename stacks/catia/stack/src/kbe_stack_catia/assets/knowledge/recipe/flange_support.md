配方：翻边支撑（切点 + 切边 + 外插 + 接合）
标题：翻边支撑
适用：CATIA V5 零件；后盖外板与翻边（整段圆弧，圆角无法与翻边分开）相接，设计师选二者的交线作为引导线（一条或首尾相连的几条）；做后续支撑用的曲面
输入：
- 引导线 G0｜曲线，一段或首尾相连的几段（实体上的边也可以）｜必选｜外板与翻边的交线；原样传入，不要先接合
- 外插延伸长度｜数值 mm｜必选｜从切线位置向外延伸的长度
- Z 向截断点｜点｜可选｜给了才按经过该点、垂直于 Z 轴的平面截断引导线和翻边
- Y 向截断点｜点｜可选｜同上，垂直于 Y 轴；两个都给时先 Z 后 Y
- 名称前缀 name｜文字｜可选，默认 Flange_Support
输出：
- 支撑曲面 r.Result（R1，给了截断点时为截断后的 R2）｜一个曲面｜只在翻边处的一条窄带（翻边切线外插 + 切出的翻边），不含外板；不要用于投影文字框、布圆
- 截断平面 r.CutPlanes｜平面列表（先 Z 后 Y，只含给了截断点的方向；可见）｜给后续步骤截断后盖曲面用；没有截断点时为空
- 截断后的引导线 r.Guide、翻边 r.Flange｜曲线、曲面｜需要沿同一段引导线继续做时使用
- 保留侧参考点 r.KeepPoint（name_Keep）｜点（截断后引导线的中点；只在有截断时）｜后续用同样的截断平面截断别的曲面（如后盖）时，保留与它相接的一侧，即与翻边支撑相同的一侧：Kbe.CutLikeSupport(part, geoSet, 曲面, r, 名称) / catia-mcp 结果的 keep_point
调用链：
1. 读取输入：Kbe.MultiPickField("Guides", "引导线（一段或首尾相连的几段）")；Kbe.Field 外插延伸长度 lengthMm（mm，用户给定）、结果名称 name（默认 Flange_Support）；可选 Kbe.PickField("CutZ", "Z 向截断点", "AnyObject")、Kbe.PickField("CutY", "Y 向截断点", "AnyObject")（截断方向和截断点都给了才截）
2. 一次调用完成：var r = Kbe.FlangeSupport(part, body, geoSet, guides, lengthMm, 0.5, name, cutZ 或 null, cutY 或 null)。函数内部完成识别外板 / 翻边、截断、切点、平行曲线、切翻边、外插、接合（步骤见末尾“原理”）；设计师选的几段引导线原样传入，不要先自己接合
3. 读回检查（只用下面这些返回字段，不要猜别的字段名；元素的名称用 Convert.ToString(元素.Name)）：
   - r.Result：结果曲面（名称 name），Kbe.InspectShape(part, r.Result) 确认建出来
   - r.TangentMethod：切点做法，"reflect_line"（反射线与截面的交点）或 "extremum"（备用：截线极值点）；需求不允许备用时，"extremum" 即判为失败并报告
   - r.DeviationMm：平行曲线 Pra 到切点的偏差（mm），> 0.01 时提示
   - r.CheckMm：引导线两端处真实切点到 Pra 的距离（2 个数，做不出为 NaN），写进日志
   - r.ExtrapolateBoundary：外插边界，"parallel"（平行曲线一次外插，正常情况）、"joined"（接合的边）或 "edges"（逐段外插后接合）
   - r.Warnings：函数给出的提示文字列表，逐条写进日志
   - 其他字段：r.Sides（.Panel 外板、.Flange 翻边、.PanelWidths / .FlangeWidths 面宽）、r.Guide / r.Flange（截断后的引导线和翻边）、r.CutPlanes（截断平面）、r.TangentPoint、r.Parallel（name_Pra）、r.Trimmed（C，name_C）、r.Edges（C 在 Pra 上的边，引用对象，没有名称）、r.Extensions（D，name_D）
   - 过程数据在几何集 nameConstruction（没有下划线，如 FB0Construction）中，函数已隐藏；程序不要自己去隐藏或显示过程元素（按猜的名称找会找不到）
4. 输出：结果曲面 name、截断平面 r.CutPlanes（name_CPZ / name_CPY，可见；下一步文字框线截断后盖曲面要用）
5. FlangeSupport 报错时：程序停止并把错误信息原样报告给设计师（错误信息里有出错的步骤和已保留的元素），不要在程序里改成逐步调用末尾“原理”中的函数
要点：
- 设计师选了几段引导线时，先接合成一条（FlangeSides 的 name_Guide），后面全部用这一条：只在它的中点做一组截面（一个点、一个法平面、一条法线、一条反射线、一个交点），只做一条平行曲线。不要逐段处理，也不要沿引导线做很多点或截面（多截面法 catia_tangent_curve(method="sections") 只作备用）。
- 把设计师选的几段边原样传给 FlangeSupport / FlangeSides（它自己接合，按每段取点找两侧面）；不要先自己接合成一条再传一条进去。要截断引导线时，截断后的曲线也可以传，函数会把它拆回各段边或沿全长加密取点。
- 截断只截引导线和翻边曲面 B，外板 A 不截；截断要在 FlangeSides 识别两侧之后、做截面之前；截断方向 + 截断点都给了才截，只给一个不截。截断平面与引导线不相交时报错，提示截断点不在引导线范围内。
- 由引导线找 A/B 必须用 FlangeSides；某处不是两侧各一个面、两面宽度分不开、引导线不相连时，提示设计师调整引导线，不猜。
- P 保持在引导线中点（0.5）；反射线在 B（翻边）上做；X 是 R 与 PL 的交点；Pra 是引导线在 B 上经过 X 的平行曲线。
- C 只保留与 A 相接的一侧；切割方向不对时用 SplitKeeping 的自动翻转，不删除重建。
- 外插的边界直接用平行曲线 Pra，一次外插（正常情况就是这样）。函数按顺序自动退回：Pra 不被接受 → 把 C 在 Pra 上的边接合成一条再外插 → 最后才逐段外插后接合；用了哪种见 r.ExtrapolateBoundary。C 在 Pra 上一条边也找不到时（切点可能在翻边圆弧的端部），停下来告诉设计师。
- D 是从 C 在 Pra 的边界向外插延伸得到的曲面；结果只由 D、C 接合，A 不参与接合（C 仍按与 A 相连的一侧切出）。不要调用旧的支撑面拉伸步骤（SupportFace / SupportSurface / 加厚）。
- 过程数据保留并隐藏，不删除；结果名称和中间对象的名称按上面的 name 前缀。
原理（函数内部的步骤，供设计助手 / catia-mcp 逐步排查用；生成程序时不要逐步调用这些函数）：
0. 首选一次完成：catia_flange_support(guides=[全部引导线], length=外插延伸长度, name, cut_z_point=Z 向截断点, cut_y_point=Y 向截断点) / Kbe.FlangeSupport(part, body, geoSet, guides, 外插延伸长度, 0.5, name, Z 向截断点, Y 向截断点) 按下面 2～10 步做完（含截断）并返回各步结果（截断点没有时传 null）；只有它报错、需要逐步排查时才按 1～11 步手工调用
1. 读取输入：catia_get_selection / Kbe.MultiPickField → 引导线 guides（一条或首尾相连的几条）；外插延伸长度（mm，用户给定）；结果名称 name（默认 Flange_Support）；可选的 Z 向截断点、Y 向截断点（用户在 CATIA 中选的点，PickField）
2. 引导线副本、外板、翻边：catia_flange_sides(guides, name="Flange") / Kbe.FlangeSides(guides, "Flange") → Flange_Guide（几条时接合）、外板 Flange_Panel（A）、翻边 Flange_Flange（B）；每侧沿引导线的多个面提取后接合，两侧按面宽区分，只测量、不建点或法线
2a. 截断（只在给了截断点时做）：Z 向截断点 → 经过它、垂直于 Z 轴的平面 CP（catia_gsd_plane_equation(0,0,1,点的 Z) / Kbe.AddPlaneEquation(part, cons, 0, 0, 1, 点的 Z)），用 CP 截断引导线（保留引导线中点一侧，SplitKeeping 的 touching 用引导线中点）得到新引导线，再用 CP 截断翻边曲面 B（保留与新引导线相接的一侧，touching 用新引导线的中点）得到新的 B（即 F0）。Y 向截断点同理（平面垂直于 Y 轴，0,1,0,点的 Y）。两个都给时先 Z 后 Y：Y 在 Z 截断后的引导线和翻边曲面上截。截断平面 name_CPZ / name_CPY 是输出（放在结果几何集、不隐藏；Kbe 结果的 CutPlanes、catia-mcp 结果的 cuts），下一步文字框线截断后盖曲面时也要用它。后面 3～10 步全部用截断后的引导线和 B
3. 中点、截面、法线：catia_gsd_point_on_curve / Kbe.AddPointOnCurve(Flange_Guide, 0.5) → MidPoint（P）；catia_gsd_plane_normal / Kbe.AddPlaneNormal(Flange_Guide, MidPoint) → SectionPlane（PL）；catia_gsd_line_normal / Kbe.AddLineNormal(Flange_Panel, MidPoint) → PanelNormal（L）
4. 反射线：catia_gsd_reflect_line / Kbe.ReflectLine(Flange_Flange, PanelNormal 方向, 90°) → ReflectLine（R）
5. 交点：catia_gsd_intersection / Kbe.Intersect(ReflectLine, SectionPlane) → TangentPoint（X）；反射线建不出来或求交失败时，沿用 catia_tangent_point / Kbe.TangentPoint 的极值备用，并给 warning
6. 平行曲线：catia_gsd_parallel_curve(curve=Flange_Guide, support=Flange_Flange, through_point=TangentPoint) / Kbe.ParallelCurveThrough(Flange_Guide, Flange_Flange, TangentPoint) → name_Pra；报告到 X 的偏差（> 0.01 mm 时提示）
7. 切 B：catia_gsd_split(element=Flange_Flange, cutting=name_Pra, keep_touching=Flange_Panel) / Kbe.SplitKeeping(Flange_Flange, name_Pra, Flange_Panel) → name_C（只保留与 A 相连的一侧；把 flipped、touching_mm 报出；两侧都不与 A 相接时停止）
8. 找 C 在 Pra 上的边：列出 C 的边 catia_list_edges(scope=name_C) / Kbe.Edges(part, C 对象)（Kbe.Edges 要传切出的曲面对象，不能只传名称字符串），取与 name_Pra 距离约为 0、且不与 A 相接的边（两端从引导线到 Pra 的短边与 A 相接，不要）。翻边由几个面接合时每个面一条，几条都要。这些边用于确认切口存在，以及外插的第 2、3 种退回做法
9. 延长：沿 Pra 的整条切口一次外插，边界直接用平行曲线 name_Pra：catia_gsd_extrapolate(boundary=name_Pra, element=name_C, length=外插延伸长度) / Kbe.Extrapolate(part, geoSet, name_Pra, name_C, 外插延伸长度) → name_D。不要逐段外插（翻边由多个面组成时切口有很多段边，短的一段常常更新失败）；Pra 不被接受时，先把这些边接合成一条曲线再外插
10. 接合：catia_gsd_join(elements=[name_D, name_C]) / Kbe.Join(part, geoSet, [...]) → name（结果直接用调用时给的名称）；检查为一个连通曲面。A（Flange_Panel）不参与接合
11. 过程数据（A、B、引导线副本、点、截面、法线、反射线、切点 name_X、Pra、C、D 等，在 nameConstruction 中）保留并隐藏，不删除；结果 name 和截断平面保持可见
