标题：文字实体最小外框
适用：CATIA V5 零件；给文字（字母）实体做最小外框，如检测文字位置的检具：平面上的框线草图 1、外扩草图 2 / 3，并投影到后盖曲面
不适用：文字走向与文字法向平行时，框的长边方向定不出来
输入：
- 后盖曲面｜曲面（多选）｜必选｜panel；实体上的面、一个曲面或多个曲面
- 文字实体｜实体（多选）｜必选｜textSolids；几何体或几何体中的特征（给特征时取它所在的几何体）
- 文字法向｜直线/平面｜必选｜normal；决定草图平面的朝向和投影方向，有限长的直线也可以
- 文字走向｜曲线/直线｜必选｜reference；起点、终点投影到草图平面后的连线为框的长边方向
- 截断平面｜平面（多选）｜可选｜cutPlanes；给了才截断后盖曲面，由设计师选或上一个配方给出
- 保留侧参考点｜点｜可选｜keepPoint；后盖截断后保留与它相接的一侧
- 外扩距离｜数值｜可选｜offset，默认 5 mm；草图 2 相对草图 1 四边外扩
- 第二个外扩距离｜数值｜可选｜D，mm，0 为不建草图 3；草图 3 相对草图 2 四边外扩
- 名称前缀｜文字｜可选｜name，默认 FrameSketch
输出：
- 后盖曲面｜曲面｜可见｜整理成一个曲面并截断后的 panel；框线投影、后续布圆都用它
- 框线草图｜草图（多选）｜可见｜name_Sketch1..3，在同一个平面 name_Plane 上，各为 4 条线的矩形
- 框线投影曲线｜曲线（多选）｜可见｜name_SketchN_Projected，每个草图一条，在后盖曲面上；最外一条可作布圆要避开的边界；不要用来分割后盖曲面
使用说明：
- 草图平面经过文字法线与后盖的交点、垂直于文字法向，不用后盖法向；草图沿文字法向投影
- 长边方向取文字走向，不按整车 Y 向摆正
- 框的范围包含整个文字实体，由函数测量，不是包围盒近似
- 草图 3 要求 D > 0，并且必须有草图 2（offset > 0）
- 投影默认都做，需求明确说不要时才跳过；每个草图只投影一次整条曲线，不要逐边投影
- 同一个名称前缀再次运行时，旧草图和草图平面改名为 name_Old<k>_... 并隐藏，新结果用原名称
调用链：
1. 读取输入
   - 程序：Kbe.MultiPickField("PanelFaces", "后盖曲面（可多选）")、Kbe.MultiPickField("TextSolids", "文字实体（可多选）")、Kbe.PickField("Normal", "文字法向（直线或平面）", "AnyObject")、Kbe.PickField("Reference", "文字走向", "AnyObject")、可选 Kbe.MultiPickField("CutPlanes", "截断平面（可选）")；Kbe.Field 外扩距离 offset、第二个外扩距离 D、名称前缀 name
   - 设计助手：catia_get_selection
2. 后盖整理成一个曲面
   - 程序：var panel = Kbe.Join(part, geoSet, Kbe.ArgList("PanelFaces"), name + "_Panel")
   - 设计助手：一个实体上的面用 catia_gsd_extract，一个曲面直接用，多个用 catia_gsd_join
3. 截断后盖（只在给了截断平面时）
   - 程序，接在《翻边支撑》后面：panel = Kbe.CutLikeSupport(part, geoSet, panel, r, name + "_PanelCut")
   - 程序，单独使用：对每个截断平面 cp，panel = Kbe.SplitKeeping(part, geoSet, panel, cp, keepPoint 或文字实体, 名称)
   - 设计助手：对每个截断平面，catia_gsd_split(element=panel, cutting=截断平面, keep_touching=保留侧参考点)
4. 框线草图
   - 程序：var sketches = Kbe.FrameSketch(part, constructionSet, null, textSolids, panel, reference, normal, 0, offset, D, name)
   - 设计助手：catia_frame_sketch(solids=文字实体, panel=panel, reference=文字走向, normal=文字法向, margin=0, offset=offset, offset2=D, name=name)
5. 投影到后盖，对每个草图 sk
   - 程序：var curve = Kbe.SketchToCurve(part, geoSet, sk, 草图名 + "_Curve")；Kbe.ProjectAlong(part, geoSet, curve, panel, normal, 草图名 + "_Projected")
   - 设计助手：catia_gsd_sketch_to_curve(sketch=sk)，再 catia_gsd_project(element=上一步返回的曲线, support=panel, direction=文字法向)
检查：
- Kbe.ListSketchGeometry(sk) / catia_sketch_info：每个草图是 4 条线
- Kbe.InspectShape(part, 投影曲线)：建出来并且闭合
- 框尺寸、草图名称、投影曲线名称写进日志
可衔接：
- 输出「后盖曲面」→《曲面自动分布圆》输入「曲面」
- 输出「框线投影曲线」→《曲面自动分布圆》输入「内部边界」：取最外一条（草图 3，没有时草图 2）；需求没给第二个外扩距离时 D 取 15 mm
- 输出「后盖曲面」→ Kbe.Join / catia_gsd_join：与翻边支撑曲面接合成一个曲面，再朝全部文字实体所在一侧加厚：Kbe.ThickSurfaceSideOf(part, geoSet, 接合曲面, 文字实体, 厚度, 0, 名称) / catia_thick_surface(surface=接合曲面, thickness=厚度, toward=文字实体)
