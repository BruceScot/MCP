# Windows 部署

> **演示阶段**：只在一台 Windows 电脑上运行本地版 `kbe-local`，不需要服务器、数据库服务和反向代理，见 [LOCAL_MODE.md](LOCAL_MODE.md)。
> 本文是多人使用时的部署方式。

## 服务器（Windows Server 2019/2022）

| 组件 | 版本 | 说明 |
|---|---|---|
| Python | 3.11 / 3.12（64 位） | 平台后台 |
| PostgreSQL | 16 + pgvector | 业务数据、向量、工作流状态。pgvector 在 Windows 上需要用 VS Build Tools 执行 `nmake /F Makefile.win` 编译安装 |
| WinSW | 3.x | 把 kbe-server 注册为 Windows 服务 |
| nginx（可选） | — | 以后需要 HTTPS 或统一入口时再加，示例见 `deploy/nginx/kbe.conf`。内网试点可以不用：平台直接提供 HTTP |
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
4. 对外访问方式二选一：
   - **内网 HTTP（试点）**：`kbe-server.xml` 默认 `--host 0.0.0.0 --port 8080`，在防火墙放行 8080。设计师的 Bridge 配置为 `server_url = "ws://服务器IP:8080/ws/bridge"`。注意令牌和代码会在内网中明文传输。
   - **nginx + HTTPS（正式）**：参照 `deploy/nginx/kbe.conf`（必须配置 WebSocket 转发和长超时），平台改为 `--host 127.0.0.1`，Bridge 改用 `wss://`。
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
