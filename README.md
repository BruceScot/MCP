# MCP

Model Context Protocol 服务器与基于它的 KBE 智能开发平台。

| 子项目 | 说明 |
|---|---|
| [platform](platform/) | 平台：账号、执行节点、工具发布、系统设置、KBE Bridge、部署、网页框架。本地版只需一个大模型 API（`kbe-local`） |
| [pipeline](pipeline/) | 流水线和知识库：需求 → 代码（CATScript / VBA / C# / VB.NET / catia-mcp 工具）→ CATIA 运行验证 → 发布；RAG、提示词、设计助手、向量服务 |
| [shared](shared/) | 平台和流水线共用：配置、数据库表、大模型调用、技术栈接口、网页公共部分 |
| [stacks/catia](stacks/catia/) | CATIA 技术栈：`mcp/` catia-mcp（CATIA V5 R34 的 MCP 服务器，Python，COM Automation）；`stack/` KBE 函数库、运行时、编码规则、术语表、模块卡片；`poc/` 现场验证脚本 |
| [stacks/teamcenter](stacks/teamcenter/) | Teamcenter 技术栈：`mcp/` teamcenter-mcp（Java）；`stack/` Java 运行库和规则；`poc/` SOA 接口清单 |

[docs](docs/) 是全部文档。目录划分、负责人和依赖规则见 [docs/ARCHITECTURE_SPLIT.md](docs/ARCHITECTURE_SPLIT.md)。

## 本地版（单台 Windows 电脑）

所有操作都在本文件夹中完成：

| 文件 / 文件夹 | 用途 |
|---|---|
| `install-local.bat` | 安装（在本文件夹中建 `venv`、安装平台、构建前端、生成 `kbe-local.toml`） |
| `check-local.bat` | 检查大模型接口 |
| `start-local.bat` | 启动平台（先启动 CATIA；`start-local.bat --fake-catia` 使用 CATIA 模拟器） |
| `kbe-local.toml` / `models.toml` | 配置（安装时生成 / 复制 `models.example.toml`），不提交到 Git |
| `data\`、`work\`、`logs\` | 数据库和发布物、测试工作目录、运行日志 |

详见 [docs/LOCAL_MODE.md](docs/LOCAL_MODE.md)。
