// Fetch wrapper. Server edition: the login cookie goes along by itself. Development (KBE_AUTH_MODE=header):
// optional X-KBE-User header (server default user otherwise). kbe-local: the OS user.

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

// called when the server says "not signed in" (main.ts sends the page to /login)
let unauthorized: () => void = () => {};
export function onUnauthorized(fn: () => void) {
  unauthorized = fn;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function api<T = any>(path: string, init: RequestInit = {}, onResponse?: (r: Response) => void): Promise<T> {
  const headers = new Headers(init.headers);
  for (const [k, v] of Object.entries(authHeaders())) headers.set(k, v);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const r = await fetch(path, { ...init, headers });
  if (r.status === 401 && !path.startsWith("/api/auth/") && path !== "/api/me") unauthorized();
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
  onResponse?.(r);
  return r.json();
}

// a list endpoint that sends its full length in X-Total-Count
export async function apiPage<T = any>(path: string): Promise<{ items: T[]; total: number }> {
  let total = 0;
  const items = await api<T[]>(path, {}, (r) => (total = Number(r.headers.get("X-Total-Count") ?? 0)));
  return { items, total: total || items.length };
}

export const post = <T = any>(path: string, body?: unknown) =>
  api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

// the same titles as STAGE_NAMES in server workflow/actions.py
export const STAGES: { key: string; title: string }[] = [
  { key: "spec", title: "需求规格" },
  { key: "spec_review", title: "规格确认" },
  { key: "approach", title: "选型" },
  { key: "plan", title: "技术方案" },
  { key: "generate", title: "生成代码" },
  { key: "check", title: "检查/编译" },
  { key: "repair", title: "自动修复" },
  { key: "testspec", title: "测试设计" },
  { key: "execute", title: "运行验证" },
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
  { value: "pyauto", stack: "catia", label: "Python 程序（Automation，pywin32，静态检查）" },
  { value: "mcppy", stack: "catia", label: "Python（catia-mcp 工具，管理员评审后随 catia-mcp 发布）" },
  { value: "tcjava", stack: "teamcenter", label: "Java 程序（SOA 客户端，javac 编译检查）" },
];
export const langLabel = (v: string) =>
  ({ catscript: "CATScript", vba: "VBA", csharp: "C#", vbnet: "VB.NET", tcjava: "Java", mcppy: "Python（catia-mcp）", pyauto: "Python" } as Record<string, string>)[v] ?? v;
export const languageStack = (v: string) => LANGUAGES.find((l) => l.value === v)?.stack ?? "catia";
export const editorLanguage = (v: string) =>
  ({ csharp: "csharp", tcjava: "java", mcppy: "python", pyauto: "python" } as Record<string, string>)[v] ?? "vb";

export const fmtTime = (s?: string | null) => (s ? new Date(s).toLocaleString("zh-CN", { hour12: false }) : "-");

const range = (min?: number | null, max?: number | null, unit = "") =>
  min != null && max != null ? `${min}～${max}${unit}` : min != null ? `≥ ${min}${unit}` : max != null ? `≤ ${max}${unit}` : "";
const ORDER: Record<string, string> = { increasing: "严格递增", decreasing: "严格递减", non_decreasing: "不减", non_increasing: "不增" };
// One test assertion in words, for the test design and the test results.
export function assertionText(a: any): string {
  const tol = a.tolerance != null ? `（±${a.tolerance}）` : a.rel_tolerance != null ? `（相对误差 ${a.rel_tolerance}）` : "";
  const where = a.parent ? `${a.parent} 中` : "";
  const want = a.order ? ORDER[a.order] ?? a.order : a.min != null || a.max != null ? `在 ${range(a.min, a.max)}` : `= ${a.expected}${tol}`;
  switch (a.type) {
    case "macro_ok": return "运行完成，没有错误";
    case "macro_error": return `按预期报错${a.text ? `，报错包含“${a.text}”` : ""}`;
    case "update_ok": return "零件更新无错误";
    case "object_exists": return `${where}存在对象 ${a.name}`;
    case "object_absent": return `${where}不存在对象 ${a.name}`;
    case "model_unchanged": return "运行前后模型没有变化（无新增、无删除）";
    case "object_count": {
      const what = [a.name_prefix && `名称以 ${a.name_prefix} 开头`, a.type_contains && `类型含 ${a.type_contains}`].filter(Boolean).join("、");
      return `${where}${what || "对象"}的数量为 ${a.expected != null ? a.expected : range(a.min, a.max) || "任意"}`;
    }
    case "parameter_value": return `参数 ${a.name} = ${a.expected}${tol}`;
    case "result_value": return `输出结果 ${a.name} ${want}`;
    case "volume_between": return `${a.body ? `实体 ${a.body} 的` : ""}体积在 ${range(a.min, a.max, " mm³")}`;
    case "log_contains": return `日志包含“${a.text}”`;
    case "tool_value": {
      const args = a.args && Object.keys(a.args).length ? `(${Object.entries(a.args).map(([k, v]) => `${k}=${JSON.stringify(v)}`).join(", ")})` : "";
      const target = `${a.tool}${args}${a.path ? ` → ${a.path}` : ""}`;
      return `${target} ${want}`;
    }
    default: return JSON.stringify(a);
  }
}
