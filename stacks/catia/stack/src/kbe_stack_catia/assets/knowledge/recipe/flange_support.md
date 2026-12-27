标题：翻边支撑
适用：CATIA V5 零件；后盖外板与翻边（整段圆弧，圆角无法与翻边分开）相接，设计师选二者的交线作为引导线（一条或首尾相连的几条）；在翻边切线处外插并接合，做支撑用的曲面
不适用：引导线某处两侧不是各一个面、两侧面宽分不开、或引导线不相连时，函数会报错，请设计师调整引导线；要整个后盖外板的曲面时不用它（结果只有翻边处一条窄带）
输入：
- 引导线｜曲线（多选）｜必选｜外板与翻边的交线，实体上的边也可以；几段原样传入，不要先接合
- 外插延伸长度｜数值｜必选｜mm，从切线位置向外延伸的长度
- Z 向截断点｜点｜可选｜给了才按经过该点、垂直于 Z 轴的平面截断引导线和翻边
- Y 向截断点｜点｜可选｜同上，垂直于 Y 轴；两个都给时先 Z 后 Y
- 名称前缀｜文字｜可选｜name，默认 Flange_Support
输出：
- 支撑曲面｜曲面｜可见｜程序取 r.Result，名称为 name；只有翻边处的一条窄带，不含外板；不要用于投影文字框、布圆
- 截断平面｜平面（多选）｜可见｜程序取 r.CutPlanes，设计助手取 cuts；先 Z 后 Y，只含给了截断点的方向，没有截断点时为空
- 保留侧参考点｜点｜隐藏｜程序取 r.KeepPoint，设计助手取 keep_point；截断后引导线的中点，只在有截断时有；用来在截断别的曲面时保留同一侧
- 截断后的引导线｜曲线｜隐藏｜r.Guide；要沿同一段引导线继续做时使用
- 截断后的翻边｜曲面｜隐藏｜r.Flange；同上
使用说明：
- 一次调用就完成识别外板和翻边、截断、求切点、平行曲线、切翻边、外插、接合；程序里不要改成逐步调用
- 截断只截引导线和翻边，不截外板；截断平面与引导线不相交时报错，说明截断点不在引导线范围内
- 返回字段只用这些：Result、CutPlanes、KeepPoint、Guide、Flange、TangentMethod、DeviationMm、CheckMm、ExtrapolateBoundary、Warnings、Sides、TangentPoint、Parallel、Trimmed、Edges、Extensions
- 过程元素由函数隐藏，程序不要按猜的名称去隐藏或显示它们
- 报错时停止，把错误信息原样报告给设计师（里面有出错的步骤和已保留的元素）
调用链：
1. 读取输入
   - 程序：Kbe.MultiPickField("Guides", "引导线（一段或首尾相连的几段）")；Kbe.PickField("CutZ", "Z 向截断点（可选）", "AnyObject")、Kbe.PickField("CutY", "Y 向截断点（可选）", "AnyObject")；Kbe.Field 外插延伸长度 lengthMm、名称前缀 name
   - 设计助手：catia_get_selection
2. 做支撑曲面
   - 程序：var r = Kbe.FlangeSupport(part, null, geoSet, guides, lengthMm, 0.5, name, cutZ 或 null, cutY 或 null)
   - 设计助手：catia_flange_support(guides=[全部引导线], length=外插延伸长度, name=name, cut_z_point=Z 向截断点, cut_y_point=Y 向截断点)
检查：
- Kbe.InspectShape(part, r.Result) 确认结果曲面建出来
- r.TangentMethod 为 "extremum" 时用的是备用切点（截线极值点），正常为 "reflect_line"：写警告；需求不允许备用切点时判为失败
- r.DeviationMm（平行曲线到切点的偏差）> 0.01 时写警告；r.CheckMm（引导线两端的偏差，做不出为 NaN）和 r.ExtrapolateBoundary（"parallel" 为正常，"joined" / "edges" 为退回做法）写进日志
- r.Warnings 逐条写进日志
可衔接：
- 输出「截断平面」→《文字实体最小外框》输入「截断平面」
- 输出「保留侧参考点」→《文字实体最小外框》输入「保留侧参考点」
- 输出「支撑曲面」→ Kbe.Join / catia_gsd_join：与截断后的后盖曲面接合成一个曲面，再朝全部文字实体所在一侧加厚：Kbe.ThickSurfaceSideOf(part, geoSet, 接合曲面, 文字实体, 厚度, 0, 名称) / catia_thick_surface(surface=接合曲面, thickness=厚度, toward=文字实体)
