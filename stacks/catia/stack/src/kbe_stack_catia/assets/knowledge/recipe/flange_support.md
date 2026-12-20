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
8. 支撑面：catia_gsd_extrude(profile=TangentCurve, direction=PanelNormal, length1=支撑长度, length2=支撑长度) / Kbe.Extrude → SupportFaceRaw（两侧都按支撑长度，默认 15 mm；必须穿过 PanelExt，切点到 PanelExt 通常只有几毫米）；catia_gsd_split(element=SupportFaceRaw, cutting=PanelExt, keep_touching=TangentCurve) / Kbe.SplitKeeping(SupportFaceRaw, PanelExt, TangentCurve) → SupportFace（去掉越过 PanelExt 的部分，只留从 PanelExt 朝翻边一侧延展的部分）
9. 剪外板延伸面：catia_gsd_split(element=PanelExt, cutting=SupportFace, keep_touching=GuideCopy) / Kbe.SplitKeeping(PanelExt, SupportFace, GuideCopy) → PanelExtTrimmed（只留引导线与支撑面之间的部分）
10. 接合：catia_gsd_join / Kbe.Join(Panel, PanelExtTrimmed, SupportFace) → SupportSurface
11. 加厚：catia_thick_surface(direction, axes=vehicle, point=MidPoint) / Kbe.VehicleDirection + Kbe.ThickSurfaceToward(SupportSurface, MidPoint, 方向, 厚度) → SupportSolid（方向按整车坐标系，由设计师指定，默认 X+）
要点：
- 实体上的面、边先提取再用：直接用 BRep 做延伸、分割会弹出 “Selected element(s) not allowed for this operation”。
- 提取用 propagation=none：外板与翻边通常相切，按相切传播会把两个面提成一个。
- 两侧的面沿引导线取点找（每段 3 个点，经过点的面），不用 AdjacentFaces（会带上只在端点相碰的面）；每侧可能有多个面，提取后接合成一个。
- 每处两侧必须正好各一个面、一个像翻边一个像外板；否则（引导线不在交界上、外板与翻边分不开）提示设计师调整引导线，不猜。
- 几段引导线必须首尾相连，接合失败时提示设计师。
- 切点线用平行曲线（经过切点）：现场测试另一端到真实切点距离 0；反射线在当前截面无解时用 TangentPoint 的极值备用。
- 两次分割都用 keep_touching / SplitKeeping 指定“保留与哪个元素相接的一侧”：CATIA 保留哪一侧取决于元素方向，事先猜不准（12-20 现场：PanelExt 留反、支撑面越过 PanelExt）。工具分割后测量，留反了自动翻转。
- 支撑面不用“直到元素”：12-20 现场 Up-to 没有生效，支撑面越过了 PanelExt。改为两侧都拉够长度，再用 PanelExt 分割，保留含 TangentCurve 的一侧；结果同样止于 PanelExt，并且可以检查。
- 某个元素已经建好但方向或保留侧不对时，用 catia_gsd_edit(target, flip=true) / Kbe.FlipSide 在原元素上翻转，拉伸长度、直到元素用 catia_gsd_edit / Kbe.EditExtrudeLimits 修改；后面的接合、加厚会随之更新。不要删除后重建（会断开后续元素，12-20 现场重建后接合失败）。
- 加厚方向是整车坐标系（装配顶层产品）的方向：零件在装配中编辑时按实例位置换算到零件坐标系；按 MidPoint 处的曲面法线判断加厚侧，与曲面自身朝向无关；方向与曲面相切时报错。
- 过程数据（中点、法线、截面、反射线、切点）保留并隐藏，不删除。
