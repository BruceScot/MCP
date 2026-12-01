# KBE 智能开发平台

面向汽车设计行业的 CATIA V5R34 KBE 工具开发平台。设计师提交需求后，平台借助公司自建大模型（RAG + MCP），自动完成需求规格、代码生成、静态检查、**在设计师本机 CATIA 中运行和验证**、自动修复，再经人工评审后发布到工具库。

- 架构说明：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- 现场验证清单（真实 CATIA）：[docs/M0_POC.md](docs/M0_POC.md)
- Windows 部署：[docs/DEPLOY_WINDOWS.md](docs/DEPLOY_WINDOWS.md)

| 目录 | 内容 |
|---|---|
| `server/` | 平台后台（Python / FastAPI）：API、工作流引擎、模型网关、知识库、静态检查、节点网关、MCP 服务 |
| `bridge/` | KBE Bridge：设计师电脑上的桥接程序（连接平台 ↔ catia-mcp），内置 CATIA 模拟器 |
| `web/` | 前端（React + TypeScript + Ant Design + Monaco） |
| `eval/` | 回归评测 |
| `deploy/windows/` | Windows Server 和设计师电脑的部署脚本 |

## 本地体验（不需要 CATIA，也不需要大模型）

使用 Fake 模型和 CATIA 模拟器，可以完整走一遍流程：

```bash
python -m venv .venv && . .venv/bin/activate        # Windows：.venv\Scripts\activate
pip install -e "../catia-mcp" -e "server[dev]" -e "bridge[dev]"
(cd web && npm install && npm run build)

# 终端 1：平台
KBE_LLM_PROVIDER=fake KBE_WEB_DIST=web/dist KBE_MACRO_ENCODING=utf-8 kbe-server --port 8080
```

打开 http://127.0.0.1:8080 →“执行节点”→ 创建令牌，然后写一个 `bridge.toml`：

```toml
server_url = "ws://127.0.0.1:8080/ws/bridge"
token = "kbe_..."
workdir = "./kbe_work"
consent = "auto"
fake_catia = true
```

```bash
# 终端 2：Bridge（连接模拟 CATIA）
kbe-bridge run --config bridge.toml
```

在“提交需求”页面点击“填入示例”并提交，然后依次确认规格，等待自动测试通过，最后评审发布。在页面上可以看到：第 1 版代码因为“对象赋值缺少 Set”没有通过静态检查，第 2 版自动修复后通过；测试在模拟 CATIA 中运行，所有断言通过；最后发布出 `.CATScript`、`.bas` 和 `README.md`。

接入真实环境时：把 `KBE_LLM_PROVIDER` 设为 `openai` 并配置模型地址（见 `deploy/windows/env.example`），Bridge 去掉 `fake_catia`，并按 [M0 清单](docs/M0_POC.md) 完成验证。

## 测试

```bash
(cd server && pytest)      # 单元测试 + 端到端测试（真实 HTTP、WebSocket、Bridge、模拟 CATIA）
(cd bridge && pytest)
(cd ../catia-mcp && pytest)
```

## 常用命令

| 命令 | 作用 |
|---|---|
| `kbe-server --host 127.0.0.1 --port 8080` | 启动平台 |
| `kbe-admin init-db` | 建表并初始化知识库（样例 API、函数库、代码约定） |
| `kbe-admin export-typelib --catia <win_b64> --out api.json` | 在装有 CATIA 的电脑上导出 R34 类型库 |
| `kbe-admin import-api api.json` | 用导出的类型库替换 API 库（启用严格 API 校验） |
| `kbe-admin ingest <目录> --kind code` | 批量导入历史 KBE 代码或文档 |
| `kbe-admin search "创建偏移平面"` | 在命令行中检索知识库 |
| `python -m kbe_platform.mcp_servers.kb` | 以 MCP 形式提供知识库（kb_search、kb_api） |
| `python -m kbe_platform.mcp_servers.code` | 以 MCP 形式提供代码检查（code_check、code_assemble） |
| `python eval/run_eval.py --user <有节点的用户>` | 回归评测（没有 CATIA 时加 `--no-catia`） |
