# Windows 部署

## 服务器（Windows Server 2019/2022）

| 组件 | 版本 | 说明 |
|---|---|---|
| Python | 3.11 / 3.12（64 位） | 平台后台 |
| PostgreSQL | 16 + pgvector | 业务数据、向量、工作流状态。pgvector 在 Windows 上需要用 VS Build Tools 执行 `nmake /F Makefile.win` 编译安装 |
| WinSW | 3.x | 把 kbe-server 注册为 Windows 服务 |
| Caddy 或 IIS + ARR | — | HTTPS 和 WebSocket 反向代理（IIS 需要启用 WebSocket 协议功能） |
| Node.js | 20+ | 只在构建前端时需要 |

步骤：

1. 创建数据库：
   ```sql
   CREATE DATABASE kbe;
   CREATE USER kbe WITH PASSWORD '...';
   GRANT ALL ON DATABASE kbe TO kbe;
   ```
   然后在 kbe 库中由超级用户执行 `CREATE EXTENSION vector;`。
2. 运行 `deploy\windows\install-server.ps1`，按提示编辑 `D:\KBE\server\.env`（模板见 `env.example`）。
3. 把 `WinSW-x64.exe` 复制为 `D:\KBE\server\kbe-server.exe`，再次运行安装脚本完成服务注册。
4. 配置 Caddy（`Caddyfile`）或 IIS 反向代理到 `127.0.0.1:8080`。
5. 导入正式的 API 库：`kbe-admin import-api D:\KBE\data\api_v5r34.json`（见 M0 清单第 3 节）。
6. 导入已有的 KBE 代码和规范：`kbe-admin ingest D:\KBE\corpus\code --kind code`、`kbe-admin ingest D:\KBE\corpus\rules --kind rule`。

备份：PostgreSQL 用 `pg_dump` 定时备份；同时备份 `D:\KBE\data`（发布的工具文件）。

## 设计师电脑

前提：已安装 CATIA V5R34，并已注册为 COM 服务器（`cnext.exe /regserver`）。

**推荐方式（IT 统一分发）**：打包成单个 exe，不需要在用户电脑上安装 Python。

```bat
pip install pyinstaller ..\..\catia-mcp .
pyinstaller --onefile --name kbe-bridge --collect-submodules catia_mcp --collect-submodules mcp --hidden-import win32com.client pyinstaller_entry.py
```

打包后，exe 的 `kbe-bridge.exe mcp` 子命令就是 catia-mcp 本身，Bridge 会自动用它启动 catia-mcp。

配置文件位于 `%APPDATA%\KBE\bridge.toml`（用 `kbe-bridge init-config` 生成），令牌在平台“执行节点”页面创建。开机自启可以放入“启动”文件夹，或者由 IT 通过计划任务配置“用户登录时运行”。

**试点方式**：运行 `deploy\windows\install-bridge.ps1`。
