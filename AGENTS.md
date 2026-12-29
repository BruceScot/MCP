# AGENTS.md

本文件是项目开发规则的唯一正文，所有 AI 开发工具和开发者共用；`CLAUDE.md` 只引用本文件，不要在那里另写规则。

本仓库分四个文件夹，每人只改自己的：`platform/`（平台：账号、节点、发布、Bridge、网页框架、部署）、`pipeline/`（流水线、知识库、提示词、设计助手、向量服务、评测）、`shared/`（两边共用：配置、数据库表、大模型调用、技术栈接口、网页公共部分，由平台负责）、`stacks/`（技术栈：`stacks/catia/` 含 catia-mcp（`mcp/`）、CATIA 技术栈包（`stack/`：KBE 函数库、运行时、规则、术语表、模块卡片）、POC 脚本；`stacks/teamcenter/` 同理）。文档在 `docs/`。负责人和调用规则见 `docs/ARCHITECTURE_SPLIT.md`。
第一部分是通用的编码行为准则，第二部分是本项目的约定（知识放在哪里、怎样改，见“知识架构”一节）。两者冲突时以第二部分为准。

---

## 第一部分：通用准则

Behavioral guidelines to reduce common LLM coding mistakes.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

### 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

### 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

### 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

### 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

---

## 第二部分：本项目约定

### 沟通
- 与用户的对话、文档（`docs/*.md`、README）用**中文**；代码、注释、提交信息用英文。
- 不确定的现场事实（CATIA 行为、CHM 格式、宏编码、GPU 显存）不要猜：写进 `docs/M0_POC.md` 或 `docs/RAG.md` 第 8 节的待验证清单。

### 范围与约束（改动前先对照）
- 后台部署在 **Windows**；当前是单台 Windows 电脑演示（`kbe-local`，SQLite，HTTP，无反向代理）。以后接 nginx、PostgreSQL、Teamcenter 2412。
- **不依赖公司 AI 资源**（MaaS、公司 RAG、Agent 平台）；它们只能通过配置接入（OpenAI 兼容接口 / MCP），代码不能假设它们存在。
- 大模型只按“能力中等、只有 `/chat/completions`”设计：**不依赖 function calling、guided decoding**（工具调用由 `kbe_shared/llm/tools.py` 模拟，结构化输出靠 Prompt + Pydantic 校验 + 重试）。
- CATIA 许可证在设计师电脑上，由设计师手动启动；平台只通过 Bridge → catia-mcp 操作 CATIA。CAA 暂不做。
- 生成语言：CATScript、VBA、C#（C# 5）、VB.NET。
- 暂不对接 Git 服务和 SSO（`api/deps.py: current_user` 是将来的接入点）。

### 代码结构（新功能放在对应模块里，不另起炉灶）
- 后台分三个包：`kbe_shared` 不 import 另外两个；`kbe_platform` 不 import `kbe_pipeline`，只通过 `plugin.py` 定义的方法调用它；`kbe_pipeline` 只 import `kbe_platform.interface`。需要新的跨包调用时，先把它加进 `interface.py` 或 `plugin.py`，并告诉对方。网页同理：平台只在 `platform/web/src/plugins.ts` 引入 `pipeline/web`，公共部分用 `@shared/…`。`shared/server/tests/test_boundaries.py` 检查。
- 权限按功能判断，不按角色：用 `require("权限名")` / `can(...)`，权限名和角色的对应关系只写在 `kbe_platform/permissions.py`（`platform/server/tests/test_permissions.py` 检查）。
- 只通过 entry point 找技术栈（`kbe_shared/stacks.py`）；技术栈包只能 import `kbe_shared.sdk`；其他包不 import 技术栈包和 catia-mcp。CATIA 的函数库、运行时、规则等文件放 `stacks/catia/stack/src/kbe_stack_catia/assets/`，平台用 `stacks.asset("…")` 读取。
- 工作流阶段：`pipeline/server/src/kbe_pipeline/workflow/stages.py`；检索上下文组装：`workflow/context.py`。
- 知识库与检索：`kb/service.py`（检索管道）、`kb/textindex.py`（BM25）、`kbe_shared/textterms.py`（分词、术语表）；设计见 `docs/RAG.md`。
- 代码检查：`codecheck/`（VBA 静态检查、.NET 预检查、语言注册表 `languages.py`）。
- Prompt：`pipeline/server/src/kbe_pipeline/prompts/*.md`（可用 `KBE_PROMPT_DIR` 覆盖）；不要把 Prompt 写死在代码里。
- 新增 KBE 函数和 catia-mcp 工具默认两边一起加；建模类函数 / 工具要同时提供对应的查询（读回参数和几何）函数 / 工具。
- **设计助手能做到的，KBE 也要能做到，而且方法一致**：设计师先用设计助手（catia-mcp）试通一个做法，再让流水线照它生成 KBE 程序。所以同一件事的 catia-mcp 工具和 Kbe 函数要用相同的输入、相同的算法和判断（例如朝哪一侧、保留哪一侧）、相同的过程元素名称和日志说明；文档字符串互相写明对应关系（“与 catia-mcp 的 xxx 方法相同” / “Same method as Kbe.Xxx”）。改了一边的做法，另一边同一次提交里一起改。
- 数据库只做“新增可空列”的轻量升级（`db.py: _add_missing_columns`）；改名、改类型、非空列需要 Alembic 迁移，先和用户确认。

### 知识架构（每条知识只写在一处）

| 层 | 内容 | 位置 | 不应包含 |
|---|---|---|---|
| 项目开发规则 | 怎样改代码、改知识、做验证 | 本文件 | CATIA 建模细节 |
| CATIA KBE 规则 | 所有需求通用的建模约定，程序和设计助手共用 | `stacks/catia/stack/src/kbe_stack_catia/assets/rules/rules_catia.md`；.NET 函数库用法 `dotnet/rules_dotnet.md`；各语言的 `rules_*.md`、`coding_rules.md` 只写语法 | 某个配方的步骤 |
| 配方 | 需要多次调用、有先后顺序和数据传递的一项功能 | `assets/knowledge/recipe/*.md` | 通用规则、函数内部原理、历史记录 |
| 函数 / 工具说明 | 一次调用的用途、输入、输出、副作用 | `dotnet/kbe_lib.json`；catia-mcp 工具的 docstring 和参数说明 | 业务流程 |

- **放哪一层**：能由函数保证的写进函数；能自动检查的写成测试；剩下的才写成规则。调用一次就能完成的写进函数 / 工具说明，要多次调用的才写成配方。函数内部步骤写在 `stacks/catia/stack/docs/recipe_internals/`，不进提示词。
- **冲突时的顺序**：用户本次的明确要求 > CATIA KBE 规则 > 配方 > 参考程序。
- **规则格式**：编号（G 通用，P 只用于程序）、规则、理由、保证（函数 / 检查 / 约定）。编号不重复使用，删掉的编号不再分配。规则只写已经实现的行为，计划中的写进文档。只出现过一次、换个需求不一定成立的问题先不写成规则。
- **配方格式**：标题、适用、不适用、输入、输出、使用说明、调用链、检查，顺序固定。输入每行“名称｜类型｜必选/可选｜说明”，输出每行“名称｜类型｜可见/隐藏｜用途”；调用链每步同时写程序（Kbe 函数）和设计助手（catia-mcp 工具）的写法。**配方互相独立**：不写别的配方的名称，不写“接在……后面”，不为“把几个配方串起来”另写配方；怎样组合由大模型按规则 G02 决定，所以输入、输出的类型和说明要写到不看别的配方也能判断怎样接。停用的配方放 `stacks/catia/stack/docs/retired_recipes/`。
- **使用说明格式**（配方调用链用到的函数和工具必须写全，其他的在修改时补）：Kbe 函数写“用途、不用于、输入、输出、反方向（有方向时）、位置、报错、对应”；catia-mcp 工具的 docstring 写“Use、Not for、Output、Other side（有方向时）、Placed in、Errors、Same method as Kbe.Xxx”，输入写在参数说明里。
- **元素位置、命名、显示、刷新**按规则 G07～G10、G13，由 `KbeLib.cs` 的 RunBody / RunGeo / ProcessSet / RunSketches 和 catia-mcp 的 `core/containers.py` 实现；新函数和工具走这些入口，不自己建几何体或几何图形集。
- **测试反馈流程**：现场日志 → 找到原因属于哪一层 → 先改函数，函数解决不了再改说明、配方或规则 → 加回归测试 → 同一次提交完成。只在真实 CATIA 中能确认的写进 `docs/M0_POC.md`。
- `pipeline/server/tests/test_knowledge_format.py` 检查规则、配方和使用说明的格式，函数名和工具名是否存在，配方是否互相引用；改知识后必须通过。

### Windows 与编码（踩过的坑，必须遵守）
- `.ps1` 文件保存为 **UTF-8 with BOM**；`.bat` / `.cmd` 只用 **ASCII**。
- 读取 TOML / JSON 用 `utf-8-sig`。
- CATScript / VBA 中循环结束只写 `Next`，不要写 `Next i`（CATIA 脚本引擎不接受）。
- 访问本机服务的 HTTP 客户端要考虑系统代理（`netutil.py`、`trust_env=False`）。

### 验证（声称完成之前）
```bash
# shared/server、platform/server、pipeline/server 各跑一次：
cd pipeline/server && ruff check src tests && ruff format --check src tests && pytest -q
cd platform/bridge && pytest -q
cd pipeline/embed && pytest -q
cd stacks/catia/mcp && pytest -q
cd stacks/catia/stack && ruff check . && ruff format --check .    # stacks/teamcenter/stack 同理
cd platform/web && npm run build        # 含 vue-tsc 类型检查
```
- 修改检索（分词、切分、融合、术语表、增强、模型）时，**先后各跑一次检索评测**（`pipeline/server/tests/test_rag_eval.py` 或 `pipeline/eval/rag_eval.py`），并在 `docs/RAG.md` 第 7 节记录前后数字；对着评测用例调出来的提升要注明“偏乐观”。
- 修改工作流时，`pipeline/server/tests/test_e2e.py`（真实 HTTP + WebSocket + Bridge + 模拟 CATIA）必须通过。
- 改了页面要构建并截图看一眼（浅色 / 深色）；目前没有手机使用场景，不检查手机宽度。
- 真实 CATIA、真实 GPU 模型在本环境无法验证：明确说明“只用模拟器 / 替身模型验证过”。

### 新增配置项
- 只有用户提出、或部署环境确实不同时才加配置项；能用常量就用常量。
- 新配置项要同时更新：`config.py`、`platform/deploy/windows/env.example`（服务器）或 `local.py` 的 toml 模板（本地版）、相关文档。

### 提交
- 在指定的开发分支上提交；提交信息不写模型名称。
- 不提交 `.env`、密钥、`node_modules`、`web/dist`、数据库文件。
