// Fetch wrapper. Phase 1 auth: optional X-KBE-User header (server default user otherwise; kbe-local = OS user).

export function currentUser(): string {
  try {
    return localStorage.getItem("kbe.user") || "";
  } catch {
    return "";
  }
}

export function setCurrentUser(name: string) {
  try {
    if (name) localStorage.setItem("kbe.user", name);
    else localStorage.removeItem("kbe.user");
  } catch {
    /* storage unavailable */
  }
}

export function authHeaders(): Record<string, string> {
  const u = currentUser();
  return u ? { "X-KBE-User": u } : {};
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function api<T = any>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  for (const [k, v] of Object.entries(authHeaders())) headers.set(k, v);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const r = await fetch(path, { ...init, headers });
  if (!r.ok) {
    let msg = r.statusText;
    try {
      const j = await r.json();
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail ?? j);
    } catch {
      /* not json */
    }
    throw new ApiError(r.status, msg);
  }
  return r.json();
}

export const post = <T = any>(path: string, body?: unknown) =>
  api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

export const STAGES: { key: string; title: string }[] = [
  { key: "spec", title: "需求规格" },
  { key: "spec_review", title: "规格确认" },
  { key: "plan", title: "方案" },
  { key: "generate", title: "生成代码" },
  { key: "check", title: "检查/编译" },
  { key: "repair", title: "自动修复" },
  { key: "testspec", title: "测试设计" },
  { key: "execute", title: "CATIA 验证" },
  { key: "review", title: "人工评审" },
  { key: "publish", title: "发布" },
  { key: "done", title: "完成" },
];

export type TagType = "primary" | "success" | "warning" | "danger" | "info";
export const STATUS: Record<string, { type: TagType; text: string }> = {
  queued: { type: "info", text: "排队中" },
  running: { type: "primary", text: "运行中" },
  waiting_human: { type: "warning", text: "待人工处理" },
  waiting_node: { type: "warning", text: "等待执行节点" },
  needs_human: { type: "danger", text: "需人工介入" },
  failed: { type: "danger", text: "失败" },
  done: { type: "success", text: "完成" },
  cancelled: { type: "info", text: "已取消" },
};

// Technology stacks: a requirement's stack follows from its language (server: stacks.py).
export const STACKS = [
  { value: "catia", label: "CATIA V5", hint: "在设计师电脑的 CATIA 中运行和验证" },
  { value: "teamcenter", label: "Teamcenter", hint: "SOA Java 程序，在 Teamcenter 测试环境中运行和验证" },
];
export const stackLabel = (v?: string | null) => STACKS.find((s) => s.value === (v || "catia"))?.label ?? v ?? "";
export const stackTag = (v?: string | null) => ((v || "catia") === "teamcenter" ? "warning" : "primary");

export const LANGUAGES = [
  { value: "catscript", stack: "catia", label: "CATScript 宏（同时提供 .bas）" },
  { value: "vba", stack: "catia", label: "VBA 模块" },
  { value: "csharp", stack: "catia", label: "C# 程序（Automation，编译检查）" },
  { value: "vbnet", stack: "catia", label: "VB.NET 程序（Automation，编译检查）" },
  { value: "mcppy", stack: "catia", label: "Python（catia-mcp 工具，管理员评审后随 catia-mcp 发布）" },
  { value: "tcjava", stack: "teamcenter", label: "Java 程序（SOA 客户端，javac 编译检查）" },
];
export const langLabel = (v: string) =>
  ({ catscript: "CATScript", vba: "VBA", csharp: "C#", vbnet: "VB.NET", tcjava: "Java", mcppy: "Python（catia-mcp）" } as Record<string, string>)[v] ?? v;
export const languageStack = (v: string) => LANGUAGES.find((l) => l.value === v)?.stack ?? "catia";
export const editorLanguage = (v: string) =>
  ({ csharp: "csharp", tcjava: "java", mcppy: "python" } as Record<string, string>)[v] ?? "vb";

export const fmtTime = (s?: string | null) => (s ? new Date(s).toLocaleString("zh-CN", { hour12: false }) : "-");
