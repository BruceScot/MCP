# teamcenter-mcp

面向 KBE 平台的 **Teamcenter MCP 服务器**（Java 11，无第三方依赖），通过 Teamcenter **SOA Java 客户端**（2412）访问 Teamcenter。协议是 MCP over stdio（每行一条 JSON-RPC），由 KBE Bridge 启动，用法和 catia-mcp 一样。

> 当前状态：只在**模拟器**（`fake-soa`）上验证过。真实 SOA 库的类名、方法签名以现场 `TcSoaInventory` 盘点结果为准（见 `kbe-platform/docs/TEAMCENTER_M0.md`）。所有 SOA 调用都集中在 `SoaBackend.java`，现场有差异时只改这一个文件。

## 工具

| 工具 | 级别 | 说明 |
|---|---|---|
| `tc_status` | read | 登录（如需要）并报告连接信息（不含密码） |
| `tc_list_queries` | read | 列出保存的查询 |
| `tc_query` | read | 执行保存的查询：`query`、`entries{条目: 值}`（支持 `*` `?`）、`max`、`properties[]` |
| `tc_find_item` | read | 按 Item ID 查找（用配置的查询，默认 “Item ID”） |
| `tc_get_properties` | read | 按 UID 读属性 |
| `tc_create_item` | write | 创建 Item + 首个版本（放到测试文件夹或用户 Home），并记入“已跟踪”清单 |
| `tc_delete_objects` | write | **只能删除已跟踪的对象**（本服务创建的），其他 UID 一律拒绝 |
| `tc_list_tracked` | read | 已跟踪的 UID |
| `tc_run_program` | macro | 运行编译好的 KBE Java 程序（工作目录内的 classes 目录或 jar），返回退出码和日志 |

`_meta` 中的 `teamcenter-mcp/group`、`teamcenter-mcp/tier` 与 catia-mcp 的含义相同。

## 生成程序的运行方式

`tc_run_program` 执行：

```
java -cp <程序>;<TC_MCP_SOA_LIBS>\* KbeMain <log> <k=v;k=v>
```

- 程序自己登录：账号通过子进程环境变量 `KBE_TC_HOST / KBE_TC_USER / KBE_TC_PASSWORD / KBE_TC_GROUP / KBE_TC_ROLE` 传入。**代码里不出现账号密码。**
- 日志格式与 CATIA 程序相同：`START`、`STEP`、`RESULT k=v`、`MESSAGE`、`ERROR step=[..] ...`、`END OK`。
- 程序新建对象时写 `CREATED <uid>`，这些对象会进入已跟踪清单，测试后可以用 `tc_delete_objects` 清理。

## 配置（环境变量，或 `TC_MCP_CONFIG` 指向的 properties 文件，键名去掉前缀并小写）

| 变量 | 默认 | 说明 |
|---|---|---|
| `TC_MCP_HOST` | `http://localhost:7001/tc` | Teamcenter Web Tier 地址 |
| `TC_MCP_USER` | — | 测试账号 |
| `TC_MCP_PASSWORD_FILE` | — | 存密码的文件（推荐，只让节点用户可读）；或 `TC_MCP_PASSWORD` |
| `TC_MCP_GROUP` / `TC_MCP_ROLE` / `TC_MCP_LOCALE` | 空 | 登录组、角色、语言 |
| `TC_MCP_SOA_LIBS` | — | SOA 客户端 jar 所在目录（`tc_run_program` 需要） |
| `TC_MCP_WORKDIR` | `~/kbe-tc-work` | 工作目录：程序、日志、已跟踪清单都在这里 |
| `TC_MCP_TEST_FOLDER_UID` | 空 | 新建对象放到这个文件夹（建议在测试环境建一个专用文件夹） |
| `TC_MCP_ITEM_QUERY` / `TC_MCP_ITEM_QUERY_ENTRY` | `Item ID` / `Item ID` | `tc_find_item` 用的查询和条目名（中文环境可能不同） |
| `TC_MCP_JAVA` | 当前 JVM | 运行生成程序的 java |
| `TC_MCP_TIMEOUT_S` | 600 | `tc_run_program` 默认超时 |
| `TC_MCP_FAKE_STORE` | 空 | 设置后使用模拟器（开发 / 演示用） |

## 构建与自检

```bat
build.cmd D:\Siemens\Teamcenter\soa_client\java\libs
```

不带参数时针对模拟器编译。然后在节点上验证登录：

```bat
java -cp dist\teamcenter-mcp.jar;D:\Siemens\Teamcenter\soa_client\java\libs\* kbe.tcmcp.Main --check
```

输出 `OK` 表示登录、查询列表都正常。KBE Bridge 的 `mcp_command` 用同样的命令（去掉 `--check`）。

## 模拟器

`fake-soa/` 是一个最小的 SOA 客户端替身：类名、方法与真实库一致（按文档假设），数据存在一个 properties 文件中（`TC_MCP_FAKE_STORE`）。它用于在没有 Teamcenter 的电脑上跑通平台的全流程，**不代表真实服务器行为**（例如权限、工作流、类型约束都没有模拟）。
