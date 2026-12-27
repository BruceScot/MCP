"""Regenerate docs/architecture.html from the repository (function library, catia-mcp tools, commit).

    python kbe-platform/docs/arch/gen_architecture.py
"""
import html, json, re, glob, subprocess
from pathlib import Path
HERE = Path(__file__).resolve().parent
R = str(HERE.parents[2])
A = f"{R}/stacks/catia/stack/src/kbe_stack_catia/assets"
E = html.escape
vba = json.load(open(f"{A}/kbe_lib.json", encoding="utf-8"))["functions"]
net = json.load(open(f"{A}/dotnet/kbe_lib.json", encoding="utf-8"))["functions"]
sample = json.load(open(f"{A}/sample_api_v5r34.json", encoding="utf-8"))
libs = {}
for i, v in sample["interfaces"].items():
    libs.setdefault(v.get("library", ""), []).append(i)
commit = subprocess.run(["git", "-C", R, "log", "-1", "--format=%h"], capture_output=True, text=True).stdout.strip()
tools = {}
for f in sorted(glob.glob(f"{R}/stacks/catia/mcp/src/catia_mcp/tools/*.py")):
    s = open(f).read()
    for m in re.finditer(r'@tool\("(\w+)", tier="(\w+)"[^)]*\)\s*\n(?:@[^\n]*\n)*def (catia_\w+)', s):
        tools.setdefault(m.group(1), []).append((m.group(3), m.group(2)))
ntools = sum(len(v) for v in tools.values())
TOOLGROUP = {"session": "会话与诊断", "documents": "文档", "part": "零件设计", "sketch": "草图", "gsd": "线框与曲面", "parameters": "参数与公式", "properties": "属性与材料",
             "measure": "测量", "assembly": "装配", "drawing": "工程图", "export": "导出", "view": "视图", "batch": "批处理", "script": "宏与程序"}

def chips(items, cls="chip"):
    return "".join(f'<span class="{cls}">{x}</span>' for x in items)

def table(head, rows, cls=""):
    th = "".join(f"<th>{h}</th>" for h in head)
    tr = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<div class="tw"><table class="{cls}"><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table></div>'

def code(x): return f"<code>{E(x)}</code>"

# ---------- function library rows
NETMAP = {k: k for k in net}
librows = []
for name, h in vba.items():
    short = name.replace("KBE_", "")
    n = net.get(short)
    sig = f"{name}({', '.join(h['params'])})" + (f" As {h['returns']}" if h.get("returns") else "")
    nsig = (f"Kbe.{short}({', '.join(n['params'])})" + (f" → {n['returns']}" if n.get('returns') else "")) if n else "—"
    layer = "运行时" if short in ("Step", "Log", "Result", "Message", "Fail", "Arg") else "函数库"
    librows.append([f'<span class="pill {"rt" if layer=="运行时" else "lib"}">{layer}</span>', code(sig), code(nsig), E(h["doc"])])
extra_net = [k for k in net if "KBE_" + k not in vba]
for k in extra_net:
    n = net[k]
    librows.append(['<span class="pill rt">运行时</span>', "—", code(f"Kbe.{k}" + (f"({', '.join(n['params'])})" if n.get('params') else "") + (f" → {n['returns']}" if n.get('returns') else "")), E(n.get("doc", ""))])

toolrows = []
for g, lst in tools.items():
    toolrows.append([f"<b>{TOOLGROUP.get(g, g)}</b><div class='sub'>{g}</div>", " ".join(f'<span class="tool t-{t}" title="{t}">{n.replace("catia_", "")}</span>' for n, t in lst)])

liblist = "".join(f'<div class="lib"><b>{E(k or "—")}</b><span>{len(v)} 个接口</span><div class="sub">{E(", ".join(v[:6]))}{" …" if len(v) > 6 else ""}</div></div>' for k, v in sorted(libs.items(), key=lambda x: -len(x[1])))

STAGES = [
    ("spec", "需求规格", "大模型", "需求 + 检索（规范 / 案例 / 文档）→ RequirementSpec（输入、前提、功能、输出、验收、待确认问题）"),
    ("spec_review", "规格确认", "设计师", "确认、编辑或驳回；可与 AI 讨论规格（AI 检索知识库），并生成修订版供核对；有待确认问题时必停"),
    ("plan", "实现方案", "大模型", "规格 + API（精确 + 检索）+ 案例 → Plan（步骤、每步用到的 API、风险）"),
    ("generate", "生成代码", "大模型", "方案 + API 签名 + KBE 函数库 + 编码约定 → 业务代码（KBEMain / KbeTool.Run）"),
    ("check", "检查 / 编译", "平台 / 节点", "VBA：静态检查；C# / VB.NET：预检查 + 在执行节点上编译"),
    ("repair", "自动修复", "大模型", "按失败类型检索 API 与修复经验 → 新版本代码；不限轮数，同样的错误重复出现时停下"),
    ("testspec", "测试设计", "大模型", "TestSpec：准备步骤（catia-mcp 工具）、输入参数、断言（result_value 等）"),
    ("execute", "CATIA 验证", "执行节点", "设计师确认后，在本机 CATIA 中准备模型、运行宏 / 程序、读取日志并校验断言"),
    ("review", "人工评审", "设计师", "查看代码、测试和追踪；通过或退回修改（require_review）"),
    ("publish", "发布", "平台", "写入工具库（源码、README、测试规格、.NET 二进制）；沉淀案例和修复经验（待审核）"),
    ("done", "完成", "—", "使用反馈记入被检索的知识片段"),
]
stage_html = "".join(
    f'<li class="stage {"human" if who == "设计师" else ""}"><div class="sn">{i:02d}</div><div><div class="st">{t} <code>{k}</code></div>'
    f'<div class="sw">{who}</div><div class="sd">{E(d)}</div></div></li>'
    for i, (k, t, who, d) in enumerate(STAGES, 1))


STATUSES = ["queued 排队", "running 执行中", "waiting_human 等待人工", "waiting_node 等待执行节点", "needs_human 需人工处理", "done 完成", "failed 失败", "cancelled 已取消"]
status_html = "".join(f"<span>{E(s)}</span>" for s in STATUSES)

proto = table(["环节", "CATScript / VBA", "C# / VB.NET"], [
    ["入口", code("KBE_TestMain(logPath, argText)") + "：由测试宏调用", code("KbeTool.exe <logPath> <argText>")],
    ["参数", code("KBE_Arg(name, default)") + " 读取 TestSpec.inputs", code("Kbe.Arg(name, def)")],
    ["日志", "START / STEP name / LOG … / RESULT key=value / END / ERROR step=[…] msg", "同左（同一解析器 workflow/verify.py）"],
    ["结果", code("KBE_Result(key, value)") + " → 断言 result_value", code("Kbe.Result(key, value)")],
    ["失败", "运行时错误被 KBE_Run 捕获，写 ERROR 并带当前步骤", "异常由 KbeHost.Run 捕获，退出码非 0"],
    ["交互", "测试时 " + code("KBE_Message") + " 只写日志；禁止 MsgBox / InputBox", "同左；禁止 MessageBox / Console.ReadLine"],
])
deliv = table(["语言", "交付文件（工具库 / tool_releases.files）"], [
    ["CATScript", code("<名称>.CATScript") + "（运行时 + 函数库 + 业务代码合并）、" + code("README.md")],
    ["VBA", code("<名称>.bas") + "、" + code("README.md")],
    ["C# / VB.NET", ", ".join(code(x) for x in ["KbeRuntime.cs", "KbeLib.cs", "KbeEntry.cs|vb", "KbeTool.cs|vb", "build.cmd", "README.md"]) + "；以及在执行节点上编译出的 " + code("KbeTool.exe") + "、" + code("Kbe.Runtime.dll")],
])

checks = table(["检查", "适用", "实现", "内容"], [
    ["VBA 静态检查", "CATScript / VBA", code("codecheck/vba.py · checker.py"), "语法块配对（If/For/Sub…）、" + code("Next i") + " 等 CATIA 不接受的写法、保留名（CATMain / KBE_TestMain / KBE_Run）、重复定义、模块级语句、入口 KBEMain、对象赋值缺 Set、禁止的标识符 / 成员 / ProgID（删除文件、启动进程等）、MsgBox / InputBox、代码大小；按 API 表沿调用链推断类型，校验接口成员是否存在、参数个数，给出相近成员名"],
    [".NET 预检查", "C# / VB.NET", code("codecheck/dotnet.py: lint"), "入口 KbeTool.Run、保留名、禁止的 API（Process.Start、删除文件、退出进程…）、交互调用、语法"],
    ["编译", "C# / VB.NET", "Bridge " + code("build") + " 操作", ".NET Framework 4.x 自带 csc / vbc（无需 Visual Studio）；编译输出按行号映射回业务代码，“缺少成员”错误附 API 表中的相近成员"],
    ["运行验证", "全部", code("workflow/verify.py"), "解析日志：ERROR 行、RESULT 值、断言（macro_ok、log_contains、result_value、update_ok、object_count、parameter_value、volume_between）"],
    ["语言注册表", "全部", code("codecheck/languages.py"), "每种语言的扩展名、Prompt 片段、检查器、运行方式；新增语言只在这里注册"],
])

kinds = table(["类型 kind", "来源", "默认权威度", "说明"], [
    [code("rule"), "assets/rules/rules_catia.md（通用建模规则）、各语言的 rules_*.md 和 coding_rules.md；手工", "3 官方规范", "代码约定整段放进提示词，不参与检索；公司设计规范参与检索"],
    [code("api"), "类型库导出 JSON（import-api）、CHM（ingest-chm）", "2", "每个接口成员一张卡片；同时写入 api_interfaces / api_members 两张表"],
    [code("module"), "assets/module_cards.md（首次启动写入，可编辑）", "2", "模块卡片：一个 CATIA 模块能做什么、入口、核心接口、常见的坑；选型定模块后放进后续阶段的系统提示，检索按模块加权"],
    [code("funclib"), "kbe_lib.json", "2", "KBE 函数库说明"],
    [code("doc"), "md / txt / html / docx / pdf 上传或 ingest", "1", "设计规范、操作说明等"],
    [code("code"), ".bas / .CATScript / .cs / .vb", "1", "按过程切分，片段头附所在文件、模块声明、调用与被调用关系"],
    [code("case"), "发布时自动沉淀；手工", "自动：待审核 0 → 采纳后 2", "需求 + 规格 + 最终代码"],
    [code("errorfix"), "发布时自动沉淀（修复回路中出现过的错误）", "同上", "错误 → 原因 → 修复"],
    [code("recipe"), "录制宏、文档整理成配方、发布时整理", "同上", "操作配方：一项操作的调用链，与语言无关"],
])

stagerag = table(["阶段", "检索内容", "查询"], [
    ["spec", "rule · case · doc", "需求标题 + 描述（+ 查询扩展）"],
    ["plan", "api（精确 + 检索）· case · code", "规格中的功能和输出"],
    ["generate", "api（方案中列出的成员精确查询）· case · code；函数库和编码约定直接注入", "方案步骤"],
    ["repair", "errorfix · api · case，按失败类型组织查询（static / compile / runtime / assertion / review）", code("repair_queries(failure, spec_q)")],
    ["规格讨论", "rule · case · doc 预先检索；对话中 kb_search / kb_api 工具（模拟工具调用）", "当前规格 + 设计师的问题"],
    ["设计助手", "kb_search / kb_api 工具；CATIA 只读工具直接执行，修改模型的工具先确认", "用户对话"],
])

evaltbl = table(["配置（134 条用例：api 100 · lib 16 · rule 10 · lang 8）", "R@1", "R@3", "R@5", "MRR", "API R@5", "语言 R@1"], [
    ["R0 代码（BM25 + 领域词表）", "0.38", "0.60", "0.70", "0.50", "0.60", "0.50"],
    ["+ API 名反向中文标注 + 语言加权", "0.49", "0.71", "0.78", "0.60", "0.70", "1.00"],
    ["+ 领域词表补充 32 个通用词（R1，偏乐观）", "<b>0.61</b>", "<b>0.82</b>", "<b>0.90</b>", "<b>0.72</b>", "0.86", "1.00"],
    ["+ BGE-M3 + 重排 + 离线增强 + CHM", "待在 GPU 机器上测", "", "", "", "", ""],
]) + '<p class="note">' + code("eval/rag_eval.py") + " 评测；" + code("eval/mine_cases.py") + " 从已完成的任务挖掘真实用例；单元测试 " + code("test_rag_eval.py") + " 要求 R@5 ≥ 0.75。</p>"

profiles = table(["档案", "上下文", "输出", "结构化输出", "原生工具", "JSON 重试", "API 条数", "资料条数", "Prompt 字符", "助手步数"], [
    [code("small"), "16k", "2048", "guided_json", "否", "3", "8", "4", "12000", "8"],
    [code("medium"), "32k", "4096", "json_schema", "是", "2", "12", "6", "24000", "12"],
    [code("maas") + "（默认）", "32k", "4096", "prompt", "否", "3", "12", "6", "24000", "12"],
    [code("large"), "128k", "8192", "json_schema", "是", "1", "30", "12", "80000", "30"],
]) + '<p class="note">KBE_LLM_PROFILE 可以是内置名称，也可以是 JSON 文件路径。默认 maas 档案对应“只有 /chat/completions”的模型。</p>'
purposes = chips(["spec", "spec_chat", "spec_revise", "plan", "generate", "repair", "testspec", "expand", "enrich", "rerank", "assistant"])

ops = table(["操作 op", "方向", "说明"], [
    [code("mcp"), "<span class='nw'>平台 → 节点</span>", "JSON-RPC 透传给 catia-mcp（tools/list、tools/call）"],
    [code("file_put / file_get"), "<span class='nw'>平台 ↔ 节点</span>", "写入测试宏、程序源码；读回日志和结果，路径限制在 run_dir 下"],
    [code("consent"), "<span class='nw'>平台 → 节点</span>", "运行前在设计师电脑上弹窗确认（Bridge 配置 consent=true 时）"],
    [code("build"), "<span class='nw'>平台 → 节点</span>", "运行 build.cmd 编译 C# / VB.NET，返回编译输出"],
    [code("restart_mcp"), "<span class='nw'>平台 → 节点</span>", "CATIA 卡死或重启后重启 catia-mcp 子进程"],
    [code("hello / mcp_state"), "<span class='nw'>节点 → 平台</span>", "令牌认证、主机名、工具清单；catia-mcp 状态；WebSocket ping 保活，断线自动重连"],
])
tooltbl = table(["分组", "工具（去掉 catia_ 前缀）"], toolrows)

modules = table(["目录", "职责", "关键文件"], [
    [code("server/…/api"), "HTTP 接口、用户与权限（current_user / require_admin）", "requirements, tasks, kb, releases, nodes, system, assistant, serializers, deps"],
    [code("server/…/workflow"), "状态机、各阶段、检索上下文组装、运行验证", "engine.py, stages.py, context.py, actions.py, task_chat.py, verify.py, schemas.py"],
    [code("server/…/kb"), "知识库：入库、切分、BM25、向量、稀疏、术语表、CHM、增强、后台任务", "service.py, textindex.py, chunking.py, ingest.py, chm.py, embed.py, enrich.py, glossary.py, jobs.py, typelib_export.py"],
    [code("server/…/llm"), "模型网关、档案、工具调用模拟、Fake 模型", "gateway.py, profiles.py, tools.py, fake.py"],
    [code("server/…/codecheck"), "VBA 静态检查、.NET 预检查与交付物、API 模型、语言注册表", "vba.py, checker.py, dotnet.py, apimodel.py, runtime.py, languages.py"],
    [code("server/…/nodes"), "Bridge 连接管理、MCP 客户端、外部 MCP", "hub.py, mcp_client.py, protocol.py, external.py"],
    [code("server/…/mcp_servers"), "对外 MCP：知识库检索、代码检查", "kb.py, code.py"],
    [code("server/…/prompts"), "Prompt 模板（Markdown）", "spec, spec_chat, spec_revise, plan, generate, repair, testspec, expand, enrich, assistant, system"],
    [code("server/…/assets"), "运行时、函数库、编码约定、术语表、API 样例", "kbe_runtime.bas, kbe_lib.bas/json, coding_rules.md, glossary.json, sample_api_v5r34.json, dotnet/*"],
    [code("server/…/local.py"), "本地版：读 toml、拉起 catia-mcp / kbe-embed、内置 Bridge", "kbe-local init / check / run"],
    [code("bridge/"), "执行节点：relay、确认弹窗、编译、模拟 CATIA", "kbe_bridge/relay.py, fake-mcp"],
    [code("embed/"), "向量 / 稀疏 / 重排服务（OpenAI 兼容）", "app.py, backends.py：/v1/embeddings, /v1/sparse, /v1/rerank"],
    [code("web/"), "Vue 3 前端", "pages/*.vue, api.ts, review.ts"],
    [code("eval/"), "检索评测", "rag_eval.py, rag_cases.json, rag_fixtures.json, mine_cases.py"],
    [code("catia-mcp/"), "CATIA V5 MCP 服务（独立包）", f"{ntools} 个工具，tools/*.py"],
    [code("deploy/"), "Windows 安装脚本、nginx、WinSW", "local/, windows/, nginx/"],
])

TABLEDOC = {
    "users": "用户与角色（admin_users 配置决定管理员）", "bridge_tokens": "执行节点令牌（只存哈希）", "nodes": "执行节点：主机、在线状态、工具清单",
    "requirements": "需求：标题、描述、语言", "tasks": "任务状态机：stage、status、repair_round、context（spec / plan / test_spec / last_failure）",
    "code_versions": "代码版本：来源 generate / repair / human，检查结果", "test_runs": "CATIA 运行：日志、断言、耗时",
    "approvals": "人工确认记录（规格、评审）", "trace_events": "追踪：每次大模型调用、检索、工具调用、检查",
    "knowledge_docs": "知识文档：kind、origin、enabled、status、language、authority、review", "knowledge_chunks": "知识片段：text、terms（BM25）、embedding、sparse、enrichment、stats",
    "api_interfaces": "CATIA 接口：基类、类型库、说明", "api_members": "接口成员：方法 / 属性、参数、返回类型", "tool_releases": "工具库：版本与文件", "system_meta": "键值：网页设置、术语表、索引版本等",
}
tables_html = table(["表", "内容"], [[code(k), E(v)] for k, v in TABLEDOC.items()])

API = [
    ("需求", "/api/requirements", "POST 新建 · GET 列表 · GET /{id} · POST /{id}/tasks 重新运行"),
    ("任务", "/api/tasks", "GET 列表 / 详情 · /{id}/trace · /{id}/trace/{eid} · /{id}/code/{v}/full · POST approve / reject / retry / cancel · POST /{id}/chat 讨论（含规格确认） · /{id}/chat-conclude 生成结论 · POST /{id}/spec-revise 生成修订版规格 · POST /{id}/skip · /{id}/restart · POST /{id}/code 人工修改 · POST /check"),
    ("知识库", "/api/kb", "search · api/{name} · stats · docs（GET / POST / PATCH / DELETE）· upload · import-api · import-chm · rag · jobs"),
    ("知识审核", "/api/kb/review", "GET 列表 · GET /count · POST /{id}（approve / reject，管理员）· GET /api/kb/feedback/flagged"),
    ("术语表", "/api/kb/glossary", "GET · PUT /terms · DELETE /terms/{zh} · POST /mine · POST /candidates/{zh}/dismiss"),
    ("工具库", "/api/releases", "GET 列表 · /{id}/files/{name} 下载"),
    ("节点", "/api/nodes · /api/bridge-tokens", "节点列表、工具清单；令牌创建 / 列表 / 吊销"),
    ("系统", "/api", "health · me · system · system/settings（GET / PUT / DELETE）· system/llm-test · system/external-mcp"),
    ("设计助手", "/api/assistant", "GET tools 分组工具和预设 · POST status CATIA 状态 · POST chat 多轮对话（修改模型的工具返回 pending，带 confirmed 再次调用才执行）"),
    ("WebSocket", "/ws/bridge", "Bridge 连接（令牌）；任务进度由前端轮询"),
]
api_html = table(["分组", "路径", "接口"], [[E(a), code(b), E(c)] for a, b, c in API])

config_html = table(["分组", "环境变量（KBE_ 前缀）", "说明"], [
    ["数据", code("DATABASE_URL · DATA_DIR"), "SQLite 或 PostgreSQL；文件目录"],
    ["大模型", code("LLM_PROVIDER · LLM_BASE_URL · LLM_API_KEY · LLM_MODEL · LLM_PROFILE · LLM_TIMEOUT_S"), "openai | fake；档案见第 07 节"],
    ["向量", code("EMBED_PROVIDER · EMBED_BASE_URL · EMBED_MODEL · EMBED_DIM"), "none | openai | hash"],
    ["稀疏", code("SPARSE_PROVIDER"), "none | openai（kbe-embed --sparse）| hash"],
    ["重排", code("RERANK_PROVIDER · RERANK_BASE_URL · RERANK_MODEL"), "none | openai | llm"],
    ["检索", code("RAG_QUERY_EXPANSION · API_DB_PATH"), "auto | on | off；API 表 JSON"],
    ["公司 RAG", code("RAG_MCP_SERVER · RAG_MCP_TOOL · RAG_MCP_ARGS · RAG_MCP_KINDS"), "预留：外部 MCP 中的检索工具"],
    ["外部 MCP", code("EXTERNAL_MCP"), "预留：[{name, command | url, headers}]"],
    ["工作流", code("WORKER_CONCURRENCY · MAX_REPAIR_ROUNDS · REQUIRE_SPEC_APPROVAL · REQUIRE_REVIEW · MACRO_TIMEOUT_S · MACRO_ENCODING · DOTNET_BUILD_TIMEOUT_S"), "可在网页“系统 → 设置”中覆盖"],
    ["用户", code("DEV_DEFAULT_USER · ADMIN_USERS · CORS_ORIGINS · WEB_DIST"), "SSO 接入前的开发用户；管理员名单"],
]) + '<p class="note">本地版写在 kbe-local.toml 的 [llm] [rag] [catia] [workflow] 等节中，由 local.py 转换成上述变量。</p>'

cli_html = table(["命令", "用途"], [
    [code("kbe-local init | check | run [--fake-catia]"), "本地版：生成配置、测试大模型、启动"],
    [code("kbe-server"), "正式方案的后台服务"],
    [code("kbe-admin init-db"), "建表并写入内置知识"],
    [code("kbe-admin export-typelib"), "（Windows + CATIA）导出 V5R34 类型库为 API JSON"],
    [code("kbe-admin import-api <json>"), "替换 API 表"],
    [code("kbe-admin ingest <files/folders>"), "增量导入文档和代码"],
    [code("kbe-admin ingest-chm <V5Automation.chm>"), "导入 CATIA Automation 帮助"],
    [code("kbe-admin enrich | embed | reembed"), "离线增强、计算向量"],
    [code("kbe-admin rag-status | search"), "索引状态、命令行检索"],
    [code("kbe-bridge run | fake-mcp"), "执行节点、CATIA 模拟器"],
    [code("kbe-embed serve [--sparse] [--device cuda]"), "向量服务（GPU）"],
    [code("python eval/rag_eval.py · eval/mine_cases.py"), "检索评测、挖掘用例"],
])

extend = table(["扩展点", "接入位置", "状态"], [
    ["SSO（OIDC）", code("api/deps.py: current_user"), "预留"],
    ["Git 服务", "工具库发布（stages.publish）、知识库 ingest", "预留"],
    ["公司 MaaS", "KBE_LLM_BASE_URL / MODEL，档案 maas", "配置即可"],
    ["公司 RAG", "KBE_RAG_MCP_SERVER（外部 MCP）", "预留"],
    ["公司 Agent 平台", "KBE_EXTERNAL_MCP；或调用平台的 kb-mcp / code-mcp", "预留"],
    ["Teamcenter 2412", "外部 MCP 工具（设计助手、测试准备）", "计划"],
    ["PostgreSQL + pgvector", "KBE_DATABASE_URL；Alembic 迁移", "已支持，待部署"],
    ["nginx / HTTPS", "deploy/nginx/kbe.conf", "已提供，待部署"],
    ["新语言", "codecheck/languages.py 注册 + prompts + 运行时资产", "架构支持"],
    ["CAA（C++）", "新语言 + Bridge 构建操作", "第二期"],
    ["更强的模型", "KBE_LLM_PROFILE（large 或 JSON），不改代码", "配置即可"],
])

tpl = open(HERE / "template.html", encoding="utf-8").read()
rep = {
    "%%COMMIT%%": commit, "%%NTOOLS%%": str(ntools), "%%STAGES%%": stage_html, "%%STATUSES%%": status_html,
    "%%LIBTABLE%%": table(["层", "VBA / CATScript", ".NET（Kbe 静态类）", "说明"], librows, "fn"), "%%PROTO%%": proto, "%%DELIV%%": deliv,
    "%%NIFACE%%": str(len(sample["interfaces"])), "%%LIBS%%": liblist, "%%CHECKS%%": checks, "%%KINDS%%": kinds,
    "%%STAGERAG%%": stagerag, "%%EVAL%%": evaltbl, "%%PROFILES%%": profiles, "%%PURPOSES%%": purposes, "%%OPS%%": ops,
    "%%TOOLS%%": tooltbl, "%%MODULES%%": modules, "%%TABLES%%": tables_html, "%%API%%": api_html, "%%CONFIG%%": config_html,
    "%%CLI%%": cli_html, "%%EXTEND%%": extend,
}
for k, v in rep.items():
    tpl = tpl.replace(k, v)
assert "%%" not in tpl, re.findall(r"%%\w+%%", tpl)
open(f"{R}/kbe-platform/docs/architecture.html", "w", encoding="utf-8").write(tpl)
print("ok", len(tpl), ntools, len(librows), len(sample["interfaces"]))
