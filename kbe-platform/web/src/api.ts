// Thin fetch wrapper. Phase 1 auth: the user name is sent as X-KBE-User (see server api/deps.py).

export function currentUser(): string {
  try {
    return localStorage.getItem("kbe.user") || "dev";
  } catch {
    return "dev";
  }
}

export function setCurrentUser(name: string) {
  try {
    localStorage.setItem("kbe.user", name);
  } catch {
    /* storage unavailable */
  }
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function api<T = any>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("X-KBE-User", currentUser());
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
  { key: "check", title: "静态检查" },
  { key: "repair", title: "自动修复" },
  { key: "testspec", title: "测试设计" },
  { key: "execute", title: "CATIA 运行验证" },
  { key: "review", title: "人工评审" },
  { key: "publish", title: "发布" },
  { key: "done", title: "完成" },
];

export const STATUS: Record<string, { color: string; text: string }> = {
  queued: { color: "default", text: "排队中" },
  running: { color: "processing", text: "运行中" },
  waiting_human: { color: "warning", text: "待人工处理" },
  waiting_node: { color: "purple", text: "等待执行节点" },
  needs_human: { color: "error", text: "需人工介入" },
  failed: { color: "error", text: "失败" },
  done: { color: "success", text: "完成" },
  cancelled: { color: "default", text: "已取消" },
};

export const fmtTime = (s?: string | null) => (s ? new Date(s).toLocaleString("zh-CN", { hour12: false }) : "-");
