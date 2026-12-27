标题：曲面自动分布圆
适用：CATIA V5 零件；在曲面上沿外轮廓自动布多个圆，每个圆单独一个草图；圆心可以沿该处曲面法向向外偏离，草图平面垂直于该处曲面法向；可以避开曲面上的封闭曲线（如文字框）
不适用：要把所有圆画在同一个平面或同一个草图里
输入：
- 曲面｜曲面（多选）｜必选｜surface；圆沿它的外轮廓排
- 外侧方向｜直线/平面/方向｜可选｜direction；只确定哪一侧是“外”，不决定草图平面朝向，不需要与曲面相交；不给时用 CATIA 切平面的法向
- 偏离距离｜数值｜可选｜offset，默认 0 mm；圆心沿曲面法向向外偏离的距离，0 为在曲面上，负值向内
- 内部边界｜曲线/草图（多选）｜可选｜inner；已在曲面上的封闭曲线，不碰外边界；没有时不校验到内部边界的距离
- 圆半径｜数值｜必选｜r，mm
- 圆间距｜数值｜必选｜spacing，mm；相邻圆边到圆边的建议值
- 到边界的建议距离｜数值｜必选｜edgePreferred，mm
- 到边界的最小距离｜数值｜可选｜edgeMin，默认 1 mm；严格下限
- 间距容差｜数值｜可选｜spacingTolerance，默认 10 mm；间距允许比建议值少这么多
- 最大数量｜数值｜可选｜maxCount，0 为不限
- 名称前缀｜文字｜可选｜name，默认 Circle
输出：
- 圆草图｜草图（多选）｜可见｜name_Sketch1..N，每个只有一个半径 r 的圆；可用于凹槽等特征
- 圆心｜数值（多选）｜隐藏｜每 5 个数一组 {x, y, z, 圆到边界距离, 状态}；包括被剔除的圆心和原因，写进日志
使用说明：
- 内部边界直接传给函数，不要再投影到曲面上（任务 72）；是多段时先接合成一条，是草图时先转空间曲线
- 输入了内部边界：圆心在曲线内的剔除，到曲线的最小、建议距离同样校验。没有输入：不校验、不计算、不报告到内部曲线的距离
- 优先保持圆间距，边距可以低于建议值，但不得低于最小距离
- 返回的“圆到边界距离”已经减过半径，不要再减
- 偏离不影响圆心的排布：边距和间距按曲面上的点计算
- 调整后用同一个名称前缀重建时，旧草图改名为 name_Old<k>_... 并隐藏；下游特征仍引用旧草图，需要时由设计师改引用
- 报错时停止，把错误信息原样报告给设计师，不要在程序里改成逐步布点
调用链：
1. 读取输入
   - 程序：Kbe.MultiPickField("Surface", "曲面（可多选面）")、可选 Kbe.PickField("Direction", "外侧方向（可选）", "AnyObject")、可选 Kbe.MultiPickField("Inner", "内部边界（可选，曲面上的封闭曲线）")；其余用 Kbe.Field
   - 设计助手：catia_get_selection
2. 曲面整理成一个
   - 程序：var surface = Kbe.Join(part, Kbe.GetOrCreateGeoSet(part, name + "_Construction"), Kbe.ArgList("Surface"), name + "_Surface")
   - 设计助手：一个实体上的面用 catia_gsd_extract，一个曲面直接用，多个用 catia_gsd_join
3. 先看圆心，写进日志
   - 程序：var c = Kbe.CircleCentres(part, Kbe.GetOrCreateGeoSet(part, name + "_Construction"), surface, 2 * r, spacing, edgeMin, edgePreferred, null, null, maxCount, spacingTolerance, inner 或 null)
   - 设计助手：catia_circle_centres(surface=surface, diameter=2r, gap=spacing, edge_min=edgeMin, edge_preferred=edgePreferred, spacing_tolerance=spacingTolerance, inner_boundaries=inner)
4. 生成草图
   - 程序：var sketches = Kbe.CircleSketches(part, null, surface, r, spacing, spacingTolerance, edgeMin, edgePreferred, 外侧方向, null, null, maxCount, false, name, inner 或 null, offset)；外侧方向是直线时用 Kbe.GetLineDirection(part, direction)，是平面时用 Kbe.GetPlaneNormal(part, direction)，没有时传 null
   - 设计助手：catia_circle_sketches(surface=surface, radius=r, spacing=spacing, direction=外侧方向, offset=offset, edge_min=edgeMin, edge_preferred=edgePreferred, spacing_tolerance=spacingTolerance, name=name, inner_boundaries=inner)
检查：
- Kbe.ListSketchGeometry(sk) / catia_sketch_info：每个草图只有一个半径 r 的圆
- 草图数量、被剔除的圆心和原因写进日志
