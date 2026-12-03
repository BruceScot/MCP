# Teamcenter 2412 M0 验证清单（SOA 开发）

平台要从“只支持 CATIA”扩展到多个技术栈，第二个技术栈是 Teamcenter 2412。在改平台代码之前，先在测试环境中确认下面这些事实。结论决定 teamcenter-mcp 用什么技术实现、生成的程序在哪里运行、怎样自动验证，然后再做平台的“技术栈插件化”重构（P0）。

请依次验证，把结果写在每一项后面（版本号、截图、报错原文都有用）。

## 0. 已确定的方向

| 事项 | 决定 |
|---|---|
| Teamcenter 先做哪类开发 | **SOA 客户端程序**（批量处理、导入导出、报表之类）。ITK、BMIDE、Active Workspace 以后再说 |
| 测试环境 | 有，可以用来自动测试 |
| 顺序 | 先完成本清单，再做平台重构（技术栈插件化，CATIA 行为不变） |
| 本体论（Ontology） | **暂不引入**。术语表按技术栈分开即可；跨系统的“概念模型”留作以后的选项（跨系统需求变多、语义复盘中映射错误增多时再考虑） |

## 1. 环境与资料

- [ ] Teamcenter 版本和补丁（2412 + ？）。测试环境与生产环境的版本是否一致。
- [ ] SOA 客户端套件：在安装介质或服务器上的位置，其中 .NET 客户端 DLL 所在目录（下文称“bin 目录”）。
- [ ] 测试环境的连接地址和方式：直接连 Web 层（HTTP / HTTPS 地址），还是通过 TCCS。平台服务器和执行节点的电脑能否访问这个地址（代理、防火墙）。
- [ ] 测试账号、组、角色。一次登录是否占用许可证；同时登录的数量是否受限（自动测试会频繁登录）。
- [ ] 公司内部已有的 SOA 程序和开发规范（例如登录方式、日志、错误处理的约定）。

## 2. API 清单（不需要连接服务器）

用 `kbe-platform/poc/teamcenter/TcSoaInventory.cs` 导出 SOA .NET 客户端的全部公开接口。它通过反射读取 DLL，编译时不需要引用 Teamcenter 的 DLL：

```bat
C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /out:TcSoaInventory.exe TcSoaInventory.cs
TcSoaInventory.exe "<bin 目录>" tc_soa_api.json
```

- [ ] 控制台输出：成功加载和无法加载的 DLL 数量；各命名空间的类型数量；`Connection`、`ICredentialManager`、`SessionService`、`DataManagementService`、`SavedQueryService` 在哪个命名空间。
- [ ] `tc_soa_api.json` 中各 DLL 的 `framework`（目标框架），例如 `.NETFramework,Version=v4.8`。**如果目标是 .NET（Core）或 .NET Standard 2.x，平台现有的 C# 5 / csc.exe 编译路线不能直接用**，需要换编译器，请记下来。
- [ ] 把 `tc_soa_api.json` 发回或放到平台服务器上。它是将来 Teamcenter 知识库“API”类资料的来源，作用和 CATIA 的类型库导出一样。

## 3. 跑通一个 C# SOA 程序

用 SOA 客户端套件自带的 .NET 示例（如果有），或者公司已有的一个简单程序，在测试环境中跑通：

- [ ] 用 csc.exe（C# 5）能否编译。不能的话，记录需要的编译器或 .NET 版本。
- [ ] 登录、登出；读取用户主文件夹；执行一个已保存的查询；读取对象属性。
- [ ] 在测试文件夹中创建一个 Item，读回它的属性，然后删除。
- [ ] 记录耗时：登录用时、单次调用的大致延迟。这决定自动测试一轮要多久。
- [ ] 程序需要哪些运行条件：DLL 放在哪里、配置文件、环境变量、证书（HTTPS）。

## 4. teamcenter-mcp 的实现方式

teamcenter-mcp 准备像 catia-mcp 一样用 Python 写，通过 pythonnet 调用 SOA .NET 客户端。先用 `kbe-platform/poc/teamcenter/tc_pythonnet_check.py` 检查风险最大的部分（不需要连接服务器）：

```bat
pip install pythonnet
python tc_pythonnet_check.py "<bin 目录>"
```

- [ ] 输出 `RESULT: OK`：DLL 能加载，命名空间能在 Python 中导入，Python 类能实现 `ICredentialManager` 接口。（本仓库只在 Linux + Mono 上用模拟 DLL 验证过这个脚本。）
- [ ] 在第 2 节的 API 清单基础上，用 Python 实现登录并读取一个对象的属性（可以由我写好脚本，现场运行）。
- [ ] 如果 pythonnet 路线不顺，备选方案按顺序为：
  1. 用 C# 写一个很薄的外观 DLL（登录、查询、读写属性），Python 只调用它的几个简单方法；
  2. teamcenter-mcp 整体用 C# 或 Java 编写（需要另外评估 MCP SDK 对 .NET / Java 版本的要求）。

## 5. 自动验证的前提：测试数据隔离和清理

平台验证 CATIA 程序时，测试模型可以随意修改；在 Teamcenter 中需要先定好规则：

- [ ] 专用测试文件夹或项目；测试对象统一使用名称前缀（例如 `KBE_TEST_`）。
- [ ] 测试账号能否删除自己创建的对象（Item、版本、数据集、关系）。哪些情况删不掉：已发放、在工作流中、被引用。
- [ ] 删不掉的数据怎么处理：定期清理脚本，还是测试环境定期恢复。
- [ ] 多个任务同时测试时会不会互相影响（同名对象、同一个查询结果）。
- [ ] 生成的程序在哪里运行：平台服务器上的执行节点，还是设计师电脑上的 Bridge。前者不需要设计师在场，但需要服务器能访问测试环境。

## 6. 典型需求（用来评估效果）

请提供 3～5 个真实的 SOA 开发需求，每个写明输入、输出，以及怎样判断做对了。例如：

- 按查询条件批量修改一批版本的属性；
- 导出某个产品结构（BOM）的指定属性到 Excel；
- 批量创建 Item，并挂上指定类型的数据集。

## 7. 知识资料

- [ ] SOA API 参考文档的形式（HTML、CHM、PDF）和获取方式。
- [ ] BMIDE 数据模型能否导出（业务对象、属性、LOV），导出格式是什么。
- [ ] 内部的示例代码、编码规范、常见错误处理。

## 8. 验证之后

根据以上结果确定：teamcenter-mcp 的实现方式、生成程序的语言和编译方式、执行位置、测试数据规则。然后按下面的顺序推进：

1. **P0**：平台“技术栈插件化”重构，CATIA 是唯一的插件，行为不变（现有测试、端到端测试、检索评测数字都不变）。
2. **P1**：teamcenter-mcp 的只读工具（查询、读属性、展开 BOM）和 Teamcenter 助手（只读）。
3. **P2**：生成 Teamcenter SOA 程序，在测试环境中执行、断言、清理；导入 Teamcenter 知识资料，建立 Teamcenter 检索评测集。
