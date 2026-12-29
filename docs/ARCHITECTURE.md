# KBE 智能开发平台：架构说明

> 图形化的完整架构（含 KBE 函数库、catia-mcp 工具、数据表、接口）：`docs/architecture.html`，由 `docs/arch/gen_architecture.py` 从仓库内容生成，迭代后重新运行即可。

## 1. 目标与边界

设计师把 KBE 工具需求提交给平台，平台借助公司自建大模型（只用 RAG 和 MCP，不训练）完成以下流程：

**需求规格 → 实现方案 → 代码生成 → 静态检查 → 在设计师本机 CATIA 中自动运行和验证 → 自动修复 → 人工评审 → 发布到工具库**

第一期覆盖 VBA / CATScript 宏，以及基于 Automation 的 C# / VB.NET 程序。CAA 和 Teamcenter 的接入点已经预留，暂不实现。

平台有两种运行形态，代码相同，只是配置不同：
- **本地版**（`kbe-local`）：单机运行，只依赖一个大模型对话接口，见 [LOCAL_MODE.md](LOCAL_MODE.md)。
- **正式方案**：部署在 Windows Server 上，对接公司 MaaS 和 Agent 平台以 MCP 提供的服务。

## 2. 部署拓扑

```
设计师电脑（Windows）                       平台服务器（Windows Server）                    模型服务（GPU）
┌──────────────────────────┐   wss 出站    ┌───────────────────────────────────┐  HTTP   ┌──────────────────┐
│ CATIA V5R34（用户手动启动）│◄─COM─┐       │ nginx（可选：HTTPS、WebSocket）     │        │ LLM（OpenAI 兼容）│
│ KBE Bridge ──────────────┼───────┼──────►│ kbe-server（单进程）               │──────►│ Embedding / Rerank│
│   └ catia-mcp（stdio）────┼───────┘       │  ├ REST API + Web 前端             │        └──────────────────┘
│ 浏览器（平台 Web）          │               │  ├ 工作流引擎（状态机，存数据库）    │
└──────────────────────────┘               │  ├ 节点网关（Bridge 连接、MCP 隧道） │
                                           │  ├ 知识库服务（混合检索）           │
                                           │  └ 静态检查器 / 运行时组装           │
                                           │ PostgreSQL 16 + pgvector          │
                                           └───────────────────────────────────┘
```

**为什么用 Bridge 主动连接服务器**：CATIA 和许可证在设计师电脑上。服务器不能直接访问用户电脑（防火墙、IP 会变、安全审批都是问题），所以由 Bridge 主动建立 WebSocket 出站连接，服务器把 MCP JSON-RPC 消息通过这条连接转发给本机以 stdio 方式运行的 catia-mcp。这样 catia-mcp 不需要做任何修改，用户电脑也不需要开放任何端口。

## 3. 代码结构

| 目录 | 语言 | 作用 |
|---|---|---|
| `stacks/catia/mcp/` | Python | CATIA MCP 服务器（已有）。本期新增了 `macro` 安全级别和 `catia_run_macro` 工具 |
| `platform/server/`、`pipeline/server/`、`shared/server/` | Python 3.11+ / FastAPI | 后台，运行时是一个进程：平台（账号、节点、发布）、流水线（流水线、知识库、代码检查）、两边共用的部分。分工和调用规则见 [ARCHITECTURE_SPLIT.md](ARCHITECTURE_SPLIT.md) |
| `platform/bridge/` | Python | 本地桥接程序，另带一个 CATIA 模拟器（用于演示和测试） |
| `platform/web/` | TypeScript / Vue 3 / Element Plus | 平台前端，Monaco 编辑器打包在本地，不依赖 CDN |
| `pipeline/eval/` | Python | 回归评测 |
| `platform/deploy/` | PowerShell / XML / nginx | 本地版安装（`local/`）、Windows 服务器部署（`windows/`，WinSW）、反向代理示例（`nginx/`） |

后台模块：

| 模块 | 职责 |
|---|---|
| `llm/` | 模型网关（OpenAI 兼容接口）、**模型能力档案**（maas / small / medium / large 或自定义 JSON）、结构化输出（prompt / json_schema / guided_json）及校验失败重试、**工具调用（原生或平台模拟）**、Fake 模型；`agent.py`：Pydantic AI 适配层（见下文“Pydantic AI”） |
| `kb/` | 知识库：文档切分、关键词检索（API 标识符精确加权）、可选的稠密 / 稀疏向量检索、RRF 融合（权威度、使用反馈、语言加权）、API 卡片合并、重排（重排模型或大模型）、合并公司 RAG（MCP）的结果、审核、术语表、CATIA API 表、类型库导出 |
| `codecheck/` | 目标语言注册表；VBA/CATScript 词法分析与静态检查；C#/VB.NET 预检查、编译输出解析与 API 提示；Python Automation 程序的静态检查与组装（`pyauto.py`）；API 模型（继承关系、COM 后期绑定的向下查找）；运行时与函数库；交付物生成 |
| `nodes/` | Bridge 连接管理、MCP 客户端（基于隧道）、文件下发、远程编译、用户确认；外部 MCP 服务客户端（stdio / Streamable HTTP） |
| `workflow/` | 各阶段处理、状态机引擎、人工动作、测试断言验证 |
| `prompts/` | Prompt 模板（Markdown）。可以用 `KBE_PROMPT_DIR` 覆盖，调优时不需要发版 |
| `api/` | REST API 和 WebSocket |
| `mcp_servers/` | 把知识库和代码检查能力以 MCP 形式对外提供（kb-mcp、code-mcp） |

## 4. 工作流

```
spec ──► spec_review(人工) ──► approach(选型) ──► plan ──► generate ──► check ──► testspec ──► execute ──► review(人工) ──► publish ──► done
  ▲            │驳回                                    │  ▲          │  ▲         │                │驳回
  └────────────┘                                        ▼  │          ▼  │         ▼                ▼
                                                      repair ◄───────────┼─────────┴────────────────┘
                                                (超过 KBE_MAX_REPAIR_ROUNDS → needs_human)
```

- **运行前的代码复查**（`workflow/code_review.py`，Prompt `code_review.md`，用途名 `code_review`）：生成和每次修复得到代码后，先让大模型带着规格、方案、KBE 函数库、相关 API、代码约定（修复时还有这次要解决的失败）再读一遍代码，逐项核对：Kbe 函数和 CATIA 成员是否存在、参数个数和类型；规格的功能和验收标准是否都做了；循环边界、角度单位、方向、序号、空输入等逻辑；代码约定。只报告有依据的问题；没有问题回答“结论：通过”，有问题列出问题并给出修改后的完整代码。每个版本只复查一次，不循环；复查后的代码作为这一版保存（来源仍是生成 / 修复），发现的问题记在版本说明中（任务页“代码”标签显示），过程记录中有“代码复查”一条；复查前的代码在“追踪”中。复查出错或答非所问时按原代码继续；复查把修复改回已失败过的版本时不采用。**复查不能换实现方案**（任务 13：复查把设计师选定的 DMU 运动机构改成了直接改零件位置，之后的检查和测试都没发现）：Prompt 要求修改只在选定方案之内进行；方案本身做不到时回答“结论：方案不可行”和原因，平台不改代码（这一版照常保存，版本说明中写明），把原因记入选型讨论，任务停在“选型 · 待人工处理”，由设计师重新选择或说明做法。**不可行的结论保留**（任务 26：重新开始后结论丢失，同一方案又被选中，多花了三轮生成、测试和修复）：结论同时记入 `approach_reviews`（最近 5 条），重新开始、修改规格都不清除；选型时作为“以前的代码复查结论”交给模型，由它对照新规格判断是否仍然成立，仍成立的选项写 `infeasible`（原因），不能被推荐，页面标“复查认为不可行”，设计师选它要再确认一次。**修复后的复查看改动**：修复得到的代码复查时，除完整代码外还给出这次修复的 diff，要求重点核对改动和受改动影响的代码（修复前的版本已复查过；设计师手改的版本、改动超过约 12000 字符的重写仍完整复查）。目的是减少复查的推理量，复查仍然看得到完整代码。catia-mcp 工具需求不复查（它们在检查阶段用真实注册表和类型库核对）。任务 9 中修复几轮都在猜 `Kbe.LineAxis` 的参数个数、编造 `Kbe.GetElement`：修复 Prompt 原来没有 KBE 函数库清单，现在也加上了。
- **选型（approach，`stages.py: stage_approach`，Prompt `approach.md`）**：只用于 CATIA 上的 Automation 开发（CATScript / VBA / C# / VB.NET），其他语言直接进入方案。规格确认后，大模型结合检索到的函数库、R34 API、历史案例和可用的 catia-mcp 工具，给出 1~3 条实现路线（做法、用到的函数 / API、优缺点、需要确认的 API 或许可证）、推荐项、测试做法和核对工具，以及会影响选型的问题。
  - 只有一条合理路线、没有问题时直接按推荐继续（过程记录中可见），**不停下**；否则停在“选型 · 待人工处理”。任务页的选型卡片中，设计师可以回答问题或追问（`POST /api/tasks/{id}/approach/discuss`，大模型据此修订，可多轮），也可以选定一个方案并补充说明（`.../approach/choose`）。“跳过此阶段”按推荐继续。
  - **手动操作参考**（`stages.py: ensure_manual_ops`，Prompt `manual_ops.md`，用途名 `manual_ops`）：**可选，默认不生成**：提交需求时勾选“选型前生成手动操作参考”（`manual_ops`，存为任务的 `context.manual_ops_on`，同一需求新建任务时沿用）才会在选型前先问一次大模型“设计师在 CATIA 界面中手动怎样完成”：工作台和许可证、菜单命令、对话框中依次选什么、要事先准备的几何、对应的自动化对象（不确定的标明）。设计师反馈：直接问模型手动操作，回答基本正确；它能说明 API 调用需要什么（如旋转副要两个零件各有轴线和平面、勾选“角度驱动”对应角度命令），任务 14 正缺这些。结果存在 `context.manual_ops`，标为“模型知识，未验证”写进之后各阶段的系统 Prompt（选型、方案、生成、复查、修复），并说明对象名、方法名以函数库和 API 资料为准。任务页选型下方可展开查看、修改（`POST /api/tasks/{id}/manual-ops`）：停在选型时修改会按新内容重新选型；修改后标为“设计师修改过”。每份规格只问一次（讨论、重新选型不再问），重新生成规格时清空。出错时记一条过程记录，照常选型。
  - **现场知识进入选型**：选型单独检索知识库“规范”（不与案例争名额），Prompt 要求推荐项遵守规范中指定的模块和做法；选定方案中的 CATIA API（`接口.成员`，不含 `Kbe.`）会加入方案和生成代码阶段的 API 精确查找。例：知识库“规范”中写明“旋转校核用 DMU Kinematics（旋转副 + 角度命令驱动，每步做干涉）”，自动和手动模式都会按它选型（任务 8：没有这条知识时，模型选了直接改位置矩阵的路线）。
  - **DMU Kinematics 支持**：.NET 函数库新增 `Kbe.AddMechanism`（新建机构、固定件）、`Kbe.AddRevoluteJoint`（旋转副 + 角度命令）、`Kbe.DriveAngle`（按绝对角度驱动）、`Kbe.SaveInterference`（干涉对象留在产品中）；catia-mcp 新增只读工具 `catia_list_mechanisms`、`catia_list_clashes`，测试设计可用来核对工具建的机构和保存的干涉对象。真实 CATIA 上的接口细节待验证（`M0_POC.md`）。
  - **选型方式**（`context.approach_mode`，任务页“选型方式”，`POST /api/tasks/{id}/approach-mode`）：
    - 自动（默认）：如上，由大模型判断是否需要询问设计师。
    - 手动：选型 Prompt 追加 `approach_manual.md`，每个选项都写出用到的 CATIA 核心模块 / 工作台（`modules`，如 DMU 空间分析、装配设计、零件设计）和按顺序列全的工具；即使只有一条路线也停下，由设计师确认。
    - 只能在选型完成前修改（规格、规格确认、选型阶段且任务没有在运行）；停在选型时修改会重新选型。选定方案的模块也会写进之后各阶段的系统 Prompt。
  - **检查代码是否按选型实现**（`stages.py: _approach_issue`，C# / VB.NET / Python）：按选定方案“做法”（how）中写的 Kbe 函数核对（how 中没有函数时才看 tools；去掉 `Step`、`Arg`、`PickField`、`ActiveProduct` 这类日志、输入和取文档的函数）。“Kbe.A / Kbe.B”“Kbe.A（说明）或 Kbe.B”算二选一，“（备用：…）”中的函数不要求。缺一半以上（换了路线）按检查错误处理，进入修复；只缺个别辅助函数时只作为警告交给代码复查，不再为凑齐函数而修复（任务 34：修复为了通过检查加了无用的干涉检查）。
  - **选型函数用途核对**（`stages.py: _approach_misuses`，Prompt `approach_check.md`）：选型只看到函数名。选型回答后，平台把路线中用到的函数签名和说明交给模型核对一次，有“用途与签名不符”的（如用操作装配组件实例的 Kbe.CheckInterference 检查零件内曲面是否连通）就让选型按核对意见修订。需求是装配场景时装配和空间分析函数照常使用，不会被过滤；需求中写到的模块（“装配”“干涉”等）在后续阶段也保留完整函数条目。
  - 规格 Prompt 要求：需求原文指定了模块或做法（如“借助 DMU 运动机构”“核心功能使用 X”）时原样写进 rules，作为必须遵守的约束。
  - 选定的方案写在 `context.approach_choice`，通过系统 Prompt 进入之后的方案、生成代码、测试设计和修复（“按它实现和测试，修复时也不要换路线”）；测试设计还会拿到选型指定的核对工具的完整说明（任务 6：`catia_check_interference` 只出现在工具名单中，测试设计误以为不可用）。重新生成规格时选型清空、重新做。

- **方案必须落实规格的每条功能**：方案 Prompt 按编号列出规格 behaviour，每个步骤用 `behaviour` 字段标明落实的编号；对话框、输入校验、取消、提示这类没有 CATIA API 的功能也要成为步骤。有编号没有步骤时带着遗漏的条目让模型再出一次完整方案；仍有遗漏的记在方案的 `uncovered` 中，生成代码的 Prompt 单独列出“方案没有落实的功能，请按规格实现”。生成 Prompt 同时写明以规格为准：方案只是实现思路。

- **catia-mcp 工具和 C# / Java 一样走需求流水线**（语言 `mcppy`，“Python（catia-mcp 工具）”）：开发 catia-mcp 新工具就是提交一个该语言的需求，复用同一条流水线，没有单独的阶段：
  - `spec` / `plan` / `generate` / `repair` / `testspec`：使用 `prompts/mcppy/*.md`（Prompt 查找顺序：`prompts/<语言>/` → `prompts/<技术栈>/` → `prompts/`）。生成时把 catia-mcp 源码中的约定交给模型：`Session` / 引用解析等内部接口的签名摘要、共享参数类型、示例模块、已有工具清单（`toolgen.conventions`、`existing_tools`）。模块名固定为 `gen_req<需求号>`。
  - `check`：静态检查（只允许 catia-mcp 内部模块和少量标准库，禁止 `open`、`eval`、`exec` 等；工具名以 `catia_` 开头、第一个参数为 `s`、必须有说明、不能与已有工具或其他已采用模块重名），然后在另一个 Python 进程中用真实的 catia-mcp 注册表导入一次（检查分组、生成参数结构）。没通过时进入自动修复。
  - `testspec`：测试规格多一个 `tool`（被测工具名，默认取检查阶段找到的第一个工具），`inputs` 是工具参数（值为 JSON 文本），场景可以调用模块中的另一个工具。
  - `execute`：Bridge 的 `mcp_dev` 操作把模块写到工作目录的 `kbe_dev_tools`，带 `CATIA_MCP_EXTRA_TOOLS` 重启 catia-mcp（catia-mcp 的 `registry.load_all` 额外导入其中的 `gen_*.py`）；用 `setup` 准备测试零件后直接调用新工具，`macro_ok` / `macro_error` 表示调用成功 / 按预期报错，`result_value` 按字段路径读取工具返回的结果；结束后（包括失败时）再发一次空的 `mcp_dev`，恢复节点原来的工具。catia-mcp 加载模块后崩溃时，Bridge 不再带这个模块重启。
  - `review`：**只有管理员能评审**（通过或驳回）——新工具会随 catia-mcp 下发到所有设计师电脑。
  - `publish`：交付物是 `gen_req<需求号>.py`；模块登记为“已采用”（表 `generated_tools`），通知管理员在“能力需求与通知 → AI 生成工具”中构建并发布 catia-mcp 新版本。
  - 能力需求可以“转为 MCP 开发需求”（管理员，`POST /api/capabilities/{id}/develop`）：创建一个 `mcppy` 需求（`requirements.capability_request_id` 指向能力需求）。它发布时能力需求变为“已采纳”，工具名为模块中的工具；节点装上包含它的新包后，能力需求自动标为已发布，等这个能力的任务**自动继续**（`capabilities.resume_tasks`：任务回到停下的阶段重新排队；同一任务还在等其他能力需求时不动），并通知需求人。
  - 所有人都可以提交 `mcppy` 需求。条件：平台能找到 catia-mcp 源码（`KBE_CATIA_MCP_SRC`，默认源码检出中的 `catia-mcp`）。
- **验证本身的问题不让流程卡住、也不自动退回前面的阶段**：
  - 测试设计阶段：现有断言和只读工具无法验证的验收标准写进 `manual_checks`（编号、怎样人工核对、原因），**不提交能力需求、不停下**，其余断言照常运行。平台会用能力检查确认一次是否其实有现成工具可用（有就带提示重新设计一次）；漏掉的验收标准提醒补充一次，仍没有断言的也转为人工核对。任务页在评审时列出这些待人工核对的验收标准。
  - **断言中的名字对照代码**（`workflow/names.py`）：平台从代码中提取程序输出的结果键（`Kbe.Result("键", …)` / `KBE_Result "键", …`）和代码中写出的名称，列在测试设计 Prompt 中。测试设计完成后，`{result.键}` 引用和 `result_value` 用了程序不输出的键，或 `object_exists` 等的固定对象名在代码（含拼接前缀）、规格和 setup 中都没有出现时，带着问题清单重新设计一次（不运行 CATIA）；仍不一致就照常运行。键名由运行时拼出时不检查结果键。运行时引用不到的返回值，报错中列出实际返回的键。修复 Prompt 列出当前测试依赖的结果键和对象名，要求修复时不改名。catia-mcp 工具需求不做这项检查（返回值是工具自己的字段）。
  - 验证阶段：失败的断言如果都是验证本身出错（断言类型不对、节点没有该工具、`path` 指向的是对象或列表、无法检查顺序），不算代码失败，任务直接转到**代码评审**（`waiting_human`，`blocker.category = verification`），不进入自动修复、不提交能力需求。评审页的“重新设计测试”（也可以先在讨论窗口说明怎样验证，再“按此说明重新设计测试”）回到测试设计。部分断言出错、部分断言真实失败时，只把真实失败交给修复。
  - 测试模型准备（setup）失败时带着失败的步骤和准备工具的参数说明重新设计测试（计入测试设计修正次数，见下面的“流水线 harness”）；同样的问题重复出现时转到代码评审由人工核对。
  - 断言表达力：`tool_value` 增加 `order`（`increasing` / `decreasing` / `non_decreasing` / `non_increasing`），检查数值列表的顺序；catia-mcp 新增只读工具 `catia_list_points`（按几何集或名称前缀一次读出点的名称和坐标，另给出 `x` / `y` / `z` 列表和 `count`），例如“每组点按 X 递增”写成 `tool_value` + `path: "x"` + `order: "increasing"`。比较两次运行的结果（如“同一随机种子结果相同”）目前仍属人工核对。
  - 断言体系补齐（针对 catia-mcp 新工具测试中“只能人工核对”的验收标准）：
    - **引用本次返回值**：`expected`、`tool_value` 的 `args`、`object_exists` 的 `name` / `parent` 中可写 `{result.字段路径}`，验证时替换为本次运行实际返回的值。例如测量工具刚创建的元素写 `catia_measure` + `args: {"target": "{result.name}"}` + `path: "area_mm2"`，不再猜 `Blend.1`；“测量面积与返回的 area_mm2 一致”写 `expected: "{result.area_mm2}"` + `rel_tolerance: 0.001`。引用的字段不存在时算“验证本身出错”，不算代码失败。
    - **相对容差** `rel_tolerance`（与绝对容差 `tolerance` 可同时给出，取较宽者）。
    - **字段路径**：`curves[name=Spline.1].length_mm` 按字段值取列表项；`start.#` 取列表长度（“start 为 3 个数值”）。`result_value` 也支持 `min` / `max` / `order`，布尔值按 true / false 比较。
    - **`model_unchanged`**：这次运行前后模型对象完全相同（运行前平台先读一次模型树），用于“报错时模型不变”“重复运行不产生新元素”。
    - **`parent`**：`object_exists` / `object_count` 检查对象建在指定几何集或实体下；`object_count` 的 `expected` 也可引用返回值。
    - 一条验收标准含多个要求时拆成多条断言（编号相同），不整条放进人工核对（Prompt 中说明）。
    - 断言写错不再算代码失败：`tool_value` 的字段路径在工具返回中不存在（如把 `area_mm2` 写成 `area`）时，判为“验证本身出错”并列出该层实际有的字段；`expected` 写成 `"None"` / `"null"` 同样判为写法错误；列表可以和 JSON 期望值比较（`warnings` = `[]`）；`rel_tolerance` 低于 1e-4 时按 1e-4 计算（两种计算的数值不会更接近）。
    - **不存在的 CATIA 成员**（任务 4“曲面桥接”复盘：规格写了 `blend.FirstCurve = ref1`，R34 中 HybridShapeBlend 只有 `SetCurve(序号, 引用)` 等方法；修复在几个猜测的属性名之间轮换，最终无进展停下）：
      - 规格 Prompt 要求只写“做什么”，不写 API 成员名或代码；方案 Prompt 要求不编造成员名；修复 Prompt 说明规格 / 方案中的 API 名不是约束，以“相关 API”为准，不要在猜测的名称之间轮换。
      - 修复和生成拿到的“相关 API”中，对不存在的 `接口.成员`（含 `AddNewBlend.FirstCurve` 这种“工厂方法.成员”，按返回类型找到 HybridShapeBlend）列出该接口的全部成员（`workflow/context.py: absent_members`）。
      - catia-mcp 新工具（Python）在检查阶段核对用到的 COM 成员（属性访问、`getattr` / `setattr` / `safe_get` 的字符串成员名、候选成员名列表），R34 类型库中没有的报错并给出相近成员（`codecheck/pycom.py`）。只在导入了完整类型库（`complete`）时生效；内置样例不做此检查。
      - 修复无进展停下时，如果 API 库还是内置样例，提示按 `docs/KB_GUIDE.md` 导入 R34 类型库。**这是根治办法**：样例中没有 HybridShapeBlend 等大部分接口。
    - **断言失败时先查看模型**（`workflow/investigate.py`、`prompts/investigate.md`）：代码运行无报错、但有断言真实失败时，平台趁测试模型还打开着，让模型用**只读** MCP 工具（平台模拟工具调用，最多 8 步）查看实际状态，再给出结论：`code`（代码没做到规格要求：查看到的情况写进失败信息交给修复）、`test`（代码符合规格、断言写错：重新设计测试，不计修复轮数，与修复阶段的 `TEST_ISSUE` 共用“只重设计一次、之后转评审”的限制）、`unsure`（按断言结果修复）。通过与否仍以断言为准，查看只决定下一步去哪里。结论保存在测试记录 `macro.investigation`，任务页“测试”标签的运行记录中显示。用途名 `investigate`，可在系统页“分工”中指定模型。
    - **测试自我修正一次**：代码运行成功、但有断言因写法问题无法判断时，平台把这些断言和实际返回的字段交给测试设计重新设计一次（`assertions_fixed`），不进入修复；之后仍无法判断才按原规则转人工评审。
    - catia-mcp 只读工具（`catia_measure`、`catia_measure_body`、`catia_list_edges`、`catia_list_faces`、组件测量、干涉检查、组件列表）的说明里写出了返回字段名，测试设计按说明取字段。执行节点需要更新 catia-mcp 后才能看到新说明。
  - 防止“代码已正确却被反复修复”：修复阶段如果核对后认为代码符合规格、是断言写错了，回答 `TEST_ISSUE: 原因` 并原样给出代码。平台把原因交给测试设计重新设计一次（这一轮不计入修复轮数）；新测试再被判定为断言有误时，任务转**代码评审**（`blocker.category = verification`），不再继续修复。只对断言失败生效，运行报错仍按代码问题修复。
- **测试设计检查**（`workflow/testcheck.py`、`prompts/testspec_fix.md`）：测试设计在用 CATIA 之前先检查：setup 中的工具名、必填参数、多余参数（按节点工具的 `inputSchema`）；程序类需求的场景误把建模工具写成 `tool`（场景之间对测试模型的修改写进场景自己的 `setup`）；把 CATIA 估算的量（干涉穿透深度，干涉为负值）写成固定期望值（应与 `catia_check_interference` 返回的值比较，`rel_tolerance` 至少 0.01，或只检查范围）。发现问题或有验收标准没有断言覆盖时，只做一次针对性修正（用途名 `testspec#fix`），仍有问题才消耗一次测试设计轮数重新设计；仍未覆盖的验收标准转为人工核对。运行出错时平台也会关闭测试打开的文档，避免下一次运行遇到同名零件。
- **测试场景**（`workflow/schemas.py: TestSpec`）：除主运行外，测试规格可以写 `scenarios`（在同一个测试模型上依次再运行工具，每个场景有自己的输入和断言，例如重复运行、多组输入、错误输入）和 `reopen`（主运行后保存、关闭、重新打开测试模型再检查）。断言类型 `macro_error` 表示期望工具报错。这些情况以前被当作“缺少 catia-mcp 功能”，现在由平台直接验证。

- **规格确认时与 AI 讨论**（`workflow/task_chat.py`、组件 `TaskChat.vue`，与其他阶段的讨论是同一个窗口、同一套操作）：任务停在 `spec_review` 时，大模型能看到原始需求、编辑器中当前的规格，以及检索到的规范、案例和文档，也能自己调用 `kb_search` / `kb_api` 查询知识库（Prompt `spec_chat.md`）。讨论记录和其他阶段一样保存在 `context.task_chat`（按阶段分隔；旧任务的 `spec_chat` 记录在下次讨论时并入）。“生成结论”整理出规格修改意见，设计师修改后点“按此意见修订规格”：大模型按讨论和这段意见输出一份完整的修订版规格（`spec_revise`，结构化输出 + Pydantic 校验）。修订版**立即成为当前规格，记为新的规格版本**（来源“按讨论修订”，说明为这段意见），并以差异对比（左：修订前，右：修订后）显示在编辑器中；设计师可以“撤销修订”（编辑器回到修订前的内容，确认规格时另存为新版本），最后仍要点“确认规格”才进入下一阶段。
  - **讨论不会自动改规格**（任务 15：设计师在讨论中回答了所有待确认问题、回复“确定”，模型也写了“修订结论”，但没有点“生成结论”→“修订规格”就确认了规格，之后各阶段用的仍是旧规格）：规格版本之后讨论中还有设计师的回复、又没有带修改的规格时，“确认规格”会先提示（接口返回 409）；设计师可以先去修订，或选择“忽略讨论，直接确认”（`ignore_discussion`）。规格确认阶段的讨论（12-17 起）：AI 的回答不再带“确认执行”按钮；设计师讨论后点“提交（生成新版本规格）”，平台按当前讨论（和输入框中还没发出的话）直接生成新版本规格，核对后点“确认规格”。
- **版本记录的更新时间**：有版本号的记录（代码版本 `code_versions`、发布 `tool_releases`、catia-mcp 包 `mcp_packages`）除创建时间外增加可空列 `updated_at`（检查结果、说明、发布状态变化时更新；启动时按“新增可空列”自动升级，旧记录为空时按创建时间显示）。任务页代码版本、“工具库”发布记录、“执行节点”中的 catia-mcp 包显示更新时间；规格版本本身不可修改，只有创建时间。
- **优化已发布的工具与发布版本**：已完成（已发布）的任务在任务页有“优化工具”按钮。填写优化内容后，流水线回到“自动修复”，按优化要求修改代码（与评审驳回同一条路：不算修复轮次、不回退到旧版本），再检查、重新设计测试、运行验证、人工评审，评审通过后发布为下一个版本（`tool_releases.version` 递增，`notes` 记“优化（基于 vN）：…”）。优化前任务的状态保存在任务上下文的 `optimizing` 中；优化期间用户在工具库运行的仍是当前版本。不满意时点“取消优化”（运行中要先停止）：删除优化中生成的代码版本和测试记录，任务回到已发布状态，过程记录保留这次操作。每个需求的发布是一组版本，`requirements.current_release_id`（可空列）指向当前版本，发布时自动设为新版本，为空时按最新版本；工具库每个工具一行，展开看版本记录（说明、发布人、时间），管理员可以“设为当前”（回退）、运行或下载任一版本，普通用户和开发人员只能运行当前版本（`POST /api/releases/{id}/current`，`POST /api/tasks/{id}/optimize`、`/optimize/cancel`）。
- **过程记录的详情**最多保存 20000 字（原来 4000 字，较长的模型回答在任务页显示不全）；讨论中模型的回答只是引用了一段 JSON（如规格片段）时按普通回答处理，不再当成格式错误让模型重答。
- **规格版本**（`workflow/spec_versions.py`，`context.spec_versions`）：规格每次变化且与上一版不同就记一个版本：版本号、来源（模型生成 / 按意见重新生成 / 设计师修改 / 按讨论修订 / 跳过规格阶段）、修改人、时间、说明和完整规格。没有版本记录的旧任务在第一次变化时把原规格记为 v1（“之前的规格”，时间未知）。“重新开始”保留版本记录。任务页“需求规格”右上角可选择版本：旧版本只读，阅读视图显示该版，JSON 视图左为该版、右为当前规格。
- **规格只验收需求原文要求的结果**（`prompts/spec.md`）：为实现而自行补充的设计约定（排序方式、随机种子、可复现、命名规则等）写进 `rules` 并标注“（假设）”，不单独写验收标准；需要时由设计师在确认规格时改成验收标准。
- **设计助手（CATIA 操作台）**（`api/assistant.py`、`pipeline/web/pages/Assistant.vue`；对话保存在 `pipeline/web/assistantState.ts`，切换页面不丢失，并存在浏览器中，刷新后仍在，截图只保留在当前页面会话）：在页面上和大模型对话，由大模型通过 Bridge → catia-mcp 操作设计师电脑上的 CATIA，也可以查询知识库。工具按 catia-mcp 在 `tools/list` 中给出的分组和级别（`_meta` 中的 `catia-mcp/group`、`catia-mcp/tier`）展示，页面只读清单即节点当前提供的全部工具。每轮对话的 Prompt 只列核心工具和与最近对话最相关的 14 个，其余工具模型可以用 `catia_find_tools` 按中文查到后直接调用（见 [SEMANTICS.md](SEMANTICS.md) S8）。页面上的“生成 KBE 工具”把这段对话中的操作整理成需求草稿，带到“提交需求”页由设计师核对后提交。**只读工具**（查询、测量、干涉检查、截图）直接执行；**修改模型的工具**不会执行，`run_agent` 停下并把这次调用作为“待确认”返回，页面展示工具和参数，设计师点“执行”后平台才运行它，并把结果以“【用户已确认执行】”交还给模型，让它复查后继续。一个要求需要多步修改时（例如“画一条样条曲线”= 建三个点 + 过点建样条），Prompt 要求模型把这些步骤放进一次 `catia_batch`（新对象用 `name` 命名，后面的步骤按名字引用），卡片按顺序列出每一步的工具和参数，取各步中最高的安全级别，设计师只需点一次“执行”；catia-mcp 先校验全部步骤再依次执行，遇错即停。工具返回 `"ok": false`（如批量中某一步失败）时，这次确认的执行记为失败，卡片显示“执行失败”。截图（MCP 图片内容）只显示在页面上，不送进 Prompt。
- **状态**：`queued`、`running`、`waiting_human`、`waiting_node`（等待用户电脑上线或空闲）、`needs_human`、`failed`、`done`、`cancelled`。
- **持久化**：任务状态和上下文（规格、方案、测试规格、最近一次失败）保存在 `tasks` 表中。服务重启后，处于 `running` 状态的任务会自动回到队列；同一阶段连续被中断 3 次（例如每次运行都让服务崩溃）则停为 `needs_human`，不再无限重试。阶段正常完成后计数清零，点“重试”也会清零。
- **跳过阶段、重新开始**（`workflow/actions.py: skip / restart`，任务页按钮“跳过此阶段”“重新开始”）：
  - 任务停下时（待人工处理、等待节点、需人工介入、失败、已取消；运行中的任务先“停止”），设计师可以跳过当前阶段，跳过记入审批记录（决定为“跳过”，可填原因）。各阶段跳过后：需求规格 → 用需求原文作规格（没有验收标准）；规格确认 → 直接进入方案；方案 → 空方案，直接生成；生成 → 用已有的最新代码（没有代码时不能跳过）；检查 → 直接设计测试；修复 → 用当前代码继续（已有测试规格时直接验证）；**测试设计 → 最简测试**（在新建的测试模型上用规格中的默认输入运行一次，只检查能正常运行；catia-mcp 工具需求调用检查阶段找到的第一个工具）；验证 → 直接进入评审（不需要评审时直接发布）；评审 → 发布（catia-mcp 工具需求只有管理员能跳过评审）；发布 → 不发布，结束任务。
  - “重新开始”：从需求规格重新运行整个流水线，清空任务上下文（规格、方案、测试规格、讨论记录）和修复轮数；已有的代码版本和测试记录保留为历史，新版本接着编号。
- **停止运行中的任务**：任务页对 `running` 任务显示“停止”。服务取消该阶段的协程并把任务置为 `cancelled`，之后可点“重试”从该阶段重新开始。注意：CATIA 中已经开始运行的宏无法从外部中断。
- **不能自动修复时停下并说明理由**（`workflow/failures.py`）：自动修复只改代码，下列情况改代码无济于事，任务停下（`needs_human` / `waiting_human`），在消息和上下文 `blocker` 中写明类别、理由和建议，不消耗修复轮数：
  - `environment`：许可证、RPC/COM 不可用、CATIA 忙或有弹窗、宏文件或工作目录不可用、执行超时（超时后会重启节点上的 catia-mcp，避免后续调用排在卡住的调用后面）；
  - `verification`：代码运行完成，但每条失败都是验证本身出错（断言类型未知、节点缺少工具、断言字段不是单个值）：转到代码评审，由人工核对（见上）；
  - `interactive`：代码调用 `SelectElement2/3/4`、`IndicateOrSelectElement2D/3D` 等需要人在 CATIA 中选择的接口，无人值守测试会一直等到超时，因此直接转人工评审；
  - `no_progress`：修复后出现同样的错误（忽略行号），或修复没有改动代码；
  - `capability`：执行节点缺少所需的 catia-mcp 工具或 .NET 编译器；
  - `library`：两个版本（不必相邻）运行时都在 .NET 函数库内部同一处出错。识别方法：报错是 `KbeException:` 加 `KbeLib.cs` 中包住 CATIA 异常的固定文字（`throw new KbeException("…" + e.Message)`，如“给旋转副加角度命令失败”）；代码自己 `Kbe.Fail` 的报错不算。任务 14 中 `AddCommand` 在函数库里失败，平台当成代码问题修了 4 轮（其中 2 轮升级到高端模型），现在第二次出现就停下，提示由平台维护人员核对函数库；
  - `approach`：代码复查认为所选方案本身做不到（见“运行前的代码复查”），停在“选型 · 待人工处理”；
  - `interrupted`：执行中节点断开 / catia-mcp 重启连续 3 次，或服务重启连续中断同一阶段 3 次。
  - 识别规则刻意从严，识别不了的失败仍然走自动修复。
- **catia-mcp 缺少功能时提交能力需求**（`capabilities.py`、`api/capabilities.py`、页面“能力需求与通知”）：
  - 发现的地方：CATIA 验证阶段（节点缺少运行测试本身需要的工具，如运行宏、新建零件）、设计助手（大模型调用 `request_catia_capability`，`run_agent` 立即结束本轮）。
  - 测试设计阶段和断言用到的工具不存在时不再提交能力需求（转人工核对，见上）；确实需要新的只读工具时，评审人或管理员在“能力需求与通知”页手动提交。
  - 处理：任务停为 `needs_human`（`blocker.category = capability`，`blocker.requests` 为需求编号），向管理员发送平台内通知，内容包括功能描述、需求人、时间、来源任务。标题相同的未完成需求会合并，后来的需求人记入 `requesters`。
  - 管理员“采纳”时填写将提供这项能力的 catia-mcp 工具名，或点“转为 MCP 开发需求”在平台上开发（见上）。任何执行节点的 catia-mcp（重新）启动后，平台读取工具列表；需求的工具全部出现时自动标为“已发布”，等它的任务自动继续，并通知所有需求人。管理员也可以手动“标记已发布”或“不采纳”（附理由；任务保持停止，由需求人处理）。
  - 平台和 Bridge 都不需要重启：Bridge 每次重启 catia-mcp 子进程后，平台都会重新读取工具列表。
- **构建并发布采用的 catia-mcp 工具**（`toolgen.py`、`api/toolgen.py`、组件 `ToolGen.vue`，表 `generated_tools`；管理员）：
  - “能力需求与通知 → AI 生成工具”列出 `mcppy` 需求发布时采用的模块（只读代码、所属需求、是否已打入包），可以停用或下载。
  - “构建”复制 catia-mcp 源码，加入所有已采用的模块，运行 `scripts/build_package.py`（Nuitka 编译；没有编译器时只能打演示用源码包），结果登记为 catia-mcp 包，可选立即发布。节点装上新包后，`on_node_tools` 自动把对应的能力需求标为已发布并通知需求人。
  - 生成的代码在服务器上只做导入（模块级代码），不连接 CATIA；在 CATIA 中的测试由执行阶段在设计师电脑上完成。
- **catia-mcp 以编译包下发，不停机更新**（`stacks/catia/mcp/scripts/build_package.py`、`nodes/packages.py`、`api/mcp_packages.py`、`bridge/packages.py`）：
  - 设计师电脑上没有 catia-mcp 源码：管理员用 Nuitka 编译出包，在“执行节点”页上传、发布。每种 Python 标记各有一个当前版本。
  - 下发过程：平台先拿到节点的 CATIA 锁（等正在运行的测试或助手调用结束），在 Bridge 上执行 `mcp_install`；Bridge 用令牌下载、校验，解压到 `%APPDATA%\KBE\mcp_packages`，设为当前版本后只重启 catia-mcp 子进程（`KBE_MCP_PACKAGE` 指向包目录）。平台等新 catia-mcp 就绪并读到工具列表才算成功；如果启动后反复退出或超时，就执行 `mcp_rollback` 回滚，并在节点页显示 catia-mcp 的报错。同一个包在同一节点失败后不会自动重试，管理员可以点“重试”或重新发布。
  - 新连接的节点会自动更新到已发布版本。使用模拟 CATIA 或自定义 `mcp_command` 的 Bridge 不接收下发。
  - 新断言类型 `tool_value`：调用节点上的只读 catia-mcp 工具，按字段路径取值并比较。新发布的只读工具无需改平台代码就能用于验证。
  - 通知表 `notifications`：`user_id` 为空表示发给所有管理员（已读状态由管理员共享）。
- **流水线 harness：由平台记录过程、决定下一步**（`workflow/harness.py`）。测试设计和运行验证是最常卡住的阶段，而修复模型每次只看到最近一次失败，容易在几种做法之间来回：
  - **过程记录**（`context.journal`，最多 300 条）：每条有阶段、类别、标题、详情。类别：`think` 分析（修复的原因分析、查看测试模型后的判断）、`problem` 问题（检查/运行/断言失败、测试准备失败）、`action` 决定（重新设计测试、回退版本、停止自动处理、设计师的重试/跳过/重新开始）、`result` 结果（测试设计摘要、每版测试通过多少条断言）。阶段函数没有写记录时，引擎按阶段转换补一条。重新开始保留记录。
  - **测试设计修正次数**（只计数，不设上限）：名称对不上、能力检查、漏掉验收标准、测试准备失败、断言写法错误、断言与规格不符，这些都会重新设计测试。每次重新设计都看到之前所有出过的问题（最近 8 条，“不要再犯”）；同一个问题重新设计后又出现时不再重新设计，转到代码评审。
  - **版本得分与回退**（`context.scores`）：每版代码按走到哪一步打分——检查/编译失败 0，运行出错 1，运行完成 2 + 断言通过比例，全部通过 3。修复前如果最新版比之前某版差，回到得分最高的那一版（及它的失败）再修，而不是在更差的版本上继续改。
  - **修复账本**：修复 Prompt 列出之前几轮“在第几版基础上改了什么、结果如何”（`{attempts}`），要求换方向；修复结果与一个已知失败的版本完全相同时直接停下（`no_progress`），不再测试一次。
  - 运行出错时，清理测试零件前先读一次模型树，作为失败详情的一部分（“出错时模型里有什么”）。
  - **导出**：任务页“导出”下载一个 JSON（格式 `kbe-task-export/1`：摘要、需求、任务上下文含过程记录和讨论、所有代码版本、测试运行、审批、完整追踪含 Prompt 和模型回答）。运行日志（run.log）都在导出中：结束的测试运行在 `test_runs[].log`，手动运行在 `task.context.manual_runs[].log`，导出时程序还在运行（半自动测试等设计师操作、手动运行）则从执行节点读取当前的 run.log 放进 `running_logs`；运行中执行节点断开时也会尽量取回已写的日志。需求工作台“导出停下的任务”把 `needs_human` / `waiting_human` / `failed` 的任务打成 zip（`GET /api/tasks/export`、`GET /api/tasks/{id}/export`），用于分析卡住的原因和回放。
  - 后续（未做）：修复阶段改为带 `read_code` / `edit_code` / `run_check` 等工具的多步代理，按搜索替换局部修改代码；用导出的任务做回放评测。
- **过程与讨论窗口**（`workflow/task_chat.py`、组件 `TaskChat.vue`）：任务页始终显示“过程与讨论”窗口，按时间合并过程记录和与 AI 的讨论，按阶段分隔，可筛选“全部 / 过程 / 讨论”，详情可展开。任何时候都可以与 AI 讨论（发出的问题立即显示）。生成结论交给平台只在任务停下、等待规格确认或代码评审时可用。模型能看到停下的原因、最近一次失败、测试设计和结果、最新代码和最近 30 条过程记录，可检索知识库。讨论后生成结论（设计师可改），“按此说明重试”时保存到 `context.user_guidance`（最多 8 条），之后每个阶段的系统 Prompt 都带上；代码评审时结论作为驳回意见；规格确认阶段没有“生成结论”，改为“提交”直接生成新版本规格（见上）。
  - **设计师的输入和决策写进过程记录**（`actions._designer`，日志类型 `designer`，窗口中标为“设计师”）：确认 / 驳回规格、在规格讨论中提交（生成新版本规格，输入框里的文字也写进讨论记录）、选定方案和选型回复、修改手动操作参考、设置选型 / 测试方式、测试结论和重试、跳过、重新开始、人工修改代码、评审、优化、取消，都带着设计师写的原文；讨论模型也能看到这些记录。
  - **在窗口中控制任务**（讨论具备控制流水线的全部操作，任务等待时都能讨论）：规格确认阶段除外（用“提交”和“确认规格”按钮）。其他阶段设计师在讨论中要求重试、重新开始、修改规格、选定技术方案并回答选型问题、设置选型方式 / 测试方式、给出半自动 / 手动测试结论、手动运行程序、跳过当前阶段、评审通过 / 驳回（仅管理员）或取消时，模型在回答最后单独写一行 `【操作】名称：说明`（不依赖 function calling）。平台核对任务当前状态允许哪些操作（`task_chat.allowed_actions`），不允许的去掉并说明原因；允许的在回答下显示“确认执行”，设计师确认后才执行（`POST /api/tasks/{id}/chat-action`，同一条只执行一次，执行记录写在讨论中）。说明部分作为重试的说明 / 修改规格的意见 / 跳过的原因 / 选型时的“方案字母：回答” / 测试结论。执行时再次按当前状态和角色检查，和页面按钮是同一套处理。
- **运行中的实时状态**（`progress.py`）：阶段运行时，任务页“当前阶段”旁显示它此刻在做什么和已用时间，流程图当前步骤下显示简短状态：“大模型思考中：写需求规格 / 复查代码（重试）……”“查询知识库（RAG）”“执行节点运行工具：catia_…”“执行节点编译程序”“等待设计师在执行节点上确认”；不在运行时显示“排队中 / 待人工处理 / 需人工处理 / 失败 / 等待执行节点”。状态只在内存中（引擎运行阶段时用上下文变量标记任务，模型网关、知识检索、节点调用各自报告），不写数据库，`GET /api/tasks/{id}` 的 `activity` 字段返回。
- **修改规格**（`actions.revise_spec`，`POST /api/tasks/{id}/respec`）：任务没有在运行或排队时，任务页的“修改规格”按钮（或讨论中的操作）按设计师的意见回到需求规格阶段；意见写入 `user_guidance`，方案、代码、测试随后重新生成，修复轮数清零，已有代码版本和测试记录保留。代码评审驳回中的“修改规格”是同一个处理。
- **代码评审驳回时选择退回到哪里**（`workflow/actions.py: reject`，`target`）：
  - `code` 修改代码（默认）：意见交给修复阶段（不占修复轮数）；修复后**按意见重新设计测试**再运行，避免旧断言检查被意见否定的要求、把改动又“修”回去。
  - `test` 重新设计测试：代码不变，按意见重新设计测试并运行（因“验证本身出错”转来的评审默认选这一项）。
  - `spec` 修改规格：按意见重新整理规格（之后照常规格确认），方案、代码、测试随后重新生成；修复轮数清零。
  - 三种情况下意见都写入 `context.user_guidance`（“评审驳回（…）：意见”），之后每个阶段都能看到，不会在下一次失败后丢失；测试设计的自动修正计数（覆盖补充、断言修正、重新设计）也重新开始。

- **领取任务**：工作线程用带条件的 UPDATE 语句领取 `queued` 任务，多个工作线程或多个进程同时运行也是安全的。
- **为什么不用 LangGraph 这类框架**：状态只存在业务数据库这一个地方，界面能直接显示；人工审批本身就是一种状态；在 Windows 上原生运行；对中等能力的模型来说，每一步做什么都是固定的。将来如果需要更复杂的编排，可以把 `workflow/stages.py` 中的阶段函数原样迁移过去。

### 执行阶段（execute）的具体步骤

1. 选择任务所属用户的在线节点，排队使用这台机器的 CATIA（COM 是单线程的）。`NodeConnection.use` 按到达顺序排队：任务的整次运行（准备 → 运行 → 验证）、设计助手的每次工具调用（最多等 10 分钟）和 catia-mcp 更新都在同一个队列里。任务页显示“正在使用 CATIA / 排队等待：前面还有 N 个，正在……”，执行节点页显示正在做什么和排队的调用，设计助手在等待时显示“正在排队等 CATIA”。平台之外直接调用同一 CATIA 的程序（如另一个 MCP 客户端）不在这个队列中。
2. 弹窗请求用户确认（Bridge 的 `consent` 配置项：ask / auto / deny）。
3. 下发组装好的宏到 `workdir/kbe_runs/task{N}_v{M}_{时间戳}/kbe_test.CATScript`。宏由用户代码、KBE 运行时和函数库组成，文件编码由 `KBE_MACRO_ENCODING` 决定。
4. 调用 `catia_batch` 新建测试零件，并准备测试前提。目标文档是产品时新建测试装配：`catia_new_product` → `catia_add_new_part`（之后的零件工具建在这个零件里）→ `catia_edit_component` / `catia_set_position`。准备失败时，把这次新开的文档保存到运行目录后关闭，下一次准备不会遇到同名文档。准备完成后激活 setup 第一步建的文档（测试零件或测试装配），程序总是在测试模型上运行。
5. 调用 `catia_run_macro`，入口为 `KBE_TestMain(logPath, "k=v;k=v")`。宏把 STEP、RESULT、ERROR、END OK 等记录写入日志。
6. 测试规格要求 `reopen` 时，先把测试零件另存到运行目录、关闭、重新打开。
7. 根据日志和 `catia_get_tree`、`catia_list_parameters`、`catia_update`、`catia_measure_body` 的返回结果逐条判断断言。
8. 依次运行 `scenarios` 中的场景（日志 `run_s1.log`、`run_s2.log`……），每个场景之后检查它自己的断言；结果中带场景名。
9. 把测试零件保存到运行目录，然后关闭；测试装配先保存其中的新零件，再保存产品。测试中新开、仍未关闭的文档同样保存后关闭。**不会动用户已经打开的文档。**

### 测试方式：自动 / 半自动 / 手动（`workflow/designer_test.py`）

只用于 CATIA 上的 C# / VB.NET（程序可以弹对话框、让设计师点选）。任务页“测试方式”可随时切换（运行中除外），切换后重新设计测试。默认半自动（12-22 设计师要求），建任务时就按交付形式定好（`actions.new_task_context`），提交需求后页面就显示正确的测试方式，不会先显示“自动”、到规格确认后才变。半自动和手动都跳过测试设计（12-25 设计师要求：AI 写的断言和测试模型失败率比代码本身还高），直接进入运行验证：设计师先在 CATIA 中打开自己准备的数模，平台以交互方式启动程序，不建测试模型、不检查断言、不关闭文档；切回自动时重新设计测试。其他语言、其他技术栈只能自动。

- **自动**：上面的步骤，平台运行并检查断言。
- **半自动**：以 `--interactive` 启动程序（最长 1 小时），设计师在 CATIA 中操作对话框、点选自己数模上的对象。程序结束后平台把运行日志交给模型读一次（用途 `testlog`，提示词 `testlog.md`，输出 `LogReview`）：运行情况（正常 / 部分完成或有警告 / 出错）、规格中每条功能日志能否证明做到（✓ / ✗ / ?，附日志原文）、问题及可能的原因。结果显示在结论卡片和运行记录中，任务停在“运行验证 · 待人工处理”。日志太长时只给开头 6000 字和最后 18000 字。分析失败不影响测试，设计师照样看日志给结论。
- **日志要能看出问题**：生成代码的提示词（`generate.md`）要求程序把每一步用到的输入、建出的元素名称、关键量写进日志，建不出来、改用备用做法、核对不符时写警告；同类元素多时只写数量和前几个名称。
- **手动**：同半自动，但不做日志分析，完全由设计师判断。
- **结论**：任务页的“请给出测试结论”卡片（通过 / 不通过 + 说明，不通过必须写说明）。通过 → 人工评审（或发布）；不通过 → 说明连同日志错误、日志分析出的问题和没做到的功能作为失败（类型“设计师测试”）交给修复，修复后再次请设计师测试。“重试”：用同一版代码再运行一次（准备有误、想再看一次时用），不算通过或不通过，不进入修复，这次运行在记录中标为“已重试”。
- **列出本次新建的元素**：catia-mcp 的 `catia_new_elements`（运行前 `mark=true` 记下零件中的元素，运行后列出新增元素及所在几何集、类型、是否停用 / 没更新成功）。暂未接入流水线，设计助手中可用。

### 输入和结果在同一个对话框（`Kbe.ShowTool`）

需求要求结果显示在对话框中（任务 6：“只弹一次对话框，用户输入和运行结果都放到这个对话框中”）时，C# / VB.NET 用 `Kbe.Field` / `Kbe.PickField` 声明输入、`Kbe.OutputField` 声明结果项，再 `Kbe.ShowTool("标题", Calculate)`：对话框按钮为“运行”“确定”（“确定”直接关闭对话框，不另设“关闭”；设计师 12-24）；点“运行”后在主线程执行计算（可以使用 CATIA），`Kbe.Result(同名, 值)` 显示在结果项中，`Kbe.Message` 和错误显示在对话框底部，对话框在原位置重新显示，可以改输入再算。自动测试时不弹框，用测试输入运行一次。以前模型只能循环调用 `ShowForm` 并用消息框显示结果。

### 程序运行中使用 AI（`Kbe.Ask` / `Kbe.Look` / `Kbe.Agent`，`runtime_ai.py`、`api/runtime.py`）

有些步骤靠代码做不到：需要推理（从测量数据判断零件类型、选一个标准尺寸）、需要看图，或者现有 Kbe 函数和 CATIA API 都做不到。C# / VB.NET 程序可以在运行中调用：

| 函数 | 做什么 | 用的模型 |
|---|---|---|
| `Kbe.Ask(问题, 数据)` | 提问，回答第一行是结论 | 推理模型（用途 `runtime_ask`） |
| `Kbe.Look(问题)` | 截取 CATIA 当前视图，看图回答 | 视觉模型（用途 `vision`） |
| `Kbe.Agent(要做的事, 数据)` | AI 通过 catia-mcp 查询并操作同一个 CATIA | 推理模型（用途 `runtime_agent`） |

- **都要确认**：AI 的回答先弹框给设计师确认（可以修改后采用，或取消，取消时函数返回 null）；`Kbe.Agent` 的每一步修改模型都先弹框，设计师可以“执行”，或写意见“不同意”（AI 按意见调整），不写意见则停止；最后的结论也要确认。只读查询（状态、结构树、测量、截图）不弹框。自动测试时没有人确认，回答直接采用，并写入运行日志（`AI Q` / `AI A` / `AI STEP`）。
- **怎样连到平台**：平台启动程序（自动测试、手动运行、工具库“运行”）时生成一个**运行令牌**，连同服务器地址（Bridge 连接服务器用的地址）作为环境变量 `KBE_RUN_TOKEN`、`KBE_SERVER` 传给程序（`catia_run_program` 的 `env` 参数，只允许 `KBE_` 开头的变量）。程序调用 `/api/runtime/ask|look|agent`，令牌在运行结束时作废，代表的是这台电脑的用户。程序里没有模型地址和密钥。过程记录中令牌显示为 `***`。
- **CATIA 同时被两边使用**：catia-mcp 运行程序时不再占用它的 COM 线程（`catia_run_program` 标为 `com=False`，在工作线程中等程序结束），所以程序运行期间平台仍能为 `Kbe.Agent` 调用其他工具。平台侧程序运行持有这台 CATIA 的队列，`Kbe.Agent` 的工具调用直接发给 catia-mcp，不再排队。AI 不能调用宏、运行程序这类 `macro` / `dangerous` 级别的工具。
- **记录**：每次调用写入过程记录（阶段 `runtime`，有任务时挂在任务下）和执行节点的操作记录。
- **限制**：Python Automation 运行时还没有这三个函数；需要先发布新的 catia-mcp（含 `env` 参数），旧版本节点上程序拿不到令牌，调用时提示“只能在平台启动的运行中使用”。

### 任务 6 日志排查后的修正

- **测试模型没有关闭**：R34 的 `SaveAs` 会把文档名改成文件名的大写（`TestAsm.CATProduct` → `TESTASM.CATProduct`），关闭时按原名查找没找到，测试模型一直开着；下一次新建同零件号的产品时 CATIA 报 `PartNumber failed`，平台又反复重新设计测试。现在保存后重新读取文档名（不区分大小写）再关闭，关不掉的记入过程记录。
- **测试模型第一步就失败**（新建零件 / 产品被 CATIA 拒绝）时，不再重新设计测试，按环境问题停下，并列出当前打开的文档。
- **测试设计的自动修正丢了测试输入**（第 8 版：程序拿到空输入，报“必须指定两个零件实例”，之后的修复把选择对话框删掉了）：修正结果没有输入时沿用原来的输入；修复版本去掉了上一版的 `Kbe.PickField` 时按检查错误处理。
- **检查误报**：`StringComparison.OrdinalIgnoreCase`、`double.IsNaN` 等 .NET 成员不再报“API 库中没有”。`catia_check_interference` 的说明写明 `counts` 的键（clash / contact / clearance）。

## 4.1 目标语言

| 语言 | 检查 | 运行 | 交付 |
|---|---|---|---|
| CATScript / VBA | 平台静态检查器（块结构、安全、API 校验） | `catia_run_macro` | `.CATScript`、`.bas` |
| C# / VB.NET | 预检查（约定、安全、`Kbe.*` 函数、API 名称）+ **在服务器上编译**（`codecheck/dotnet_build.py`；服务器不是 Windows 或节点版本过旧时，仍由 Bridge 的 `build` 操作在用户电脑上编译） | `catia_run_program` 运行加载器 `KbeLoader.exe`，程序从标准输入传入、只在内存中运行 | 源码、`build.cmd`、`KbeTool.exe`、`Kbe.Runtime.dll`（发布时在服务器上编译，仅管理员可下载） |
| Python 程序（Automation，`pyauto`） | 平台静态检查（`codecheck/pyauto.py`：语法、只允许 math / re / json 等标准库、禁止 open / eval / os / subprocess、入口 `run()`、`Kbe.*` 函数名、CATIA 成员名） | 平台把代码、运行时 `assets/python/kbe_runtime.py`（类 `Kbe`，pywin32 后期绑定）和启动代码拼成一个 `KbeTool.py`，`catia_run_program` 用 Python 运行（`python KbeTool.py 日志 参数`） | `KbeTool.py`、`README.md`（设计师电脑需要 Python 3.8+ 和 pywin32） |
| Python（catia-mcp 工具，`mcppy`） | 静态安全检查 + 用真实 catia-mcp 注册表导入 | Bridge `mcp_dev` 临时加载模块并重启 catia-mcp，调用新工具，结束后卸载 | `gen_req<需求号>.py`（管理员构建 catia-mcp 包后发布到节点） |
| Java（Teamcenter SOA，`tcjava`） | 预检查（约定、安全、禁止自行登录和写密码）+ 在 Teamcenter 节点上用 `javac` 编译 | `tc_run_program` 运行 `KbeMain`，结束后 `tc_delete_objects` 删除本次创建的对象 | `KbeTool.java`、`Kbe.java`、`KbeMain.java`、`build.cmd`、`run.cmd` |

**Python 程序**：模型只写 `def run():`，用 `Kbe.step / arg / result / message / fail`、`Kbe.active_part()`、`Kbe.add_point(...)` 等（函数表 `assets/python/kbe_lib.json`，代码约定 `rules_python.md`，通用规则 `rules/rules_catia.md`），日志格式与 .NET 运行时相同（START / STEP / RESULT / ERROR step=[…] / END OK），出错行号换算成工具代码的行号。pywin32 不能把数组交给 CATIA 填写（`GetCoordinates`、`GetComponents`），这类调用用 `Kbe.array_call(obj, "方法名", 个数)`，经 CATIA 的 VBScript 引擎完成（与 catia-mcp 的 `vbs_array` 相同）。catia-mcp 运行 `.py` 用 `CATIA_MCP_PYTHON` 指定的 python.exe，没设时用运行 catia-mcp 的 Python（打包版必须设置）。半自动 / 手动测试和“运行”按钮目前只支持 C# / VB.NET。

.NET 程序由三部分组成：运行时 `Kbe.Runtime.dll`（静态类 `Kbe`，提供日志、参数、结果、CATIA 连接和函数库，按 C# 5 编写，Windows 自带的编译器就能编译）、平台生成的入口 `KbeEntry`，以及模型编写的 `KbeTool.Run()`。

**连接 CATIA**：运行时在执行工具代码之前连接 CATIA 并自检（日志步骤“连接 CATIA”），工具代码不能自己 `GetActiveObject` / `CreateObject`（预检查拦下）。自检先用 IDispatch 读 `Documents.Count`，再试 C# `dynamic`；`dynamic` 不可用时整次运行改用 `ComDispatch`（只用 IDispatch，与 CATScript、catia-mcp 相同，工具代码不用改）。CATIA 忙时拒绝的调用由 COM 消息过滤器自动重试 60 秒；20 秒内都用不了 CATIA 时报 `KbeEnvironmentException`（附 CNEXT 进程和程序位数），平台按环境问题停下，不做代码修复。

**参数对话框**：需求要求“启动后在对话框中输入全部参数，确定执行、取消退出”时，代码先用 `Kbe.Field("名称", "说明", "默认值")` 声明每个输入，再 `if (!Kbe.ShowForm("标题")) return;`，之后照常用 `Kbe.Arg` 读取。设计师双击运行时，运行时（Windows Forms，在单独的 STA 线程中）弹出一个列出全部输入项的对话框；点“取消”时日志记 `CANCELLED`，工具直接返回、不修改模型。自动测试时不弹框，输入取测试给的值；测试输入 `KBE_Cancel=1` 模拟取消（测试设计 Prompt 中说明了写法）。代码自己写 `Form` / `ShowDialog` / `Application.Run` 会被预检查拦下。运行时因此多引用 `System.Windows.Forms.dll`、`System.Drawing.dll`（Bridge 编译和 `build.cmd` 同步）。CATScript / VBA 没有窗体，仍用 `KBE_Arg` 逐个输入。

**在 CATIA 中选择对象**：需求要求用户在 CATIA 中选择零件 / 元素时，代码用 `Kbe.PickField("名称", "说明", "过滤类型")`（装配中的零部件用 `"Product"`）与 `Kbe.Field` 一起声明，再 `Kbe.ShowForm`。对话框中该项旁有“选择…”按钮：点击后对话框保持显示（输入项和按钮暂时变灰，底部提示“请在 CATIA 中选择：…”，窗口仍可拖开），运行时在主线程调用 `Selection.SelectElement2`，用户点选后把对象名称（组件为实例名，如 `Part2.1`）填入该项，对话框恢复可用；选择期间不能关闭对话框。也可以直接输入。之后用 `Kbe.Arg` 读取名称。自动测试不点选，测试输入直接给名称；代码用到 `PickField` 时，平台自动加一条人工核对（在手动运行中点选并确认自动填入）。代码直接调用 `SelectElement2/3/4` 会被预检查拦下（测试会一直等待点选）；规格要求选择、代码中却没有 `PickField` 时，检查结果中加一条警告，评审时可以看到这项交互可能在修复中被省略了。真实 CATIA 中的点选待现场验证（[M0_POC.md](M0_POC.md) 2.1）。

**对话框外观**（`NativeUi.ParameterForm` + `Style`，ShowForm / ShowTool 共用）：启用 Windows 视觉样式并声明 DPI 感知（高分屏不模糊），字体用“Microsoft YaHei UI”（没有时用系统消息框字体）；输入项放在“参数 / 输入参数”分组、结果项放在“计算结果”分组，三列对齐（说明、文本框、“选择…”），结果值加粗只读；运行状态和选择提示在分组下方，按钮统一大小靠右。生成的代码只能用平台对话框（规则禁止自写 Form），所以改运行时就改了所有工具的界面。只在 Mono + Xvfb 下截图看过，Windows 上的实际效果待现场确认。

**手动运行**（`workflow/manual_run.py`，代码标签的“运行”按钮）：C# / VB.NET 代码编译通过后可以在设计师电脑上手动运行一次：平台拿到 CATIA 锁，编译到 `kbe_runs/task{id}_v{版本}_manual_{时间}`，以交互模式（`KbeTool.exe 日志 "" --interactive`）启动，对话框照常弹出，等待最长 1 小时。任务阶段不变；运行结果（是否出错、RESULT、日志）保存在 `context.manual_runs`（最近 5 次），显示在代码标签中。运行的人不是任务负责人时，节点上的设计师需要先同意。

**服务器编译、用户电脑只在内存中运行**（设置 `dotnet_compiler`，默认 `auto`）：服务器用 Windows 自带的 .NET Framework 4 编译器（`Framework64\v4.0.30319\csc.exe` / `vbc.exe`，C# 5）编译 `Kbe.Runtime.dll`（按内容缓存在 `data_dir/dotnet_cache`）和 `KbeTool.exe`。用户电脑上只有一个通用的加载器 `KbeLoader.exe`（栈资源 `dotnet/KbeLoader.cs`，Bridge 的 `loader` 操作第一次用到时在本机编译，缓存在工作目录 `.kbe_cache/loader-*`）。运行时平台把两个程序集按“4 字节长度 + 内容”拼起来，经 `catia_run_program` 的 `stdin_b64` 交给加载器，加载器 `Assembly.Load` 后调用入口，工具的代码和程序文件都不落到用户电脑的磁盘上。自动测试、半自动 / 手动测试、代码页的“运行”、工具库的“运行”都走这条路；检查阶段的编译不再需要执行节点在线。追踪中不记录程序内容。节点的 Bridge 或 catia-mcp 版本过旧（没有 `memory_run` 能力或 `stdin_b64` 参数）时，自动退回到在用户电脑上编译。`dotnet_compiler = node` 恢复旧方式；单机版接 CATIA 模拟器时也用旧方式（模拟器读源码）。注意：内存中的程序集仍可能被转储后反编译，这只是提高门槛；需要时可在服务器编译后加混淆。

编译器的错误会精确到行，并附上 API 库给出的“相近成员”提示，再交给修复阶段。生成互操作程序集（`kbe-bridge gen-interop`）之后，CATIA 对象可以使用强类型，编译器会检查接口和成员是否存在。

## 4.1.1 技术栈

平台支持多个技术栈（`shared/server/src/kbe_shared/stacks.py`）：**CATIA V5**（设计师电脑上的 CATIA，经 catia-mcp）和 **Teamcenter**（测试环境，经 teamcenter-mcp）。技术栈由交付语言决定，不单独存储：

| 方面 | 做法 |
|---|---|
| 执行节点 | Bridge 在握手时报告 `stack`；`hub.for_user(user, stack)` 选节点。CATIA 只用用户自己的电脑；Teamcenter 优先用户自己的节点，否则用共享节点 |
| Prompt | `prompts/<stack>/<name>.md` 存在时覆盖通用 Prompt（如 `prompts/teamcenter/generate.md`） |
| 知识库 | `knowledge_docs.stack`：空 = catia，`common` = 所有技术栈通用；检索只查当前技术栈和 common；自动沉淀的知识带上技术栈 |
| 工具目录 | 按技术栈分别缓存 MCP 工具清单；工具分组、权限层级来自工具的 `_meta` |
| 执行与验证 | CATIA：准备模型 → 运行宏 / 程序 → 断言；Teamcenter：运行程序 → 断言（结果值、日志、只读工具查询）→ 清理测试数据 |

增加技术栈：在 `stacks.py` 中登记，在 `codecheck/languages.py` 中增加语言，补充 `prompts/<stack>/`、运行库和对应的 MCP 服务。

## 4.2 只有大模型对话接口时的设计

> 检索部分的完整设计（BM25、向量、重排、离线增强、CHM 导入、评测）见 [RAG.md](RAG.md)。
>
> 公司平台提供多种模型时，用仓库根目录的 `models.toml` 按角色分配：推理模型（理解、代码、修复、测试设计、助手）、普通模型（检索词扩展、离线增强、重排）、视觉模型（截图转文字）、高端模型（多轮修复失败后接手）、Embedding / Rerank。`llm/gateway.py: RoutedGateway` 按调用用途选择模型，调用方式不变。见 [MODELS.md](MODELS.md)。语义链路的评审见 [SEMANTICS.md](SEMANTICS.md)。

公司 MaaS 只提供大模型直连调用：不支持 function calling，也不支持 guided decoding；本地环境同样没有 Embedding 和 Rerank 模型。平台的对应做法如下：

| 缺少的能力 | 平台的做法 | 位置 |
|---|---|---|
| 非流式请求 60 秒超时（网关） | 所有对话调用都用流式（SSE）请求，平台把增量拼回完整回复（含 `reasoning_content`、模拟工具调用、用量）；接口直接返回 JSON 时照常解析；接口不接受 `stream_options` 或 `temperature` 时去掉该参数重发并记住 | `llm/gateway.py: read_sse` |
| 用 Pydantic AI 写阶段 | `llm/agent.py: GatewayModel` 是 Pydantic AI 的自定义模型：框架的每次模型请求都走 `LLMGateway.chat`（流式、网关重试、按用途选模型、调用记录不变）。结构化输出只用提示词模式（`PromptedOutput`，Schema 放在最后一条用户提问末尾），回复中 JSON 前后的说明文字先去掉再交给框架校验；校验失败的反馈改成中文；不发送框架自己的英文说明；关闭框架的启动横幅和联网检查更新。暂不支持框架的工具调用（工具调用仍用 `llm/tools.py`）。选型阶段（`workflow/agents.py`）先试点，现场验证通过后（12-17），**平台所有结构化输出都走框架**：`LLMGateway.structured` 就是 `llm/agent.structured`（每种输出类型一个 Agent，消息转换后带着前面的对话运行），规格、计划、测试设计、规格修订、知识增强、能力检查、需求草稿等调用方不用改。生成代码（自由文本代码块）和带工具的对话（设计助手、过程与讨论）仍走 `gateway.code` / `llm/tools.py` | `llm/agent.py`、`workflow/agents.py` |
| guided decoding | 在 Prompt 中附上 JSON Schema，用 Pydantic 校验，不合格时把具体错误反馈给模型重试（`maas` 档案默认重试 3 次） | `llm/gateway.py: structured` |
| function calling | 平台模拟工具调用：把工具清单和 JSON 回复协议写进 Prompt，平台负责解析、按 Schema 校验参数、执行工具、回传结果；纯文本回复视为最终回答；回复只宣布下一步（“我先查看……”）而没有调用工具时提醒一次再继续；`<think>` / `<analysis>` 等推理块不显示给用户 | `llm/tools.py` |
| Embedding | 关键词检索，加上 API 标识符精确加权和 API 名称精确查找；**大模型查询扩展**：每个任务调用一次大模型，把中文需求转成中英文检索词和候选 API 名，弥补中文需求与英文文档之间的差异 | `kb/service.py`、`workflow/context.py: expand_query` |
| Rerank | 可选：由大模型从候选结果中挑选并排序（`KBE_RERANK_PROVIDER=llm`） | `kb/embed.py: Reranker` |
| 公司 RAG | 以 MCP 工具的形式接入，结果与内置知识库合并 | `nodes/external.py`、`kb/service.py: _remote` |

## 5. 为中等能力模型做的设计

| 手段 | 位置 |
|---|---|
| 一步只做一件事，每一步的上下文都很短 | `workflow/stages.py` |
| 结构化输出 + Schema 校验 + 把错误反馈给模型重试 | `llm/gateway.py: structured` |
| 用户代码只需要写 `KBEMain`，入口、日志、参数读取、错误定位都由运行时负责 | `assets/kbe_runtime.bas` |
| KBE 函数库：常用操作封装成少量高层函数，减少模型直接调用 COM 的机会 | `assets/kbe_lib.bas/.json` |
| 静态检查拦截编造的 API、参数个数错误、缺少 Set、只读属性赋值、块结构错误、危险调用 | `codecheck/checker.py` |
| 修复时，把检查器指出的成员和相近 API 精确注入 Prompt | `stages.py: _members_in_issues` |
| 按模型档案控制上下文预算、检索条数、工具数量和重试次数 | `llm/profiles.py` |
| 从 R34 类型库导出的 API 作为权威依据（`complete: true` 时 API 问题按错误处理） | `kb/typelib_export.py` |
| 模型回复中没有代码（如输出额度用在推理上、只回了“失败”）不当作新版本：生成代码时换推理角色的模型重试一次，修复时仍没有代码就按“没有进展”停下并说明原因 | `llm/gateway.py: extract_code`、`RoutedGateway.code` |
| 交互程序的常见错误在检查阶段拦下：在 `Kbe.ShowForm` 之前调用 `Kbe.Arg`（会先多弹出一个输入框） | `codecheck/dotnet.py` |

模型能力提升后，把 `KBE_LLM_PROFILE` 改为 `large` 或自定义 JSON 即可，不需要改代码。

## 6. 不训练也能持续优化

1. **案例沉淀**：发布时，需求、规格和代码自动写入 `case` 知识（待审核）。
2. **修复经验**：**有效的**修复才把“错误 → 原因与修复方法”写入 `errorfix` 知识（待审核）。有效指修复后的版本通过了测试，或它之后的错误与修复前不同（`failures._signature` 判断）；修复后仍报同样错误的版本（模型猜错了原因）不写入。人工修改代码时记下它针对的错误（代码版本 `notes` 中的 `failure`），人工修复有效时由大模型根据代码改动和设计师说明总结原因与修复方法（Prompt `learn_fix.md`，用途名 `learn_fix`；调用失败时改用说明加改动片段）。
3. **知识治理**：自动沉淀的知识由管理员在“知识审核”页面采纳（可先修改）或驳回，采纳后才参与检索；任务结果反馈到被引用的片段，经常与失败任务相关的片段会提示复核。详见 [RAG.md](RAG.md) 第 3.7–3.9 节。
4. **完整追踪**：每次 LLM 调用、检索、工具调用、检查都记录为 `trace_events`，包括输入、输出、耗时和 token 数。
5. **回归评测**：`pipeline/eval/run_eval.py` 对固定需求集跑完整流程，用来比较修改 Prompt、模型档案或知识库前后的效果。

## 7. 安全

- Bridge 令牌只在数据库中保存哈希值，可以随时吊销。自动作废（`nodes/hub.py`）：新令牌从某台电脑连上后，同一用户在这台电脑（计算机名相同）上更早的令牌作废；创建后 7 天没有用过的令牌过期；本地版内置令牌 `local` 不参与。每个节点只执行其所属用户的任务。
- catia-mcp 在 Bridge 中以 `macro` 级别运行：可以建模和运行工作目录内的宏，但不能执行任意 VBScript、覆盖文件或丢弃未保存的修改。
- 所有文件操作都限制在 Bridge 的工作目录内。
- 静态检查禁止 Shell、Kill、RmDir、SendKeys、Stop、End、WScript.Shell、HTTP 对象、删除文件，以及 MsgBox / InputBox（它们会阻塞自动测试）。
- 每次测试运行前，都会弹窗征得用户同意（默认设置）。
- 设计助手中修改模型的工具调用必须由用户在页面上点“执行”确认；确认时只允许本次对话选中的工具，并重新校验参数。
- **第一期认证方式**：通过 `X-KBE-User` 请求头传递用户名（开发模式）。上线前需要对接 SSO（见第 9 节）。

## 8. 扩展点

| 扩展 | 做法 |
|---|---|
| 新的 MCP 能力（如 PLM） | 在用户电脑或服务器端增加 MCP Server；在 `nodes/` 中增加连接方式，或由服务器直接以 stdio / HTTP 连接 |
| **Teamcenter 2412** | 已作为第二个技术栈接入（见 4.1.1）：`teamcenter-mcp` 用 Java 编写（只依赖 JDK 和 SOA Java 客户端），由 Teamcenter 执行节点的 Bridge 启动。以后的“从 TC 获取测试模型”“把工具发布到 TC”只是新的工具和阶段函数 |
| CAA | 增加 `language=caa`：生成器使用 CAA 工程模板，在编译机上部署 `caa-build-mcp`（mkmk），执行阶段改为“编译 → 部署到用户电脑 → 运行” |
| .NET / Python Automation | 在服务器上编译 .NET 程序，通过 Bridge 下发 exe 并运行；Python 版可以基于 pycatia |
| 新的断言类型 | 在 `workflow/schemas.py` 中扩展 `AssertionType`，在 `workflow/verify.py` 中实现判断逻辑 |
| SSO | `api/deps.py: current_user` 增加 OIDC 模式（校验 ADFS 或公司 IdP 的 JWT），各路由不需要修改 |
| 横向扩展 | 业务 API 可以部署多实例；Bridge 连接和执行阶段需要粘性路由（按节点分片），或者增加跨进程消息通道（PostgreSQL LISTEN/NOTIFY） |

## 9. 已知限制与后续工作

- **认证**：目前是开发模式，需要对接 SSO 和角色权限（设计师、评审人、管理员）。
- **数据库迁移**：目前用 `create_all` 建表。正式上线前需要引入 Alembic。
- **SQLite 只用于开发**。生产环境使用 PostgreSQL + pgvector。
- **API 库**：内置的是一个手写的不完整样例（75 个接口），必须在现场用 `kbe-admin export-typelib` 导出 R34 类型库后替换。
- 第 [M0 现场验证清单](M0_POC.md) 中的事项需要在真实的 CATIA R34 上确认，特别是 CATScript 的编码和 `On Error` 的语义。
- 设计助手在模型不支持 function calling 时，使用平台模拟的工具调用（一次调用一个工具），效果取决于模型遵守 JSON 协议的能力，可以用 `kbe-local check` 检查。
- C# 路线已用 Mono 在 Linux 上验证过运行时和示例代码的编译；VB.NET 只经过模拟编译器的测试，需要在 Windows 上用 vbc 验证（见 M0 清单）。
- 本地版没有向量检索，关键词检索的效果依赖大模型查询扩展的质量。
- **Teamcenter**：teamcenter-mcp、Java 运行库和整条工作流只在 SOA 模拟器（`stacks/teamcenter/mcp/fake-soa`）上验证过，真实 SOA API 的签名待现场确认，见 [TEAMCENTER_M0.md](TEAMCENTER_M0.md) 第 9、10 节。
- **catia-mcp 编译包**：已在 Linux 上验证 Nuitka 编译、加载、热替换和回滚。Windows（MSVC 编译、PyInstaller exe 加载 `.pyd`、杀毒软件）待现场验证，见 M0 清单 4.1 节。
