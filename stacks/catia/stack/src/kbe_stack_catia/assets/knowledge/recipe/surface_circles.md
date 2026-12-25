配方：曲面自动分布圆（每个圆心一个草图）
标题：曲面自动分布圆
适用：CATIA V5 零件；在曲面 s 上沿外轮廓布多个圆，每个圆单独一个草图；圆心沿该处曲面法向向外偏离用户给定的距离（可为 0），每个草图平面经过偏离后的圆心、垂直于该处的曲面法向
输入：
- 曲面 surface｜曲面（实体上的面先提取；一个曲面直接用；多个接合）｜必选｜圆沿它的外轮廓排
- 外侧方向 direction｜直线、平面或方向向量｜可选｜只用来确定哪一侧是“外”（曲面法向取与它同侧）；不决定草图平面朝向，不需要与曲面相交；不给时用 CATIA 切平面的法向（日志中写出）
- 偏离距离 offset｜数值 mm｜可选，默认 0｜圆心沿曲面法向向外偏离的距离；0 为圆心在曲面上，负值向内
- 内部边界 inner｜封闭曲线，可多条｜可选｜已在曲面上（如文字框投影曲线 TY0）；不再投影；没有时不校验到内部边界的距离
- 圆半径 r（或直径）｜数值 mm｜必选
- 相邻圆的建议间距 spacing（圆边到圆边）｜数值 mm｜必选
- 圆到边界的建议距离 edgePreferred、最小距离 edgeMin｜数值 mm｜edgeMin 默认 1（严格下限）
- 间距容差 spacingTolerance｜数值 mm｜可选，默认 10
- 最大数量 maxCount｜整数｜可选，0 为不限
- 名称前缀 name｜文字｜可选，默认 Circle
输出：
- 圆草图 name_Sketch1..N｜草图，每个一个半径 r 的圆，平面过（偏离后的）圆心、法向为该处曲面法向｜下游做 Pocket 等特征时使用
- 圆心｜每 5 个数一组 {x, y, z, 到边界距离, 状态}（Kbe.CircleCentres）｜写进日志；被剔除的圆心及原因也在其中
调用链：
1. 读取输入：Kbe.MultiPickField("Surface", "曲面（可多选面）")、可选 Kbe.PickField("Direction", "外侧方向（可选）", "AnyObject")；Kbe.Field 半径 r、偏离距离 offset（默认 0 mm）、相邻圆的建议间距 spacing（圆边到圆边）、建议边距 edgePreferred、最小边距 edgeMin（默认 1 mm）、间距容差 spacingTolerance（默认 10 mm）、最大数量 maxCount（0 为不限）、名称前缀 name（默认 Circle）；可选 Kbe.MultiPickField("Inner", "内部边界（可选，曲面上的封闭曲线）")
   曲面整理成一个曲面 surface，分三种情况（不要只取选中的第一个）：
   - 选的是实体上的面（名称含 Selection_RSur / Brp:）：先提取；
   - 选的是一个曲面：直接使用；
   - 选的是多个曲面（或多个面）：接合后使用（面先逐个提取再接合）。
   C# 一次调用覆盖三种情况：var surface = Kbe.Join(part, Kbe.GetOrCreateGeoSet(part, name + "_Construction"), Kbe.ArgList("Surface"), name + "_Surface")；catia-mcp：一个面用 catia_gsd_extract，一个曲面直接用，多个用 catia_gsd_join。
   内部边界：把选中的曲线直接传给函数（多段时 Kbe.Join 成一条；是草图时先 Kbe.SketchToCurve），不要再投影到曲面上。
2. 先看圆心（推荐）：var c = Kbe.CircleCentres(part, Kbe.GetOrCreateGeoSet(part, name + "_Construction"), surface, 2 * r, spacing, edgeMin, edgePreferred, null, null, maxCount, spacingTolerance, inner 或 null) → 每 5 个数一组 {x, y, z, 到边界距离（已减半径）, 状态}，写进日志
3. 生成草图，一次调用：var sketches = Kbe.CircleSketches(part, body, surface, r, spacing, spacingTolerance, edgeMin, edgePreferred, 外侧方向 Kbe.GetLineDirection(part, direction) 或 null, null, null, maxCount, false, name, inner 或 null, offset) → name_Sketch1..N，每个草图一个圆
4. 读回检查：每个草图 Kbe.ListSketchGeometry(sk) 只有一个半径 r 的圆；把草图数量、被剔除的圆心和原因写进日志
5. 输出：草图名称列表和圆心
6. 函数报错时：程序停止并把错误信息原样报告给设计师，不要在程序里改成逐步布点
要点：
- 一个圆心一个草图，不是把所有圆放进同一个草图；圆心沿该处曲面法向向外偏离 offset（0 时在曲面上）；草图平面过圆心、法向为该处曲面法向（offset 为 0 时就是该处切平面），每个圆的平面朝向各不相同。
- 曲面上的点由中心查询 / 布圆算法产生；edgeMin（默认 1 mm）是严格下限，其他间距用圆心近似计算。
- 建议间距允许少量不足（spacingTolerance，默认 10 mm）；不要因为边距建议而牺牲间距，但任何圆都不得小于 edgeMin。
- 曲面不中空、要避开的区域用一条投影到曲面上的封闭曲线给出时：把它作为内部边界传入（catia-mcp 的 inner_boundaries / Kbe 函数最后一个参数 innerBoundaries）。函数先用它在曲面上挖孔，圆仍沿外轮廓排；最小、建议边距对这条曲线同样有效，圆心落在曲线内的剔除（状态 inside_inner_boundary）。这条曲线由设计师事先投影到曲面上，并且封闭、不碰外边界；程序不再投影它（任务 72：程序把它再投影到选中的第一个面上，曲线不在那个面上，投影建不出来）。
- 外侧方向只用来分清曲面的哪一侧是“外”，不需要与曲面相交；草图平面朝向由曲面法向决定，不由它决定。曲面中心取曲面重心在曲面上的投影，投影不到时（曲面中空或弯得厉害）函数自动改用曲面边界上离重心最近的点和该处法向。圆心在曲面上的位置由 (x, y, z) 决定。
- 过程中的点、元素和错误都保留（隐藏），不删除、不替换；调整后重建时旧结果改名保留，下游特征仍引用旧草图，需要时由设计师改引用。
- 查询用 catia_circle_centres / Kbe.CircleCentres；生成用 catia_circle_sketches / Kbe.CircleSketches；过程数据保留并隐藏。
原理（函数内部的步骤，供设计助手 / catia-mcp 逐步排查用；生成程序时不要逐步调用这些函数）：
1. 读取输入：catia_get_selection / Kbe.MultiPickField → 曲面 s、外侧方向 dir（可选）、偏离距离 offset（默认 0）；半径 r；相邻圆的建议间距 spacing（圆边到圆边）；圆到曲面内外轮廓的建议距离 edgePreferred；最小边距 edgeMin（默认 1 mm，用户可指定）；间距容差 spacingTolerance（默认 10 mm，用户可指定）；可选圆心 centres、外轮廓 contour、内部边界 inner（可选，曲面上已投影的封闭曲线，如文字框线；可以不输入）、最大数量 maxCount（0 或不填为不限）、名称前缀 name（默认 Circle）
2. 先看圆心（可选，推荐）：catia_circle_centres(surface=s, diameter=2r, gap=spacing, edge_min=edgeMin, edge_preferred=edgePreferred, spacing_tolerance=spacingTolerance, centres / contour / max_count, inner_boundaries=inner) / Kbe.CircleCentres(part, geoSet, s, 2r, spacing, edgeMin, edgePreferred, centres, contour, maxCount, spacingTolerance, inner) → 接受的圆心和拒绝原因；向设计师报告圆心位置、edge_gap_mm、nearest_gap_mm 和状态（有内部边界时再加 inner_gap_mm）
   - 内部边界按“是否输入”分两种情况：
     - 没有输入内部曲线：inner 传 null（catia-mcp 不传 inner_boundaries），不做内部曲线的任何校验，不计算、不报告到内部曲线的距离，只按外轮廓 / 曲面边界检查
     - 输入了内部曲线：下面两条校验都要做，并一起报告
   - 给了内部边界时先校验它：必须封闭、在曲面上（距离 ≤ 0.01 mm）、不碰外边界，不满足就报错说明原因（不封闭先接合，不在曲面上先投影）；然后用它挖孔
   - 每个圆心单独核对内部边界：圆心在曲线内 → 剔除（inside_inner_boundary）；到曲线距离 − r < edgeMin → 剔除（too_close_to_inner_boundary）
   - 没有给 centres 时，圆心沿曲面外轮廓内侧建议边距处的一排取，相邻圆心直线距离相等且不小于 2r + spacing（闭合一排时最后一个到第一个也一样，拐角处不留空缺）；给了 centres 时按给定点投影到曲面后检查
   - 圆到边界的粗略距离 = 圆心到边界（含内外轮廓 / 孔）的最小距离 − r；圆间粗略距离 = 圆心距 − 2r
   - Kbe.CircleCentres 每 5 个数一组 {x, y, z, 圆到边界距离, 状态}：第 4 个数已经减过半径，直接作为边距报告，不要再减
   - 查圆心时 geoSet 可以就用 name_Construction：之后 CircleSketches 发现它里面还没有草图，会直接沿用，不算“已存在”
   - edgeMin 是硬下限；spacing 是建议值，允许少 spacingTolerance（默认 10 mm）；优先保持圆间距，边距可低于 edgePreferred 但不得低于 edgeMin
3. 生成草图：catia_circle_sketches(surface=s, radius=r, spacing=spacing, direction=dir（可不给）, offset=offset, edge_min=edgeMin, edge_preferred=edgePreferred, spacing_tolerance=spacingTolerance, centres / contour / max_count, name=name, replace=false, inner_boundaries=inner) / Kbe.CircleSketches(part, body, s, r, spacing, spacingTolerance, edgeMin, edgePreferred, 外侧方向向量或 null, centres, contour, maxCount, false, name, inner, offset)（外侧方向向量可用 Kbe.GetLineDirection(dir) 取）
   - 对每个接受的圆心 Pi（在曲面上）：在 Pi 处做曲面的切平面（catia_gsd_plane_tangent / Kbe.AddPlaneTangent），其法向就是该处曲面法向 n（给了外侧方向时取与它同侧）
   - offset 为 0：切平面就是草图平面 name_PlaneN，圆心 Ci = Pi；offset 不为 0：圆心 Ci = Pi + offset·n（点 name_CentreN），过 Ci、法向为 n 做平面 name_PlaneN（切平面保留为 name_TangentN）
   - 在 name_PlaneN 内建草图 name_SketchN，草图原点放在 Ci，以 Ci 为圆心画半径 r 的圆；不额外建投影点、不加约束；每个圆的法向写进日志
   - 边距、间距仍按曲面上的 Pi 计算（偏离不影响圆心的排布）
   - 所有过程数据放在 name_Construction，隐藏不删除：圆心点（含被剔除的）、排布采样点、外轮廓平行线、挖孔后的曲面、平面，以及 CATIA 建不出来的元素（停用后保留，可在树中看它的输入）；草图在目标 body 中
   - 被剔除的圆心和原因逐个写进日志
4. 读回：catia_sketch_info / Kbe.ListSketchGeometry 检查每个 name_SketchN 中只有一个半径 r 的圆；只有输入了内部边界时，才核对每个圆心到内部边界的距离 − r ≥ edgeMin、且不在曲线内（没输入就跳过这项）；输出草图名称列表和圆心
5. 生成后的调整：设计师或 AI 改圆心（整体改或只改 centres 中某一个点）后，用同一 name、传新的 centres 和 replace=true 再调一次 catia_circle_sketches / Kbe.CircleSketches
   - replace=true 不删除、不替换旧结果：同名前缀的 name_SketchN 和 name_Construction 改名为 name_Old<k>_...（k 依次递增）并隐藏，再按新圆心建新的一组；旧的可以随时打开对比
   - 也可以换一个 name 建新的一组
