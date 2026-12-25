配方：后盖文字检具（组合：翻边支撑 → 文字实体最小外框 → 曲面自动分布圆 → 曲面 T 加厚）
标题：后盖文字检具
适用：CATIA V5 零件；检测后盖文字位置的检具：在后盖翻边处做支撑曲面，在后盖上给文字做最小外框，再在后盖上避开文字框自动分布圆，最后把支撑曲面和后盖曲面接合成曲面 T，朝文字一侧加厚成实体。三个配方按顺序组合，每一步只用上一步的返回值，不按名称去模型里找
输入：
- 引导线 G0、Z 向截断点 Z0（可选）、Y 向截断点 Y0（可选）、外插延伸长度｜同配方《翻边支撑》的输入
- 后盖曲面 S0、文字实体 T0、文字法向 F0、文字走向 D0、外扩距离 offset / D｜同配方《文字实体最小外框》的输入
- 圆直径、圆间距、圆到边缘的建议距离和最小距离｜同配方《曲面自动分布圆》的输入；圆心偏离距离 offset 默认 0；外侧方向默认用文字法向 F0
- 厚度 h｜数值 mm｜必选（> 0）｜曲面 T 加厚的厚度，朝文字实体所在一侧
- 名称前缀 name｜文字
输出（以及在三个配方之间的传递）：
- 支撑曲面 R1 / R2｜《翻边支撑》的 r.Result｜只作翻边支撑，不往下传
- 截断平面｜《翻边支撑》的 r.CutPlanes →《文字实体最小外框》的 cutPlanes；保留侧由 r.KeepPoint 决定（Kbe.CutLikeSupport 直接传 r）
- 后盖曲面 S1 / S2｜《文字实体最小外框》截断后的 panel →《曲面自动分布圆》的 surface
- 草图 1/2/3｜《文字实体最小外框》的输出
- TY0｜草图 3 投影到 S2（没有截断时 S1）的曲线 →《曲面自动分布圆》的 inner
- 圆草图 name_Circle_Sketch1..N｜《曲面自动分布圆》的输出
- 曲面 T（name_T）｜r.Result 与 panel 接合｜加厚的输入
- 加厚实体 name_Thick（在本次运行的几何体 程序名_Body 中）｜厚度 h，朝文字一侧
调用链：
1. 读取输入（一个对话框）：Kbe.MultiPickField("Guides", "引导线 G0（一段或首尾相连的几段）")；Kbe.PickField("CutZ", "Z 向截断点 Z0（可选）", "AnyObject")、Kbe.PickField("CutY", "Y 向截断点 Y0（可选）", "AnyObject")；Kbe.MultiPickField("PanelFaces", "后盖曲面 S0（可多选面）")；Kbe.MultiPickField("TextSolids", "文字实体 T0（可多选）")；Kbe.PickField("Normal", "文字法向 F0（直线或平面）", "AnyObject")；Kbe.PickField("Reference", "文字走向 D0", "AnyObject")；Kbe.Field 外插延伸长度 lengthMm、外扩距离 offset（默认 5 mm）、第二个外扩距离 D（默认 15 mm）、圆直径、圆间距、圆到边缘的建议距离和最小距离（默认 1 mm）、名称前缀 name
2. 翻边支撑（配方《翻边支撑》）：var r = Kbe.FlangeSupport(part, body, geoSet, guides, lengthMm, 0.5, name + "_Support", cutZ 或 null, cutY 或 null)。不给截断点时 r.Result 是 R1，给了时是截断后的 R2；r.CutPlanes 是本次用到的截断平面（先 Z 后 Y，只含给了的方向），下一步原样使用
3. 后盖曲面 S1 / S2：var panel = Kbe.Join(part, geoSet, Kbe.ArgList("PanelFaces"), name + "_S1")（实体上的面先提取；一个曲面直接用；多个接合）；然后 panel = Kbe.CutLikeSupport(part, geoSet, panel, r, name + "_S2")：用 r.CutPlanes 依次截断，保留与翻边支撑相同的一侧（截断后引导线所在的一侧，设计师 12-25）。不要用 SplitKeeping 按文字实体判断保留侧（文字不与后盖相接时两侧都判不出，run.log 12-25）。没有截断平面时 panel 就是 S1
4. 文字最小外框（配方《文字实体最小外框》）：var sketches = Kbe.FrameSketch(part, constructionSet, body, textSolids, panel, reference, normal, 0, offset, D, name + "_Frame") → 草图 1/2/3，在同一个草图平面上
5. 内轮廓 TY0：var curve = Kbe.SketchToCurve(part, geoSet, sketches[2], name + "_Frame_Sketch3_Curve")；var ty0 = Kbe.ProjectAlong(part, geoSet, curve, panel, normal, name + "_TY0")。投影到 panel（S2，没有截断时 S1），不是翻边支撑曲面 R1 / R2（文字不在支撑曲面上，投影是空的，任务 74）
6. 布圆（配方《曲面自动分布圆》）：在 panel 上布圆，内部边界 inner = new object[] { ty0 }：先 Kbe.CircleCentres(part, Kbe.GetOrCreateGeoSet(part, name + "_Circle_Construction"), panel, 圆直径, 圆间距, edgeMin, edgePreferred, null, null, maxCount, spacingTolerance, inner)，再 Kbe.CircleSketches(part, body, panel, 圆直径 / 2, 圆间距, spacingTolerance, edgeMin, edgePreferred, 外侧方向, null, null, maxCount, false, name + "_Circle", inner, offset)。每个圆的草图平面垂直于圆心处的后盖法向（函数内部用切平面求，设计师 12-25），圆心沿法向向外偏离 offset。外侧方向只定哪一侧是“外”，默认用文字法向 F0：F0 是直线时 Kbe.GetLineDirection(part, normal)，是平面时 Kbe.GetPlaneNormal(part, normal)
7. 曲面 T 加厚（设计师 12-25，任务 82）：
   - var t = Kbe.Join(part, geoSet, new object[] { r.Result, panel }, name + "_T")：支撑曲面和后盖曲面（S2，没有截断时 S1）接合成曲面 T
   - 文字一侧：所选文字实体的重心取平均（每个 Kbe.GetCog(part, 文字实体)），var textPt = Kbe.AddPoint(part, geoSet, x, y, z, name + "_TextCog")（过程点，隐藏）；var side = Kbe.SurfaceNormalToward(part, geoSet, t, textPt, name + "_TextSide") → 前 3 个数是曲面 T 指向文字一侧的法向，后 3 个数是文字重心在 T 上的垂足
   - var foot = Kbe.AddPoint(part, geoSet, side[3], side[4], side[5], name + "_T_Point")（过程点，隐藏）；var thick = Kbe.ThickSurfaceToward(part, geoSet, t, foot, side[0], side[1], side[2], h, 0, name + "_Thick")：第一厚度 h 朝文字一侧，第二厚度 0；函数和其他实体一样建在本次运行的几何体中（PartBody 只读不改，不与后盖实体做布尔运算），建成后自己核对朝向，反了会翻转并写日志
   - 不要用文字法向 F0、文字走向 D0 的符号或到文字实体的距离去猜朝向；只用上面的 SurfaceNormalToward
8. 读回检查（只做这些，不另加检查，运行要快）：r.Result 用 Kbe.InspectShape 确认建出来；Kbe.ListSketchGeometry 草图 1/2/3 各 4 条线、每个圆草图 1 个圆；TY0 建出来；Kbe.InspectShape 确认曲面 T 建出来；把截断平面、S1 / S2、草图、TY0、圆草图数量、曲面 T、加厚实体和加厚方向写进日志
9. 输出：翻边支撑曲面 R1 / R2、截断平面、后盖曲面 S1 / S2、草图 1/2/3、TY0、圆草图 name_Circle_Sketch1..N、曲面 T、加厚实体 name_Thick
要点：
- 数据流：截断平面只来自 r.CutPlanes；后盖截断只用这些平面；框线、TY0、布圆都在 panel（S2，没有截断时 S1）上。翻边支撑曲面 R1 / R2 只是翻边支撑的结果，不用于框线、投影和布圆，只在最后接合曲面 T 时使用
- 不要用 TY0 去截取（分割）后盖曲面：TY0 只作为布圆的内部边界传入，由布圆函数挖孔并按最小 / 建议距离校验
- 后盖截断保留与翻边支撑相同的一侧（Kbe.CutLikeSupport，参照为 r.KeepPoint，设计师 12-25），不用文字实体判断；两侧都不相接时函数保留较近的一侧并写警告，两侧一样近才报错，程序原样报告
- 三个函数各自的要点见对应的配方；这里不要把它们拆成逐步的 CATIA 调用
- 过程数据保留并隐藏，不删除；建不出来的元素保留并停用
