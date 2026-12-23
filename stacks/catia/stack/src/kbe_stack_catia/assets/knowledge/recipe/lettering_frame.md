配方：文字实体最小外框（平面框线草图 1 + 外扩草图 2/3）
标题：文字实体最小外框
适用：文字（字母）实体的最小外框，如检测文字位置的检具；CATIA V5 零件（后盖外板曲面、后盖上沿字母排列方向的参考曲线、字母实体在同一零件中）；检具设计中定位字母的检测框
调用链：
1. 读取输入：catia_get_selection / Kbe.PickField + Kbe.MultiPickField → 后盖曲面 panel、参考曲线 reference、字母实体 solids（Body 或 Body 中的特征）、垂直于文字的方向 normal（直线、平面，可选）
1a. 后盖曲面：设计师在实体上选的多个面，先逐个提取再接合成一个曲面（Kbe.Join / catia_gsd_join 遇到实体上的面会自动逐个提取）；不要把选中的面直接接合。接合后可以把面积和所选各面之和对比，只作提示：相差超过 5% 时提醒设计师检查是否漏选、重复选或有重叠，不要因为面积不等中断（接合会合并、修补边界，面积本来就略有差别；测量失败时也只记日志）。上一步翻边支撑有截断平面（name_CPZ / name_CPY）时，用同样的平面截断这个后盖曲面（SplitKeeping，保留字母所在一侧）
1b. 先做平面：给了垂直于文字的方向 normal 时，经过字母重心沿 normal 做无限长直线（TextNormalAxis；设计师选的方向线是有限长的，直接用会碰不到后盖：Kbe.AddLineInfinite / catia_gsd_line_pt_dir(infinite=true)），与后盖曲面求交点（TextNormalOnPanel），在交点处做后盖的切平面（TextTangentPlane）：这个切平面就是三个草图所在的平面，它的法向就是投影方向（设计师 12-23）。LettersExtent / FrameSketch / ProjectedFrame 传 normal 和 panel 参数即可，函数内部完成；交点或切平面做不出来（直线没有碰到后盖曲面）时，函数改用经过字母重心、垂直于 normal 的平面，并在日志中说明
2. 只读测量：catia_letters_extent(…, normal) / Kbe.LettersExtent(solids, panel, reference, normal) → 框中心（给了 normal 时为文字法线与后盖的交点，否则为字母重心在后盖上的投影）、该处后盖法向 n、方向 u（参考曲线切向去掉 n 分量）、v = n × u、四个方向的范围和框尺寸
3. 框线草图：catia_frame_sketch(solids, panel, reference, margin=0, offset=5, offset2=D, name, normal) / Kbe.FrameSketch(constructionSet, body, solids, panel, reference, normal, 0, 5, D, name) → 过框中心、垂直于 n 的同一平面上的闭合矩形草图：草图 1 name_Sketch1（框本身）、草图 2 name_Sketch2（四边各外扩 offset，工具输入默认 5 mm）；如果给了第二个外扩距离 D，再建草图 3 name_Sketch3（在草图 2 的基础上四边各再外扩 D，D=0 时只建前两个）；草图平面 name_Plane 放在构造几何集并隐藏
3a. 草图投影到后盖（需求要投影的草图 2 / 3）：Kbe.ProjectAlong(geoSet, 草图, 后盖曲面, 草图平面的法向（name_Plane 或 n）, 名称) / catia_gsd_project(element=草图, support=后盖, direction=n)：整个草图一次投影，不要逐条边投影；CATIA 不直接投影草图，函数会先把草图变成空间曲线（Kbe.SketchToCurve / catia_gsd_sketch_to_curve → 草图名_Curve）再投影；投影结果不闭合或建不出来时保留（停用）供设计师检查，不要删除
4. 投影框线（只在明确要贴合后盖的线时）：catia_projected_frame / Kbe.ProjectedFrame(solids, panel, reference, margin, name) → 矩形四边沿 n 投影到后盖上：name_U1 / name_U2 / name_V1 / name_V2
要点：
- 有垂直于文字的方向时一定先做平面（后盖在文字法线交点处的切平面）再算框、再投影；草图投影到后盖曲面时沿切平面的法向投影。
- 文字法线和后盖求交一定用无限长直线（任务 51）。
- 框方向取参考曲线在字母中心附近的切向（参考是直线或直边时直接用它的方向），不按整车 Y 向摆正；参考曲线不能与后盖法向平行。
- 框的范围用远处平面到实体的最小距离求得，包含整个实体（不是包围盒近似）。
- 字母给 Body 里的特征（如 Solid.1）时取所在的 Body；字母和后盖不在同一零件时先 catia_copy_to_component 复制。
- 需要的结果是平面上的草图 1 和草图 2；有第二个外扩距离 D 时加草图 3；默认不做投影曲线。
- 草图 2 的外扩距离没有指定时用 5 mm；草图 3 必须指定 D 才建（D > 0），且必须先有草图 2（offset > 0）。
- 同一个名称前缀只建一次；要另一组外扩距离时换名称。
- 过程数据（构造元素）保留并隐藏，不删除；建不出来的元素保留并停用，供设计师查看原因。
