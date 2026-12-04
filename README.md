# MCP

Model Context Protocol 服务器与基于它的 KBE 智能开发平台。

| 子项目 | 说明 |
|---|---|
| [catia-mcp](catia-mcp/) | CATIA V5（目标 R34）MCP 服务器，Python，基于 COM Automation |
| [kbe-platform](kbe-platform/) | KBE 智能开发平台：需求 → 代码（CATScript / VBA / C# / VB.NET / catia-mcp 工具）→ CATIA 运行验证 → 发布。本地版只需一个大模型 API（`kbe-local`），正式版对接公司 MaaS 和 MCP 服务 |

## 本地版（单台 Windows 电脑）

所有操作都在本文件夹中完成：

| 文件 / 文件夹 | 用途 |
|---|---|
| `install-local.bat` | 安装（在本文件夹中建 `venv`、安装平台、构建前端、生成 `kbe-local.toml`） |
| `check-local.bat` | 检查大模型接口 |
| `start-local.bat` | 启动平台（先启动 CATIA；`start-local.bat --fake-catia` 使用 CATIA 模拟器） |
| `kbe-local.toml` / `models.toml` | 配置（安装时生成 / 复制 `models.example.toml`），不提交到 Git |
| `data\`、`work\`、`logs\` | 数据库和发布物、测试工作目录、运行日志 |

详见 [kbe-platform/docs/LOCAL_MODE.md](kbe-platform/docs/LOCAL_MODE.md)。
