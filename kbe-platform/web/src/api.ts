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

export const LANGUAGES = [
  { value: "catscript", label: "CATScript 宏（同时提供 .bas）" },
  { value: "vba", label: "VBA 模块" },
  { value: "csharp", label: "C# 程序（Automation，编译检查）" },
  { value: "vbnet", label: "VB.NET 程序（Automation，编译检查）" },
];
export const langLabel = (v: string) => ({ catscript: "CATScript", vba: "VBA", csharp: "C#", vbnet: "VB.NET" } as Record<string, string>)[v] ?? v;
export const editorLanguage = (v: string) => (v === "csharp" ? "csharp" : "vb");

export const fmtTime = (s?: string | null) => (s ? new Date(s).toLocaleString("zh-CN", { hour12: false }) : "-");
