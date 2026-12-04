# Teamcenter 2412 M0 验证清单（SOA 开发）

平台要从“只支持 CATIA”扩展到多个技术栈，第二个技术栈是 Teamcenter 2412。在改平台代码之前，先在测试环境中确认下面这些事实。结论决定 teamcenter-mcp 用什么技术实现、生成的程序在哪里运行、怎样自动验证，然后再做平台的“技术栈插件化”重构（P0）。

请依次验证，把结果写在每一项后面（版本号、截图、报错原文都有用）。

## 0. 已确定的方向

| 事项 | 决定 |
|---|---|
| Teamcenter 先做哪类开发 | **SOA 客户端程序，Java 技术栈**（批量处理、导入导出、报表之类）。不用 C#、Python。ITK、BMIDE、Active Workspace 以后再说 |
| teamcenter-mcp | **Java** 编写，只用 JDK（不依赖第三方库），通过 SOA Java 客户端访问 Teamcenter |
| 测试环境 | 有，可以用来自动测试 |
| 顺序 | 平台按“技术栈”调整（CATIA 行为不变），Teamcenter 部分先在模拟器上跑通；现场按本清单验证后再调整 |
| 本体论（Ontology） | **暂不引入**。术语表按技术栈分开即可；跨系统的“概念模型”留作以后的选项（跨系统需求变多、语义复盘中映射错误增多时再考虑） |

## 1. 环境与资料

- [ ] Teamcenter 版本和补丁（2412 + ？）。测试环境与生产环境的版本是否一致。
- [ ] SOA 客户端套件：在安装介质或服务器上的位置，其中 .NET 客户端 DLL 所在目录（下文称“bin 目录”）。
- [ ] 测试环境的连接地址和方式：直接连 Web 层（HTTP / HTTPS 地址），还是通过 TCCS。平台服务器和执行节点的电脑能否访问这个地址（代理、防火墙）。
- [ ] 测试账号、组、角色。一次登录是否占用许可证；同时登录的数量是否受限（自动测试会频繁登录）。
- [ ] 公司内部已有的 SOA 程序和开发规范（例如登录方式、日志、错误处理的约定）。

## 2. API 清单（不需要连接服务器）

用 `kbe-platform/poc/teamcenter/TcSoaInventory.java` 导出 SOA Java 客户端的全部公开接口。它通过反射读取 jar，编译时不需要 Teamcenter 的 jar：

```bat
javac TcSoaInventory.java
java TcSoaInventory "<SOA 客户端 java libs 目录>" tc_soa_api.json
```

- [ ] 控制台输出：jar 数量、公开类型数量、无法加载的类；**jar 需要的 Java 版本**（“newest class file version”）；`Connection`、`CredentialManager`、`SessionService`、`DataManagementService`、`SavedQueryService`、`StructureManagementService`、`ModelObject` 所在的包。
- [ ] 现场的 JDK 版本（`java -version`、`javac -version`）。teamcenter-mcp 按 Java 11 编写；如果 SOA jar 需要更高版本，以 jar 的要求为准。
- [ ] 把 `tc_soa_api.json` 发回或放到平台服务器上。它是将来 Teamcenter 知识库“API”类资料的来源，作用和 CATIA 的类型库导出一样。

## 3. 跑通 teamcenter-mcp 和一个 Java SOA 程序

teamcenter-mcp 的 Teamcenter 访问代码集中在 `teamcenter-mcp/src/main/java/kbe/tcmcp/SoaBackend.java`，生成程序使用的运行库在 `kbe-platform/server/src/kbe_platform/assets/java/`。这两处是按 SOA Java API 写的，**只在本仓库的 SOA 模拟器上编译和运行过**，需要在现场用真实 jar 编译并修正（构建方法见 `teamcenter-mcp/README.md`）：

- [ ] `build.cmd <SOA libs 目录>` 编译通过；编译错误原文发回（多半是类名、包名或方法签名与真实 API 不同）。
- [ ] `teamcenter-mcp --check`：登录、读取当前用户、登出。记录登录用时。
- [ ] 平台“Teamcenter 助手”中：列出已保存的查询、按 Item ID 查询、读取对象属性。
- [ ] 在测试文件夹中创建一个 Item，读回属性，然后删除（`tc_create_item` / `tc_get_properties` / `tc_delete_objects`）。
- [ ] 运行条件：连接地址格式（http://…/tc）、证书（HTTPS）、代理；一次调用的大致延迟。

## 4. 生成程序的运行方式

- [ ] 生成的程序在执行节点上用 `javac` 编译（类路径 = SOA jar），用 `java` 运行；登录信息由节点上的 teamcenter-mcp 配置在运行时提供，平台和程序代码里都没有密码。确认这种方式在现场可行（服务账号、密码存放位置）。
- [ ] 发布给使用者的程序如何运行：使用者自己的账号登录（运行时提示输入），还是固定服务账号。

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
