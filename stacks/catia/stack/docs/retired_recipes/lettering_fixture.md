标题：后盖文字检具
适用：CATIA V5 零件；检测后盖文字位置的检具：依次组合《翻边支撑》《文字实体最小外框》《曲面自动分布圆》，最后把支撑曲面和后盖曲面接合成曲面 T，朝文字一侧加厚成实体
不适用：只需要其中一两项功能时，直接用对应的配方
输入：
- 引导线｜曲线（多选）｜必选｜同《翻边支撑》
- 外插延伸长度｜数值｜必选｜同《翻边支撑》，mm
- Z 向截断点｜点｜可选｜同《翻边支撑》
- Y 向截断点｜点｜可选｜同《翻边支撑》
- 后盖曲面｜曲面（多选）｜必选｜同《文字实体最小外框》
- 文字实体｜实体（多选）｜必选｜同《文字实体最小外框》；也决定加厚朝哪一侧
- 文字法向｜直线/平面｜必选｜同《文字实体最小外框》；也作布圆的外侧方向
- 文字走向｜曲线/直线｜必选｜同《文字实体最小外框》
- 外扩距离｜数值｜可选｜offset，默认 5 mm
- 第二个外扩距离｜数值｜可选｜D，默认 15 mm；要避开文字框布圆，必须大于 0
- 圆半径｜数值｜必选｜mm；需求给直径时除以 2
- 圆间距｜数值｜必选｜mm
- 到边界的建议距离｜数值｜必选｜mm
- 到边界的最小距离｜数值｜可选｜默认 1 mm
- 厚度｜数值｜必选｜h，mm，大于 0；朝文字实体所在一侧
- 名称前缀｜文字｜可选｜name
输出：
- 支撑曲面｜曲面｜可见｜《翻边支撑》的结果；只用于最后接合曲面 T，不要用于投影文字框、布圆
- 截断平面｜平面（多选）｜可见｜《翻边支撑》的结果
- 后盖曲面｜曲面｜可见｜整理并截断后的 panel
- 框线草图｜草图（多选）｜可见｜《文字实体最小外框》的结果
- 圆草图｜草图（多选）｜可见｜《曲面自动分布圆》的结果
- 曲面 T｜曲面｜可见｜name_T，支撑曲面与后盖曲面的接合
- 加厚实体｜实体｜可见｜name_Thick，厚度 h，在本次运行的几何体中
使用说明：
- 截断平面只来自《翻边支撑》；框线、投影、布圆都在截断后的后盖曲面 panel 上做
- 后盖截断保留与翻边支撑相同的一侧（Kbe.CutLikeSupport），不要按文字实体判断：文字不与后盖相接时两侧都判不出（设计师 12-25）
- 不要用框线投影曲线去分割后盖曲面，它只作布圆的内部边界
- 加厚朝向只用 Kbe.ThickSurfaceSideOf / catia_thick_surface 的参考点判断，不要按文字法向、文字走向的符号去猜（任务 82）
- 各配方自己的使用说明照样适用；不要把函数拆成逐步的 CATIA 调用
调用链：
1. 读取输入（一个对话框）：按三个配方的第 1 步合并，相同的输入只问一次；再加 Kbe.Field 厚度 h
2. 《翻边支撑》
   - 程序：var r = Kbe.FlangeSupport(part, null, geoSet, guides, lengthMm, 0.5, name + "_Support", cutZ 或 null, cutY 或 null)
   - 设计助手：catia_flange_support
3. 后盖曲面
   - 程序：var panel = Kbe.Join(part, geoSet, Kbe.ArgList("PanelFaces"), name + "_S1")；有截断平面时 panel = Kbe.CutLikeSupport(part, geoSet, panel, r, name + "_S2")
   - 设计助手：catia_gsd_join；有截断平面时 catia_gsd_split(keep_touching=上一步的 keep_point)
4. 《文字实体最小外框》
   - 程序：var sketches = Kbe.FrameSketch(part, constructionSet, null, textSolids, panel, reference, normal, 0, offset, D, name + "_Frame")
   - 设计助手：catia_frame_sketch
5. 草图 3 投影到后盖，作内部边界
   - 程序：var curve = Kbe.SketchToCurve(part, geoSet, sketches[2], name + "_Frame_Sketch3_Curve")；var ty0 = Kbe.ProjectAlong(part, geoSet, curve, panel, normal, name + "_TY0")
   - 设计助手：catia_gsd_sketch_to_curve，再 catia_gsd_project
6. 《曲面自动分布圆》：曲面用 panel，内部边界用 ty0，外侧方向用文字法向，名称前缀 name + "_Circle"
   - 程序：Kbe.CircleCentres，再 Kbe.CircleSketches（inner = new object[] { ty0 }）
   - 设计助手：catia_circle_centres，再 catia_circle_sketches
7. 接合曲面 T
   - 程序：var t = Kbe.Join(part, geoSet, new object[] { r.Result, panel }, name + "_T")
   - 设计助手：catia_gsd_join
8. 朝文字一侧加厚
   - 程序：每个文字实体 Kbe.GetCog(part, 实体) 取平均，var textPt = Kbe.AddPoint(part, geoSet, x, y, z, name + "_TextCog")（过程点，隐藏）；var thick = Kbe.ThickSurfaceSideOf(part, geoSet, t, textPt, h, 0, name + "_Thick")
   - 设计助手：catia_thick_surface(surface=曲面 T, thickness=h, toward=文字一侧的点)
检查：
- 只做这些，运行要快：Kbe.InspectShape 确认支撑曲面、内部边界、曲面 T 建出来；Kbe.ListSketchGeometry 确认框线草图各 4 条线、每个圆草图 1 个圆
- 截断平面、后盖曲面、草图、圆草图数量、曲面 T、加厚实体和加厚方向写进日志
