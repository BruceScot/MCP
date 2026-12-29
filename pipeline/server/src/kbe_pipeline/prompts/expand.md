平台的知识库只支持关键词检索，资料多为英文 CATIA API 文档、VBA/C# 代码和中文规范。请把下面的需求转换成检索用的关键词。

## 需求
{text}

输出 JSON：
- keywords：10~20 个检索词，中文术语和对应的英文术语都要有（如 “几何集”“HybridBody”“点”“Point”），以及 CATIA 工作台/特征名称。
- apis：你认为会用到的 CATIA Automation 接口或成员名（如 HybridShapeFactory.AddNewPointCoord、Parameters.CreateDimension），可以是猜测，平台会到 API 库中核对。
