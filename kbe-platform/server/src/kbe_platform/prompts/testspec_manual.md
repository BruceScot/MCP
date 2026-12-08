## 测试方式：手动（设计师判断）
平台按 setup 新建测试模型，再以交互方式启动程序，由设计师在 CATIA 中操作并给出结论，平台不做自动判断。因此：
- 只需给出 setup（建出程序需要的测试对象，名称清楚，便于设计师在对话框中选用）和 inputs（对话框的预填值，Kbe.PickField 的输入写 setup 建出的对象名）。
- assertions 只写一条 macro_ok；scenarios、manual_checks 留空，reopen 为 false。
