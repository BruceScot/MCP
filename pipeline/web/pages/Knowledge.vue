<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { Upload } from "@element-plus/icons-vue";
import PageHeader from "@shared/components/PageHeader.vue";
import { api, authHeaders, fmtTime, post, STACKS } from "@shared/api";
import { KINDS, kindLabel } from "../kinds";

const ENRICH_KINDS = ["code", "doc", "rule", "case", "api"];
const JOB_NAMES: Record<string, string> = {
  embed: "补全向量", reembed: "重建全部向量", sparse: "计算稀疏向量", enrich: "离线增强", backfill: "补全检索词", retokenize: "重新分词", chm: "导入 CHM 帮助", recipe: "整理配方",
};
const LANGS = [
  { value: "catscript", label: "CATScript" },
  { value: "vba", label: "VBA" },
  { value: "csharp", label: "C#" },
  { value: "vbnet", label: "VB.NET" },
  { value: "pyauto", label: "Python" },
  { value: "tcjava", label: "Java（TC）" },
];
// knowledge of every stack, or shared by all ("common"); NULL in the database = CATIA
const KB_STACKS = [...STACKS.map((s) => ({ value: s.value, label: s.label })), { value: "common", label: "通用" }];
const langLabel = (l: string | null) => LANGS.find((x) => x.value === l)?.label ?? "";
const AUTHORITY = ["自动沉淀（未审核）", "一般资料", "已审核 / 已发布", "官方规范"];
const STATUS: Record<string, { label: string; type: string }> = {
  approved: { label: "生效", type: "success" },
  pending: { label: "待审核", type: "warning" },
  rejected: { label: "已驳回", type: "info" },
};

const stats = ref<any>(null);
const rag = ref<any>(null);
const docs = ref<any[]>([]);
const page = ref(1);
const PAGE_SIZE = 15;
const pagedDocs = computed(() => docs.value.slice((page.value - 1) * PAGE_SIZE, page.value * PAGE_SIZE));
const kindFilter = ref("");
const keyword = ref("");
const sortBy = ref("new");
// macro samples / whether a recipe was drafted from the document
const recipeFilter = ref("");
const RECIPE_FILTERS = [
  { value: "samples", label: "示例宏" },
  { value: "samples_todo", label: "示例宏 · 未做配方" },
  { value: "made", label: "已做配方" },
  { value: "todo", label: "未做配方" },
];
const docTotal = ref(0);
const filtered = computed(() => !!(keyword.value.trim() || kindFilter.value || statusFilter.value || stackFilter.value || recipeFilter.value));
const statusFilter = ref("");
const searchLang = ref("");
const searchStack = ref("catia");
const stackFilter = ref("");
const uploadStack = ref("catia");
const glossary = ref<any>(null);
const term = reactive({ zh: "", en: "" });
const glossaryOpen = ref(false);
const q = ref("");
const kinds = ref<string[]>([]);
const hits = ref<any[] | null>(null);
const searching = ref(false);
const apiName = ref("");
const apiResult = ref<any>(null);
const adding = ref(false);
const enrichOpen = ref(false);
const enrich = reactive({ kinds: ["code", "doc", "rule", "case"] as string[], limit: undefined as number | undefined });
const form = reactive({ kind: "rule", title: "", content: "", stack: "catia" });
const uploadKind = ref("doc");
const headers = authHeaders();

const totalChunks = computed(() => (rag.value ? Object.values(rag.value.chunks as Record<string, number>).reduce((a, b) => a + b, 0) : 0));
const totalEnriched = computed(() => (rag.value ? Object.values(rag.value.enriched as Record<string, number>).reduce((a, b) => a + b, 0) : 0));
const degraded = computed(() => Object.keys(rag.value?.degraded ?? {}).map((k) => (k === "sparse" ? "稀疏向量服务" : "向量服务")).join("、"));
const degradedError = computed(() => Object.values(rag.value?.degraded ?? {}).map((v: any) => v.error).join("；"));
const running = computed(() => (rag.value?.jobs ?? []).some((j: any) => j.state === "running"));
const docCount = computed(() => (stats.value ? Object.values(stats.value.docs as Record<string, number>).reduce((a, b) => a + b, 0) : 0));

async function loadRag() {
  rag.value = await api("/api/kb/rag");
}
function loadDocs() {
  const params = new URLSearchParams({ limit: "2000" });
  if (kindFilter.value) params.set("kind", kindFilter.value);
  if (statusFilter.value) params.set("status", statusFilter.value);
  if (stackFilter.value) params.set("stack", stackFilter.value);
  if (keyword.value.trim()) params.set("q", keyword.value.trim());
  if (sortBy.value === "refs") params.set("sort", "refs");
  const rf = recipeFilter.value;
  if (rf.startsWith("samples")) params.set("samples", "true");
  if (rf === "made") params.set("made", "yes");
  if (rf === "todo" || rf === "samples_todo") params.set("made", "no");
  allMatching.value = false;
  api<any[]>(`/api/kb/docs?${params}`).then((r) => {
    docs.value = r;
    docTotal.value = r.length;
  });
}
function load() {
  api("/api/kb/stats").then((r) => (stats.value = r)).catch((e) => ElMessage.error(e.message));
  loadDocs();
  loadRag().catch(() => undefined);
  api("/api/kb/glossary").then((r) => (glossary.value = r)).catch(() => undefined);
  loadFiles();
  loadLibrary();
}
let timer = 0;
onMounted(() => {
  load();
  const doc = Number(route.query.doc);  // from a task page: a recipe it used
  if (doc) {
    tab.value = "docs";
    viewDoc({ id: doc, title: "" });
  }
  timer = window.setInterval(() => {
    if (running.value) loadRag();
    if (library.value?.running) loadLibrary();
  }, 2000);
});
onBeforeUnmount(() => clearInterval(timer));
watch([kindFilter, statusFilter, stackFilter], () => { page.value = 1; load(); });
watch([sortBy, recipeFilter], () => { page.value = 1; loadDocs(); });
let keywordTimer = 0;
watch(keyword, () => {
  clearTimeout(keywordTimer);
  keywordTimer = window.setTimeout(() => { page.value = 1; loadDocs(); }, 300);
});
watch(running, (now, before) => { if (before && !now) load(); });

async function search() {
  if (!q.value.trim()) return;
  searching.value = true;
  try {
    const params = new URLSearchParams({ q: q.value, k: "10" });
    if (kinds.value.length) params.set("kinds", kinds.value.join(","));
    if (searchLang.value) params.set("language", searchLang.value);
    if (searchStack.value) params.set("stack", searchStack.value);
    hits.value = await api(`/api/kb/search?${params}`);
  } finally {
    searching.value = false;
  }
}
async function lookup() {
  if (apiName.value.trim()) apiResult.value = await api(`/api/kb/api/${encodeURIComponent(apiName.value.trim())}`);
}
async function startJob(type: string, extra: any = {}) {
  try {
    await post("/api/kb/jobs", { type, ...extra });
    ElMessage.success(`已开始：${JOB_NAMES[type]}`);
    enrichOpen.value = false;
    loadRag();
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
async function reembed() {
  await ElMessageBox.confirm("将用当前向量模型重新计算全部片段的向量，期间检索照常可用。", "重建全部向量", { type: "warning" });
  startJob("reembed");
}
async function patchDoc(d: any, body: any) {
  try {
    await api(`/api/kb/docs/${d.id}`, { method: "PATCH", body: JSON.stringify(body) });
  } catch (e: any) {
    ElMessage.error(e.message);
  }
  load();
}
const toggle = (d: any) => patchDoc(d, { enabled: !d.enabled });
// A file of the knowledge folder: changing its type / stack moves it into the matching folder
const FILE_KINDS = KINDS.filter((k) => k.value !== "api");
const movable = (row: any) => row.type === "upload" && row.doc_id && row.folder_path;
async function moveFile(row: any, body: any) {
  try {
    const d = await api(`/api/kb/docs/${row.doc_id}`, { method: "PATCH", body: JSON.stringify(body) });
    if (d.source !== row.path) ElMessage.success(`已移到 ${d.source}`);
  } catch (e: any) {
    ElMessage.error(e.message);
  }
  load();
}
async function saveTerm(zh: string, en: string[]) {
  try {
    glossary.value = await api("/api/kb/glossary/terms", { method: "PUT", body: JSON.stringify({ zh, en }) });
    ElMessage.success(`已加入术语：${zh} → ${en.join(", ")}（新入库的资料立即生效；已有资料请“重新分词”）`);
  } catch (e: any) {
    ElMessage.error(e.status === 403 ? "只有管理员可以修改术语表" : e.message);
  }
}
async function addTerm() {
  const en = term.en.split(/[,，\s]+/).filter(Boolean);
  if (!term.zh.trim() || !en.length) return;
  await saveTerm(term.zh.trim(), en);
  Object.assign(term, { zh: "", en: "" });
}
async function glossaryCall(path: string, method = "POST") {
  try {
    glossary.value = await api(path, { method });
  } catch (e: any) {
    ElMessage.error(e.status === 403 ? "只有管理员可以修改术语表" : e.message);
  }
}
async function del(d: any) {
  await ElMessageBox.confirm(`删除「${d.title}」？`, "删除知识", { type: "warning" });
  await api(`/api/kb/docs/${d.id}`, { method: "DELETE" });
  load();
}
// selection: rows ticked on this page, or every row of the current filter (allMatching)
const picked = ref<any[]>([]);
const allMatching = ref(false);
const selection = computed(() => (allMatching.value ? docs.value.filter((d) => d.kind !== "api") : picked.value));
const recipeSources = computed(() => selection.value.filter((d) => d.kind === "doc"));
async function delSelected() {
  const rows = selection.value;
  await ElMessageBox.confirm(`删除选中的 ${rows.length} 条知识？删除后不能恢复；来自文件的条目，文件重新导入时会再出现。`, "批量删除", { type: "warning", confirmButtonText: "删除" });
  try {
    const r = await post<any>("/api/kb/docs/delete", { ids: rows.map((d) => d.id) });
    ElMessage.success(`已删除 ${r.deleted} 条` + (r.skipped ? `（${r.skipped} 条 API 不能在这里删除）` : ""));
  } catch (e: any) {
    ElMessage.error(e.status === 403 ? "只有管理员可以批量删除" : e.message);
  }
  load();
}
// textbook / manual sections -> operation recipe drafts (C# / Python call chains), reviewed on 知识审核.
// Always a background job: its progress and result stay on the page after switching pages and coming back.
const drafting = ref(false);
const remembered = (key: string) => { try { return localStorage.getItem(key) === "1"; } catch { return false; } };
const remember = (key: string, on: boolean) => { try { localStorage.setItem(key, on ? "1" : "0"); } catch { /* blocked */ } };
const autoApprove = ref(remembered("kbe.kb.recipeAuto"));
const redo = ref(remembered("kbe.kb.recipeRedo"));
watch(autoApprove, (v) => remember("kbe.kb.recipeAuto", v));
watch(redo, (v) => remember("kbe.kb.recipeRedo", v));
async function draftRecipes() {
  const ids = recipeSources.value.map((d) => d.id);
  drafting.value = true;
  try {
    await post("/api/kb/recipes/from-docs/job", { doc_ids: ids, auto_approve: autoApprove.value, redo: redo.value });
    ElMessage({ type: "success", message: `已开始整理 ${ids.length} 份资料（已做过配方的${redo.value ? "也重做" : "会跳过"}），进度和结果见下方，可以离开本页`, duration: 6000 });
    await loadRag();
  } catch (e: any) {
    ElMessage.error(e.status === 403 ? "只有管理员可以整理配方" : e.status === 409 ? "已有整理任务在运行，请等它完成" : e.message);
  } finally {
    drafting.value = false;
  }
}
const recipeJob = computed(() => (rag.value?.jobs ?? []).find((j: any) => j.type === "recipe"));
// near-duplicate recipes: keep the first of each group, delete the ticked ones
const dedup = reactive({ open: false, loading: false, groups: [] as any[][], del: [] as number[] });
async function openDedup() {
  Object.assign(dedup, { open: true, loading: true, groups: [], del: [] });
  try {
    dedup.groups = await api<any[][]>("/api/kb/recipes/duplicates");
    dedup.del = dedup.groups.flatMap((g) => g.filter((r) => !r.keep).map((r) => r.id));
  } catch (e: any) {
    ElMessage.error(e.status === 403 ? "只有管理员可以去重" : e.message);
  } finally {
    dedup.loading = false;
  }
}
async function deleteDuplicates() {
  const r = await post<any>("/api/kb/docs/delete", { ids: dedup.del });
  ElMessage.success(`已删除 ${r.deleted} 份重复配方`);
  dedup.open = false;
  load();
}
async function addDoc() {
  try {
    await post("/api/kb/docs", form);
    adding.value = false;
    Object.assign(form, { title: "", content: "" });
    load();
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
const uploaded = (msg: string) => () => { ElMessage.success(msg); load(); };
const failed = (err: any) => {
  let msg = "上传失败";
  try { msg = JSON.parse(err.message).detail ?? msg; } catch { /* keep generic */ }
  ElMessage.error(msg);
};
// ---- files: what the knowledge base was built from
const tab = ref("files");
// ---- function library candidates: CATIA API members that keep failing in tasks
const cand = reactive({ rows: [] as any[], loading: false, loaded: false });
const SUGGEST: Record<string, { label: string; type: any }> = {
  wrap: { label: "建议封装", type: "danger" },
  watch: { label: "观察", type: "info" },
  use_wrapper: { label: "已有封装", type: "warning" },
  library: { label: "函数库内部", type: "danger" },
};
async function loadCandidates() {
  cand.loading = true;
  try {
    cand.rows = await api("/api/kb/library-candidates");
    cand.loaded = true;
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    cand.loading = false;
  }
}
// ---- how often the programs built with each recipe worked in CATIA
const rstat = reactive({ rows: [] as any[], scope: "current", loading: false, loaded: false });
async function loadRecipeStats() {
  rstat.loading = true;
  try {
    rstat.rows = await api("/api/kb/recipes/stats");
    // right after a recipe update the current versions have no test yet: start with everything
    if (!rstat.loaded && rstat.rows.every((r) => r.current.rate === null)) rstat.scope = "total";
    rstat.loaded = true;
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    rstat.loading = false;
  }
}
const statRuns = (row: any) => (rstat.scope === "current" ? row.runs.filter((r: any) => r.current) : row.runs);
const RUN_RESULT: Record<string, { label: string; type: any }> = {
  pass: { label: "通过", type: "success" },
  fail: { label: "失败", type: "danger" },
  skip: { label: "不计入", type: "info" },
};
// ---- the KBE function libraries as the prompts and checks read them
const lib = reactive({ sets: [] as any[], lang: "dotnet", module: "", q: "", loading: false, loaded: false });
async function loadLib() {
  lib.loading = true;
  try {
    lib.sets = await api("/api/kb/funclib");
    lib.loaded = true;
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    lib.loading = false;
  }
}
const libSet = computed(() => lib.sets.find((x) => x.key === lib.lang) || { items: [] });
const libModules = computed(() => {
  const m = new Map<string, { key: string; name: string; n: number }>();
  for (const it of libSet.value.items) {
    if (!it.module) continue;
    const x = m.get(it.module) || { key: it.module, name: it.module_name || it.module, n: 0 };
    x.n++;
    m.set(it.module, x);
  }
  return [...m.values()];
});
const libRows = computed(() => {
  const q = lib.q.trim().toLowerCase();
  return libSet.value.items.filter(
    (it: any) =>
      (!lib.module || it.module === lib.module) && (!q || it.name.toLowerCase().includes(q) || (it.doc || "").toLowerCase().includes(q)),
  );
});
const LIB_KIND: Record<string, string> = { function: "函数", property: "属性", class: "结果类" };
watch(
  () => lib.lang,
  () => (lib.module = ""),
);
watch(tab, (t) => {
  if (t === "candidates" && !cand.loaded) loadCandidates();
  if (t === "recipestats" && !rstat.loaded) loadRecipeStats();
  if (t === "funclib" && !lib.loaded) loadLib();
});
const route = useRoute();
const router = useRouter();
const files = ref<any[]>([]);
const fileQuery = ref("");
const fileStack = ref("");
const selected = ref<any[]>([]);
const FILE_TYPES: Record<string, string> = { upload: "文件", repo: "代码库", chm: "CATIA 自动化帮助", typelib: "API 类型库", builtin: "内置" };
const fileName = computed(() => Object.fromEntries(files.value.map((f) => [f.key, f.name])));
const shownFiles = computed(() => {
  const q = fileQuery.value.trim().toLowerCase();
  return files.value.filter((f) => (!q || f.name.toLowerCase().includes(q)) && (!fileStack.value || f.stack === fileStack.value));
});
const uploads = computed(() => files.value.filter((f) => f.type === "upload").length);
const ext = (name: string) => (name.match(/\.([^.]+)$/)?.[1] ?? "").toUpperCase();
const fmtSize = (n?: number | null) => (n == null ? "-" : n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`);
const stackText = (v: string | null) => (v === "mixed" ? "多个" : KB_STACKS.find((s) => s.value === v)?.label ?? "-");
const loadFiles = () => api<any[]>("/api/kb/files").then((r) => (files.value = r)).catch((e) => ElMessage.error(e.message));
// ---- the knowledge-base folder: files people put there are the knowledge base
const library = ref<any>(null);
const loadLibrary = () => api("/api/kb/library").then((r) => (library.value = r)).catch(() => undefined);
watch(() => library.value?.running, (now, before) => { if (before && !now) load(); });
const syncText = computed(() => {
  const l = library.value;
  if (!l) return "";
  if (l.running) return l.progress ? `正在导入 CHM 帮助：${l.progress.done} / ${l.progress.total} 页…` : "正在同步…";
  if (l.error) return `上次同步出错：${l.error}`;
  if (!l.at) return "尚未同步";
  const r = l.result ?? {};
  const changes = [r.added && `新增 ${r.added}`, r.updated && `更新 ${r.updated}`, r.removed && `移除 ${r.removed}`].filter(Boolean).join("，");
  return `${fmtTime(l.at)} 已同步${changes ? `：${changes}` : "，没有变化"}${r.errors?.length ? `；${r.errors.length} 个文件没能入库：${r.errors.join("；")}` : ""}`;
});
async function syncNow() {
  library.value = await post("/api/kb/library/sync", {});
}
async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const t = document.createElement("textarea");
    t.value = text;
    document.body.appendChild(t);
    t.select();
    document.execCommand("copy");
    t.remove();
  }
}
async function reveal(key = "") {
  try {
    const r = await post<any>("/api/kb/files/reveal", { key });
    if (r.opened) return ElMessage.success("已在资源管理器中打开");
    await copyText(r.path);
    ElMessage.info({ message: `已复制路径：${r.path}（浏览器不在平台所在的电脑上，不能直接打开文件夹）`, duration: 5000 });
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
const fileAction = (f: any) =>
  f.type === "upload" ? `/api/kb/files/replace?key=${encodeURIComponent(f.key)}` : f.type === "chm" ? "/api/kb/import-chm" : "/api/kb/import-api";
const fileAccept = (f: any) =>
  f.type === "upload" ? ".md,.txt,.html,.htm,.docx,.pdf,.chm,.bas,.catscript,.catvbs,.cs,.vb,.java" : f.type === "chm" ? ".chm" : ".json";
const confirmReplace = (f: any) =>
  ElMessageBox.confirm(
    f.type === "upload"
      ? `用新文件替换「${f.name}」？类型、技术栈、权威度和启用状态保持不变，旧文件的内容从知识库中删除。`
      : `重新导入会替换全部 ${f.docs} 条「${FILE_TYPES[f.type]}」内容。`,
    "替换文件",
    { type: "warning", confirmButtonText: "选择文件" },
  ).then(() => true);
async function toggleFile(f: any) {
  try {
    await api("/api/kb/files", { method: "PATCH", body: JSON.stringify({ key: f.key, enabled: f.enabled !== "all" }) });
  } catch (e: any) {
    ElMessage.error(e.message);
  }
  load();
}
async function deleteFiles(list: any[]) {
  const names = list.map((f) => `「${f.name}」${f.docs > 1 ? `（${f.docs} 条）` : ""}`).join("、");
  await ElMessageBox.confirm(`从知识库删除 ${names}？上传保存的原文件也一并删除，不能恢复。`, "删除文件", { type: "warning", confirmButtonText: "删除" });
  for (const f of list) {
    try {
      await api(`/api/kb/files?key=${encodeURIComponent(f.key)}`, { method: "DELETE" });
    } catch (e: any) {
      ElMessage.error(`${f.name}：${e.message}`);
    }
  }
  selected.value = [];
  load();
}
async function download(f: any) {
  const r = await fetch(`/api/kb/files/download?key=${encodeURIComponent(f.key)}`, { headers: authHeaders() });
  if (!r.ok) return ElMessage.error("原文件已不在服务器上");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(await r.blob());
  a.download = f.name;
  a.click();
  URL.revokeObjectURL(a.href);
}

// ---- viewer: one file's entries, or one entry's text
const viewer = reactive({ open: false, title: "", file: null as any, entries: [] as any[], doc: null as any, loading: false });
async function openDoc(id: number) {
  viewer.loading = true;
  try {
    viewer.doc = await api(`/api/kb/docs/${id}`);
    if (!viewer.title) viewer.title = (viewer.doc as any)?.title ?? "";
    refs.list = viewer.doc?.kind === "recipe" ? await api(`/api/kb/docs/${id}/reference-programs`) : [];
    refs.code = null;
  } finally {
    viewer.loading = false;
  }
}
// ---- recipe reference programs (designer 12-23): run the recipe through the pipeline; the tested program is kept
const REF_LANGS: Record<string, string> = { csharp: "C#", vbnet: "VB.NET", pyauto: "Python" };
const refs = reactive({ list: [] as any[], code: null as any, language: "csharp", starting: false });
async function viewRef(language: string) {
  refs.code = await api(`/api/kb/docs/${viewer.doc.id}/reference-programs/${language}`);
}
// designer 12-24: the draft opens on the 提交需求 page, where published tools to reuse can be chosen before submitting
async function startRef() {
  refs.starting = true;
  try {
    const d = await api<any>(`/api/kb/docs/${viewer.doc.id}/reference-draft`);
    const recipe = { doc_id: viewer.doc.id, title: viewer.doc.title };
    router.push({ path: "/new", state: { draft: { ...d, language: refs.language, recipe } } });
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    refs.starting = false;
  }
}
async function viewFile(f: any) {
  Object.assign(viewer, { open: true, title: f.name, file: f, entries: [], doc: null });
  if (f.doc_id) return openDoc(f.doc_id);
  viewer.entries = await api(`/api/kb/docs?file=${encodeURIComponent(f.key)}&limit=5000`);
}
// Edit a generated / hand-added entry (recipe, case, ...); file imports are rewritten by the next folder scan
const editor = reactive({ on: false, title: "", content: "", saving: false });
const canEdit = (d: any) => d && d.kind !== "api" && d.origin !== "import" && d.origin !== "repo";
function startEdit() {
  // each chunk starts with the title line (added again on save): edit only the body
  const t = viewer.doc.title;
  const body = viewer.doc.chunks_text.map((c: string) => (c.startsWith(t + "\n") ? c.slice(t.length + 1) : c));
  Object.assign(editor, { on: true, title: t, content: body.join("\n\n") });
}
async function saveEdit() {
  editor.saving = true;
  try {
    await post(`/api/kb/review/${viewer.doc.id}`, { decision: "approve", title: editor.title, content: editor.content, comment: "在知识库中修改" });
    editor.on = false;
    viewer.title = editor.title;
    await openDoc(viewer.doc.id);
    ElMessage.success("已保存，检索立即使用新内容");
    await load();
  } finally {
    editor.saving = false;
  }
}
function viewDoc(d: any) {
  editor.on = false;
  Object.assign(viewer, { open: true, title: d.title, file: null, entries: [], doc: null });
  openDoc(d.id);
}
const viewFileByKey = (key: string) => {
  const f = files.value.find((x) => x.key === key);
  if (f) viewFile(f);
};

const pct = (j: any) => (j.total ? Math.round((100 * j.done) / j.total) : j.state === "done" ? 100 : 0);
const RESULT_LABELS: Record<string, string> = {
  drafted: "生成", approved: "自动采纳", pending: "待审核", duplicates: "疑似重复", no_chain: "无多步调用链", skipped: "已做过跳过", failed: "失败", errors: "错误",
};
const jobResult = (j: any) => (j.state === "failed" ? j.message.split("\n")[0] : j.result ? Object.entries(j.result).map(([k, v]) => `${RESULT_LABELS[k] ?? k} ${Array.isArray(v) ? v.length : v}`).join(" · ") : "");
</script>

<template>
  <div class="page">
    <PageHeader title="知识库" subtitle="CATIA API、函数库、规范、历史代码和自动沉淀的经验；平台生成代码时从这里检索资料" />

    <div class="grid-tiles overview">
      <div class="tile"><div class="label">文件</div><div class="value">{{ files.length }}</div><div class="hint">上传 {{ uploads }} · 其余为代码库 / CHM / API 库 / 内置</div></div>
      <div class="tile"><div class="label">条目</div><div class="value">{{ docCount }}</div>
        <div class="hint">{{ Object.entries(stats?.docs ?? {}).map(([k, v]) => `${kindLabel(k)} ${v}`).join(" · ") }}</div></div>
      <div class="tile"><div class="label">检索片段</div><div class="value">{{ stats?.chunks ?? "-" }}</div><div class="hint">文件切分后参与检索的片段</div></div>
      <div class="tile"><div class="label">待审核</div><div class="value">{{ rag?.docs_by_status?.pending ?? 0 }}</div><div class="hint"><router-link to="/review">去审核</router-link> · 审核通过后才参与检索</div></div>
    </div>

    <el-alert v-if="degraded" type="warning" show-icon :closable="false" class="degraded"
      :title="`${degraded}暂时连不上，检索只用关键词；新入库的资料先不带向量`"
      :description="`服务恢复后会自动重新使用（每分钟重试一次）；之后在“检索管道”中点“补全向量”（稀疏向量点“补全稀疏向量”）补上缺的向量。原因：${degradedError}`" />

    <el-tabs v-model="tab">
      <el-tab-pane label="文件" name="files">
      <el-card>
        <template #header>
          <div class="toolbar">
            <span>文件 <span class="muted">{{ files.length }} · 知识库由这些文件构成；替换或删除文件，它的全部内容随之更新或删除</span></span>
            <span class="group">
              <el-input v-model="fileQuery" clearable placeholder="按文件名查找" style="width: 180px" />
              <el-select v-model="fileStack" clearable placeholder="全部技术栈" style="width: 120px"><el-option v-for="s in KB_STACKS" :key="s.value" :value="s.value" :label="s.label" /></el-select>
            </span>
          </div>
        </template>
        <div class="folder-bar">
          <div class="folder-main">
            <span class="add-label">知识库文件夹</span>
            <el-button link type="primary" class="path-link" :title="library?.can_open ? '在资源管理器中打开' : '复制路径'" @click="reveal()">{{ library?.path ?? "-" }}</el-button>
            <el-button size="small" :loading="library?.running" @click="syncNow">立即同步</el-button>
          </div>
          <div class="muted hint">
            在资源管理器中把文件放进这个文件夹、用新版本覆盖或删除文件，平台每 {{ library?.interval_s ?? 60 }} 秒自动同步知识。
            子文件夹的名字决定类型和技术栈：<b>{{ Object.values(library?.kind_folders ?? {}).join("、") }}</b>；
            <b>{{ Object.values(library?.stack_folders ?? {}).join("、") }}</b>（不在这两个文件夹里的算 CATIA），可以嵌套，例如 Teamcenter/规范/。
            <span :class="{ warn: library?.error || library?.result?.errors?.length }">{{ syncText }}</span>
          </div>
        </div>
        <div class="add-bar">
          <span class="add-label">上传到</span>
          <el-select v-model="uploadStack" style="width: 120px" title="技术栈"><el-option v-for="s in KB_STACKS" :key="s.value" :value="s.value" :label="s.label" /></el-select>
          <el-select v-model="uploadKind" style="width: 100px" title="类型"><el-option v-for="k in KINDS.filter((x) => x.value !== 'api')" :key="k.value" :value="k.value" :label="k.label" /></el-select>
          <el-upload :action="`/api/kb/upload?kind=${uploadKind}&stack=${uploadStack}`" name="file" :headers="headers" :show-file-list="false" multiple
            accept=".md,.txt,.html,.htm,.docx,.pdf,.chm,.bas,.catscript,.catvbs,.cs,.vb,.java" :on-success="uploaded('已入库')" :on-error="failed">
            <el-button type="primary" :icon="Upload">上传文件</el-button>
          </el-upload>
          <span class="muted hint">md / txt / html / docx / pdf / chm / 代码；存入所选类型和技术栈的子文件夹，同名文件会被替换</span>
          <span class="spacer" />
          <el-button v-if="selected.length" type="danger" plain @click="deleteFiles(selected)">删除选中的 {{ selected.length }} 个文件</el-button>
        </div>
        <el-table :data="shownFiles" size="small" row-key="key" @selection-change="(rows: any[]) => (selected = rows)">
          <el-table-column type="selection" width="36" :selectable="(row: any) => row.can_delete" />
          <el-table-column label="文件" min-width="230">
            <template #default="{ row }">
              <div class="file">
                <span class="ext" :class="row.type">{{ row.type === "upload" ? ext(row.name) || "FILE" : row.type === "repo" ? "GIT" : row.type === "chm" ? "CHM" : row.type === "typelib" ? "API" : "内置" }}</span>
                <div class="file-text">
                  <el-button link class="title-link" @click="viewFile(row)">{{ row.name }}</el-button>
                  <el-button v-if="row.path" link class="path-link sub" :class="{ missing: !row.exists }"
                    :title="row.exists ? (library?.can_open ? '在资源管理器中显示' : '复制路径') : '文件已不在这个位置'" @click="reveal(row.key)">
                    {{ row.folder_path ?? row.path }}
                  </el-button>
                  <div class="muted sub">
                    {{ FILE_TYPES[row.type] }}<template v-if="row.docs > 1"> · {{ row.docs }} 条</template>
                    <template v-if="row.type === 'typelib' && !row.complete"> · <span style="color: var(--kbe-orange)">样例，不完整</span></template>
                  </div>
                </div>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="类型" width="110">
            <template #default="{ row }">
              <el-select v-if="movable(row)" :model-value="row.kinds[0]" size="small" title="改类型会把文件移到对应文件夹" @change="(v: string) => moveFile(row, { kind: v })">
                <el-option v-for="k in FILE_KINDS" :key="k.value" :value="k.value" :label="k.label" />
              </el-select>
              <el-tag v-else v-for="k in row.kinds" :key="k" size="small" class="kind-tag">{{ kindLabel(k) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="技术栈" width="128">
            <template #default="{ row }">
              <el-select v-if="movable(row)" :model-value="row.stack" size="small" title="改技术栈会把文件移到对应文件夹" @change="(v: string) => moveFile(row, { stack: v })">
                <el-option v-for="s in KB_STACKS" :key="s.value" :value="s.value" :label="s.label" />
              </el-select>
              <template v-else>{{ stackText(row.stack) }}</template>
            </template>
          </el-table-column>
          <el-table-column label="片段" width="70" prop="chunks" />
          <el-table-column label="大小" width="86"><template #default="{ row }">{{ fmtSize(row.size) }}</template></el-table-column>
          <el-table-column label="入库时间" width="150"><template #default="{ row }">{{ fmtTime(row.created_at) }}</template></el-table-column>
          <el-table-column label="启用" width="70">
            <template #default="{ row }">
              <el-switch :model-value="row.enabled !== 'none'" size="small" :title="row.enabled === 'some' ? '部分条目已停用' : ''" @change="toggleFile(row)" />
            </template>
          </el-table-column>
          <el-table-column label="操作" width="190">
            <template #default="{ row }">
              <div class="ops">
                <el-button link type="primary" @click="viewFile(row)">查看</el-button>
                <el-upload v-if="row.type !== 'builtin' && row.type !== 'repo'" :action="fileAction(row)" name="file" :headers="headers" :show-file-list="false" :accept="fileAccept(row)"
                  :before-upload="() => confirmReplace(row)" :on-success="uploaded(row.type === 'chm' ? 'CHM 已放入知识库文件夹，正在后台导入' : '已替换')" :on-error="failed">
                  <el-button link type="primary">替换</el-button>
                </el-upload>
                <el-button v-if="row.can_download" link type="primary" @click="download(row)">下载</el-button>
                <el-button v-if="row.can_delete" link type="danger" @click="deleteFiles([row])">删除</el-button>
              </div>
            </template>
          </el-table-column>
          <template #empty><el-empty description="还没有上传文件" :image-size="60" /></template>
        </el-table>
        <p class="muted foot">手工添加的文本和从任务中沉淀的经验不属于任何文件，在“全部条目”中查看。</p>
      </el-card>
      </el-tab-pane>
      <el-tab-pane label="全部条目" name="docs">

      <el-card>
        <template #header>
          <div class="toolbar">
            <span>全部条目 <span class="muted">{{ filtered ? `找到 ${docTotal} 条` : docCount }} · 包括文件里的内容、手工添加的文本和从任务中沉淀的经验</span></span>
            <span class="group">
              <el-input v-model="keyword" clearable placeholder="搜索标题，空格分隔多个词" style="width: 200px" />
              <el-select v-model="kindFilter" clearable placeholder="全部类型" style="width: 120px"><el-option v-for="k in KINDS" :key="k.value" :value="k.value" :label="k.label" /></el-select>
              <el-select v-model="stackFilter" clearable placeholder="全部技术栈" style="width: 120px"><el-option v-for="s in KB_STACKS" :key="s.value" :value="s.value" :label="s.label" /></el-select>
              <el-select v-model="sortBy" style="width: 120px"><el-option value="new" label="最新在前" /><el-option value="refs" label="引用次数最多" /></el-select>
              <el-select v-model="recipeFilter" clearable placeholder="资料与配方" style="width: 150px"><el-option v-for="f in RECIPE_FILTERS" :key="f.value" :value="f.value" :label="f.label" /></el-select>
              <el-select v-model="statusFilter" clearable placeholder="全部状态" style="width: 110px"><el-option v-for="(v, k) in STATUS" :key="k" :value="k" :label="v.label" /></el-select>
            </span>
          </div>
        </template>
        <div class="add-bar">
          <el-button @click="adding = true">新增文本</el-button>
          <el-tooltip content="把勾选的文档（教材、手册章节、示例宏）整理成与语言无关的 CATIA 调用链，供 C# / Python 程序生成参考。只有一次调用的示例不做成配方；超过 10 份时在后台整理，已做过配方的资料默认跳过">
            <el-button :disabled="!recipeSources.length" :loading="drafting || recipeJob?.state === 'running'" @click="draftRecipes">整理成配方{{ recipeSources.length ? `（${recipeSources.length}）` : "" }}</el-button>
          </el-tooltip>
          <el-tooltip content="适合官方示例等可靠资料：调用链中的对象和方法都能在原资料中找到、且与已有配方不重复时直接采纳；否则仍放到“知识审核”">
            <el-checkbox v-model="autoApprove">自动采纳</el-checkbox>
          </el-tooltip>
          <el-tooltip content="已做过配方的资料也重新整理（默认跳过，避免重复配方）">
            <el-checkbox v-model="redo">重做</el-checkbox>
          </el-tooltip>
          <el-button :disabled="!selection.length" type="danger" plain @click="delSelected">删除所选{{ selection.length ? `（${selection.length}）` : "" }}</el-button>
          <el-button @click="openDedup">配方去重</el-button>
          <span class="muted" style="font-size: 13px">上传文件请到“文件”标签</span>
        </div>
        <div v-if="docs.length > PAGE_SIZE || allMatching" class="select-all">
          <template v-if="allMatching">已选择当前筛选的全部 {{ selection.length }} 条（其中文档 {{ recipeSources.length }} 份） <el-button link type="primary" @click="allMatching = false">取消</el-button></template>
          <template v-else>表格勾选只对本页有效 <el-button link type="primary" @click="allMatching = true">选择当前筛选的全部 {{ docs.filter((d) => d.kind !== "api").length }} 条</el-button></template>
        </div>
        <div v-if="recipeJob" class="select-all">
          <span class="muted">{{ JOB_NAMES.recipe }}：</span>
          <el-progress :percentage="pct(recipeJob)" :status="recipeJob.state === 'failed' ? 'exception' : recipeJob.state === 'done' ? 'success' : undefined" :stroke-width="8" style="flex: 1; max-width: 260px" />
          <span class="muted">{{ recipeJob.total ? `${recipeJob.done}/${recipeJob.total}` : "" }} {{ jobResult(recipeJob) }}</span>
        </div>
        <el-table :data="pagedDocs" size="small" row-key="id" @selection-change="(rows: any[]) => (picked = rows)">
          <el-table-column type="selection" width="36" :selectable="(row: any) => row.kind !== 'api' && !allMatching" />
          <el-table-column label="类型" width="100"><template #default="{ row }"><el-tag size="small">{{ kindLabel(row.kind) }}</el-tag></template></el-table-column>
          <el-table-column label="标题" min-width="220">
            <template #default="{ row }">
              <el-button link type="primary" class="title-link" @click="viewDoc(row)">{{ row.title }}</el-button>
              <el-tooltip v-if="row.recipes?.length" :content="`已由它整理出 ${row.recipes.length} 份配方，点击查看`">
                <el-tag size="small" type="success" class="made-tag" @click="viewDoc({ id: row.recipes[0], title: '' })">已做配方</el-tag>
              </el-tooltip>
            </template>
          </el-table-column>
          <el-table-column label="所属文件" min-width="150">
            <template #default="{ row }">
              <el-button v-if="row.file && fileName[row.file]" link class="title-link" @click="viewFileByKey(row.file)">{{ fileName[row.file] }}</el-button>
              <span v-else class="muted">{{ row.origin === "auto" ? "任务沉淀" : "手工添加" }}</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="86"><template #default="{ row }"><el-tag size="small" :type="STATUS[row.status]?.type">{{ STATUS[row.status]?.label ?? row.status }}</el-tag></template></el-table-column>
          <el-table-column label="技术栈" width="120">
            <template #default="{ row }">
              <el-select :model-value="row.stack" size="small" :disabled="row.origin === 'repo'" @change="(v: string) => patchDoc(row, { stack: v })">
                <el-option v-for="s in KB_STACKS" :key="s.value" :value="s.value" :label="s.label" />
              </el-select>
            </template>
          </el-table-column>
          <el-table-column label="语言" width="120">
            <template #default="{ row }">
              <el-select :model-value="row.language ?? '-'" size="small" @change="(v: string) => patchDoc(row, { language: v === '-' ? '' : v })">
                <el-option value="-" label="不区分" /><el-option v-for="l in LANGS" :key="l.value" :value="l.value" :label="l.label" />
              </el-select>
            </template>
          </el-table-column>
          <el-table-column label="权威度" width="150">
            <template #default="{ row }">
              <el-select :model-value="row.authority" size="small" @change="(v: number) => patchDoc(row, { authority: v })">
                <el-option v-for="(a, i) in AUTHORITY" :key="i" :value="i" :label="a" />
              </el-select>
            </template>
          </el-table-column>
          <el-table-column prop="chunks" label="片段" width="70" />
          <el-table-column label="引用" width="70">
            <template #header><el-tooltip content="有多少个任务在流水线中检索到了它"><span>引用</span></el-tooltip></template>
            <template #default="{ row }">{{ row.ref_count }}</template>
          </el-table-column>
          <el-table-column label="启用" width="70"><template #default="{ row }"><el-switch :model-value="row.enabled" size="small" @change="toggle(row)" /></template></el-table-column>
          <el-table-column label="时间" width="170"><template #default="{ row }">{{ fmtTime(row.created_at) }}</template></el-table-column>
          <el-table-column width="80"><template #default="{ row }"><el-button v-if="row.kind !== 'api' && row.origin !== 'repo'" size="small" type="danger" plain @click="del(row)">删除</el-button></template></el-table-column>
        </el-table>
        <el-pagination v-if="docs.length > PAGE_SIZE" v-model:current-page="page" :page-size="PAGE_SIZE" :total="docs.length"
          layout="prev, pager, next" small background style="margin-top: 14px; justify-content: flex-end" />
      </el-card>
      </el-tab-pane>
      <el-tab-pane label="检索测试" name="search">
      <el-row :gutter="20">
        <el-col :xs="24" :lg="14" style="margin-bottom: 20px">
          <el-card>
            <template #header>检索测试</template>
            <div style="display: flex; gap: 8px">
              <el-input v-model="q" placeholder="例如：在几何集中创建点 / AddNewPointCoord" @keyup.enter="search" />
              <el-button type="primary" :loading="searching" @click="search">检索</el-button>
            </div>
            <div style="display: flex; flex-wrap: wrap; gap: 8px 16px; align-items: center; margin-top: 10px">
              <el-checkbox-group v-model="kinds">
                <el-checkbox v-for="k in KINDS" :key="k.value" :value="k.value">{{ k.label }}</el-checkbox>
              </el-checkbox-group>
              <el-select v-model="searchStack" clearable placeholder="全部技术栈" style="width: 130px">
                <el-option v-for="s in STACKS" :key="s.value" :value="s.value" :label="s.label" />
              </el-select>
              <el-select v-model="searchLang" clearable placeholder="任务语言（可选）" style="width: 150px">
                <el-option v-for="l in LANGS" :key="l.value" :value="l.value" :label="l.label" />
              </el-select>
            </div>
            <template v-if="hits">
              <el-empty v-if="!hits.length" description="没有结果" />
              <div v-for="(h, i) in hits" :key="i" class="hit">
                <div>
                  <el-tag size="small">{{ kindLabel(h.kind) }}</el-tag>
                  <el-tag v-if="h.language" size="small" type="info" style="margin-left: 4px">{{ langLabel(h.language) }}</el-tag>
                  <el-tag v-if="h.source !== 'kb'" size="small" type="warning" style="margin-left: 4px">企业知识库</el-tag>
                  <b style="margin-left: 6px">{{ h.title }}</b>
                  <span class="muted"> {{ h.score.toFixed(4) }} · {{ AUTHORITY[h.authority] }}<template v-if="h.merged.length"> · 合并 {{ h.merged.length + 1 }} 条</template></span>
                </div>
                <pre class="log" style="max-height: 120px">{{ h.text.slice(0, 600) }}</pre>
              </div>
            </template>
          </el-card>
        </el-col>
        <el-col :xs="24" :lg="10" style="margin-bottom: 20px">
          <el-card>
            <template #header>API 查询</template>
            <div style="display: flex; gap: 8px">
              <el-input v-model="apiName" placeholder="HybridShapeFactory 或 Part.Update" @keyup.enter="lookup" />
              <el-button @click="lookup">查询</el-button>
            </div>
            <div class="muted" style="margin-top: 10px; font-size: 13px">
              API 库：{{ stats?.api ? `${stats.api.interfaces} 个接口 / ${stats.api.members} 个成员` : "-" }} ·
              <span :style="{ color: stats?.api?.complete ? 'var(--kbe-green)' : 'var(--kbe-orange)' }">{{ stats?.api?.complete ? `${stats.api.release || "CATIA"} 类型库（完整）` : "内置样例（不完整）" }}</span>
            </div>
            <div v-if="apiResult" style="margin-top: 8px; max-height: 360px; overflow: auto">
              <p v-if="apiResult.interface">接口 <b>{{ apiResult.interface }}</b><span v-if="apiResult.bases?.length">，继承自 {{ apiResult.bases.join(" → ") }}</span></p>
              <div v-for="m in apiResult.members ?? []" :key="m.signature" style="margin-bottom: 4px">
                <code>{{ m.signature }}</code><div v-if="m.doc" class="muted" style="font-size: 12px">{{ m.doc }}</div>
              </div>
            </div>
          </el-card>
        </el-col>
      </el-row>
      </el-tab-pane>
      <el-tab-pane label="检索管道" name="rag" lazy>
        <template v-if="rag">
        <el-card>
          <template #header>
            <div class="toolbar">
              <span>检索管道</span>
              <span style="display: flex; gap: 8px; flex-wrap: wrap">
                <el-button v-if="rag.embedding.provider !== 'none'" :disabled="running" @click="startJob('embed')">补全向量</el-button>
                <el-button v-if="rag.embedding.provider !== 'none'" :disabled="running" @click="reembed">重建全部向量</el-button>
                <el-button v-if="rag.sparse.provider !== 'none'" :disabled="running" @click="startJob('sparse')">补全稀疏向量</el-button>
                <el-button :disabled="running" @click="enrichOpen = true">离线增强…</el-button>
                <el-button @click="glossaryOpen = true">术语表…</el-button>
                <el-upload action="/api/kb/import-chm" name="file" :headers="headers" :show-file-list="false" accept=".chm"
                  :on-success="uploaded('CHM 已上传，正在后台导入')" :on-error="failed">
                  <el-button type="primary" :disabled="running">导入 CHM 帮助</el-button>
                </el-upload>
              </span>
            </div>
          </template>
          <div class="grid-tiles rag-tiles">
            <div class="tile">
              <div class="label">关键词检索</div>
              <div class="value">BM25</div>
              <div class="hint">{{ rag.keyword.engine === "jieba" ? "jieba 中文分词" : "字符二元组" }} · {{ rag.keyword.indexed_chunks }} 片段 · {{ rag.keyword.terms }} 词</div>
            </div>
            <div class="tile">
              <div class="label">向量检索</div>
              <div class="value">{{ rag.embedding.provider === "none" ? "未启用" : rag.embedding.model }}</div>
              <div class="hint">
                <template v-if="rag.embedding.provider === 'none'">在 kbe-local.toml 的 [rag] 中启用</template>
                <template v-else>{{ rag.embedding.dim }} 维 · 缺少向量 {{ rag.embedding.missing }}<span v-if="rag.embedding.model_changed" style="color: var(--kbe-orange)"> · 模型已变更，需重建</span></template>
              </div>
            </div>
            <div class="tile">
              <div class="label">重排</div>
              <div class="value">{{ ({ none: "未启用", openai: "重排模型", llm: "大模型" } as any)[rag.rerank.provider] }}</div>
              <div class="hint">{{ rag.rerank.provider === "openai" ? rag.rerank.model : "查询扩展：" + rag.query_expansion }}</div>
            </div>
            <div class="tile">
              <div class="label">稀疏向量</div>
              <div class="value">{{ rag.sparse.provider === "none" ? "未启用" : "BGE-M3" }}</div>
              <div class="hint">{{ rag.sparse.provider === "none" ? "[rag] sparse = true" : `${rag.sparse.indexed_chunks} 片段` }}</div>
            </div>
            <div class="tile">
              <div class="label">知识审核</div>
              <div class="value">{{ rag.docs_by_status.pending ?? 0 }} 待审核</div>
              <div class="hint"><router-link to="/review">去审核</router-link> · 已驳回 {{ rag.docs_by_status.rejected ?? 0 }}</div>
            </div>
            <div class="tile">
              <div class="label">离线增强</div>
              <div class="value">{{ totalEnriched }} / {{ totalChunks }}</div>
              <div class="hint">{{ Object.entries(rag.enriched).map(([k, v]) => `${kindLabel(k)} ${v}`).join(" · ") || "尚未增强" }}</div>
            </div>
          </div>
          <div v-if="rag.jobs.length" style="margin-top: 16px">
            <div v-for="j in rag.jobs.slice(0, 5)" :key="j.id" class="job">
              <span class="job-name">{{ JOB_NAMES[j.type] ?? j.type }}</span>
              <el-progress :percentage="pct(j)" :status="j.state === 'failed' ? 'exception' : j.state === 'done' ? 'success' : undefined" :stroke-width="8" style="flex: 1" />
              <span class="muted job-info">{{ j.total ? `${j.done}/${j.total}` : "" }} {{ jobResult(j) }}</span>
            </div>
          </div>
        </el-card>
        </template>
      </el-tab-pane>
      <el-tab-pane label="KBE 函数库" name="funclib">
        <el-card>
          <template #header>
            <div class="toolbar">
              <span>KBE 函数库 <span class="muted">{{ libSet.items.length }} 项 · 找到 {{ libRows.length }} 项</span></span>
              <el-button size="small" :loading="lib.loading" @click="loadLib">刷新</el-button>
            </div>
          </template>
          <p class="muted" style="margin-top: 0">
            平台随附的 Kbe.* 函数（运行时 + 对 CATIA 常用操作的封装），这里列出的全部生效：生成、修复时放进 Prompt，静态检查按它核对函数名。没有启用 / 停用开关；
            增减函数要改平台代码（见“函数库候选”）。选型选定模块后，后续阶段只完整列出所选模块（加运行时和文档）的函数，其他模块只列名称。
          </p>
          <div class="toolbar" style="justify-content: flex-start; flex-wrap: wrap; gap: 8px; margin-bottom: 10px">
            <el-radio-group v-model="lib.lang" size="small">
              <el-radio-button v-for="x in lib.sets" :key="x.key" :value="x.key">{{ x.label }}（{{ x.items.length }}）</el-radio-button>
            </el-radio-group>
            <el-select v-model="lib.module" size="small" clearable placeholder="全部模块" style="width: 190px" :disabled="!libModules.length">
              <el-option v-for="m in libModules" :key="m.key" :value="m.key" :label="`${m.name}（${m.n}）`" />
            </el-select>
            <el-input v-model="lib.q" size="small" clearable placeholder="搜索函数名或说明" style="width: 220px" />
          </div>
          <el-table v-loading="lib.loading" :data="libRows" size="small" empty-text="没有匹配的函数">
            <el-table-column label="函数" min-width="260">
              <template #default="{ row }"><code style="word-break: break-all">{{ row.signature }}</code></template>
            </el-table-column>
            <el-table-column label="返回" width="140"><template #default="{ row }"><span class="muted">{{ row.kind === "function" ? row.returns || "—" : LIB_KIND[row.kind] }}</span></template></el-table-column>
            <el-table-column label="模块" width="120"><template #default="{ row }"><span class="muted">{{ row.module_name || "—" }}</span></template></el-table-column>
            <el-table-column label="说明" min-width="320"><template #default="{ row }">{{ row.doc }}</template></el-table-column>
          </el-table>
        </el-card>
      </el-tab-pane>
      <el-tab-pane label="配方成功率" name="recipestats">
        <el-card>
          <template #header>
            <div class="toolbar">
              <span>配方成功率 <span class="muted">{{ rstat.rows.length }} 个配方</span></span>
              <span class="toolbar-right">
                <el-radio-group v-model="rstat.scope" size="small">
                  <el-radio-button value="current">配方当前版本</el-radio-button>
                  <el-radio-button value="total">全部</el-radio-button>
                </el-radio-group>
                <el-button size="small" :loading="rstat.loading" @click="loadRecipeStats">刷新</el-button>
              </span>
            </div>
          </template>
          <p class="muted" style="margin-top: 0">
            成功率 = 在 CATIA 中测试通过的次数 ÷（通过 + 失败）。只统计程序确实按配方调用了主要函数的测试，只被检索到不算；编译未通过、取消、重新测试和没有结论的不计入。
            一个程序用了几个配方时，能从出错步骤看出是哪个配方的，只算在它上面，否则每个配方都算一次失败（“未定位”）。“当前版本”只看配方最后一次修改之后生成的程序。
          </p>
          <el-table v-loading="rstat.loading" :data="rstat.rows" row-key="title" size="small" empty-text="还没有任务用到配方">
            <el-table-column type="expand">
              <template #default="{ row }">
                <div class="stat-runs">
                  <div v-if="!statRuns(row).length" class="muted">{{ rstat.scope === "current" && row.runs.length ? "配方修改后还没有测试，切换到“全部”查看以前的测试" : "还没有测试" }}</div>
                  <div v-for="r in statRuns(row)" :key="r.run_id" class="stat-run">
                    <el-tag size="small" :type="RUN_RESULT[r.result].type">{{ RUN_RESULT[r.result].label }}</el-tag>
                    <span class="muted">{{ fmtTime(r.at) }}</span>
                    <router-link :to="`/tasks/${r.task_id}`">#{{ r.task_id }} {{ r.task }} · 第 {{ r.version }} 版</router-link>
                    <span class="stat-reason">{{ r.reason }}</span>
                  </div>
                  <div v-if="row.runs_total > row.runs.length" class="muted">只列出最近 {{ row.runs.length }} 次，共 {{ row.runs_total }} 次</div>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="配方" min-width="200">
              <template #default="{ row }">{{ row.title }}<el-tag v-if="!row.enabled" size="small" type="info" style="margin-left: 6px">已停用</el-tag></template>
            </el-table-column>
            <el-table-column label="成功率" width="150">
              <template #default="{ row }">
                <template v-if="row[rstat.scope].rate !== null">
                  <b>{{ Math.round(row[rstat.scope].rate * 100) }}%</b>
                  <span v-if="row[rstat.scope].pass + row[rstat.scope].fail < 5" class="muted">（次数少）</span>
                </template>
                <span v-else class="muted">还没有测试</span>
              </template>
            </el-table-column>
            <el-table-column label="通过" width="70" align="right"><template #default="{ row }">{{ row[rstat.scope].pass }}</template></el-table-column>
            <el-table-column label="失败" width="150" align="right">
              <template #default="{ row }">{{ row[rstat.scope].fail }}<span v-if="row[rstat.scope].not_located" class="muted">（未定位 {{ row[rstat.scope].not_located }}）</span></template>
            </el-table-column>
            <el-table-column label="通过的任务" width="110" align="right"><template #default="{ row }">{{ row[rstat.scope].tasks_passed }} / {{ row[rstat.scope].tasks }}</template></el-table-column>
            <el-table-column label="检索到的任务" width="110" align="right"><template #default="{ row }">{{ row.retrieved }}</template></el-table-column>
            <el-table-column label="用到的任务" width="100" align="right"><template #default="{ row }">{{ row.used }}</template></el-table-column>
            <el-table-column label="最后修改" width="150"><template #default="{ row }"><span class="muted">{{ fmtTime(row.changed_at) }}</span></template></el-table-column>
          </el-table>
        </el-card>
      </el-tab-pane>
      <el-tab-pane label="函数库候选" name="candidates">
        <el-card>
          <template #header>
            <div class="toolbar">
              <span>函数库候选 <span class="muted">{{ cand.rows.length }} 个 API</span></span>
              <el-button size="small" :loading="cand.loading" @click="loadCandidates">刷新</el-button>
            </div>
          </template>
          <p class="muted" style="margin-top: 0">
            从各任务“检查 / 运行未通过”的记录中统计出错的 CATIA 接口成员，按涉及的任务数排序，供平台维护人员决定下一批要封装进 KBE 函数库（Kbe.*）的操作。
            尚未封装的：涉及 2 个以上任务、或有 2 条以上修复经验的标为“建议封装”，其余“观察”。已有 Kbe 函数调用它的：错误发生在函数库里面的标为“函数库内部”（核对函数库），
            生成的代码绕过函数库直接调用的标为“已有封装”（在代码约定里提示改用对应的 Kbe 函数）。
          </p>
          <el-table v-loading="cand.loading" :data="cand.rows" size="small" empty-text="还没有出错记录">
            <el-table-column label="CATIA API" min-width="190"><template #default="{ row }"><code>{{ row.api }}</code></template></el-table-column>
            <el-table-column label="建议" width="108">
              <template #default="{ row }"><el-tag size="small" :type="SUGGEST[row.suggest].type">{{ SUGGEST[row.suggest].label }}</el-tag></template>
            </el-table-column>
            <el-table-column label="任务" min-width="160">
              <template #default="{ row }">
                <router-link v-for="t in row.tasks" :key="t.id" :to="`/tasks/${t.id}`" class="cand-task" :title="t.title">#{{ t.id }} {{ t.title }}</router-link>
              </template>
            </el-table-column>
            <el-table-column prop="failures" label="出错次数" width="88" align="right" />
            <el-table-column prop="errorfix" label="修复经验" width="88" align="right" />
            <el-table-column label="已封装于" min-width="140">
              <template #default="{ row }"><span class="muted">{{ row.wrapped_by.slice(0, 3).map((f: string) => "Kbe." + f).join("、") || "—" }}{{ row.wrapped_by.length > 3 ? ` 等 ${row.wrapped_by.length} 个` : "" }}</span></template>
            </el-table-column>
            <el-table-column label="最近一次错误" min-width="260" show-overflow-tooltip>
              <template #default="{ row }"><span class="muted">{{ row.example }}</span></template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-tab-pane>
    </el-tabs>

    <el-dialog v-model="dedup.open" title="配方去重" width="min(760px, 94vw)">
      <div v-loading="dedup.loading">
        <p class="muted" style="margin-top: 0">调用链中用到的对象和方法基本相同（相似度 ≥ 0.8）的配方归为一组。每组第一条建议保留（已采纳、CATIA 中验证过、引用多、较早的优先），勾选的会被删除。</p>
        <el-empty v-if="!dedup.loading && !dedup.groups.length" description="没有发现重复的配方" />
        <el-checkbox-group v-model="dedup.del">
          <div v-for="(g, i) in dedup.groups" :key="i" class="dup-group">
            <div v-for="r in g" :key="r.id" class="dup-row">
              <el-checkbox :value="r.id" />
              <el-button link type="primary" class="title-link" @click="viewDoc(r)">{{ r.title }}</el-button>
              <el-tag v-if="r.keep" size="small" type="success">建议保留</el-tag>
              <el-tag size="small" :type="STATUS[r.status]?.type">{{ STATUS[r.status]?.label ?? r.status }}</el-tag>
              <span class="muted">引用 {{ r.ref_count }} · 相似度 {{ r.similarity }}</span>
            </div>
          </div>
        </el-checkbox-group>
      </div>
      <template #footer>
        <el-button @click="dedup.open = false">关闭</el-button>
        <el-button type="danger" :disabled="!dedup.del.length" @click="deleteDuplicates">删除所选（{{ dedup.del.length }}）</el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="viewer.open" :title="viewer.title" size="min(720px, 100%)">
      <template v-if="viewer.file && !viewer.file.doc_id">
        <p class="muted" style="margin-top: 0">{{ FILE_TYPES[viewer.file.type] }} · {{ viewer.entries.length }} 条 · {{ viewer.file.chunks }} 个片段</p>
        <div v-for="e in viewer.entries" :key="e.id" class="entry" :class="{ active: viewer.doc?.id === e.id }" @click="openDoc(e.id)">
          <span>{{ e.title }}</span><span class="muted">{{ kindLabel(e.kind) }} · {{ e.chunks }} 片段<template v-if="!e.enabled"> · 已停用</template></span>
        </div>
      </template>
      <div v-loading="viewer.loading">
        <template v-if="viewer.doc">
          <h4 v-if="viewer.file && !viewer.file.doc_id">{{ viewer.doc.title }}</h4>
          <p class="muted" style="margin-top: 0">
            {{ kindLabel(viewer.doc.kind) }} · {{ stackText(viewer.doc.stack) }}<template v-if="viewer.doc.language"> · {{ langLabel(viewer.doc.language) }}</template>
            · {{ AUTHORITY[viewer.doc.authority] }} · {{ viewer.doc.chunks }} 个片段<template v-if="!viewer.doc.enabled"> · 已停用</template>
          </p>
          <template v-if="editor.on">
            <el-input v-model="editor.title" placeholder="标题" style="margin-bottom: 8px" />
            <el-input v-model="editor.content" type="textarea" :autosize="{ minRows: 12, maxRows: 30 }" class="mono" />
            <div style="margin-top: 8px; text-align: right">
              <el-button @click="editor.on = false">取消</el-button>
              <el-button type="primary" :loading="editor.saving" :disabled="!editor.content.trim()" @click="saveEdit">保存</el-button>
            </div>
          </template>
          <template v-else>
            <div v-if="canEdit(viewer.doc)" style="text-align: right; margin-bottom: 6px">
              <el-button size="small" @click="startEdit">编辑</el-button>
            </div>
            <el-alert v-else-if="viewer.doc.origin === 'repo'" type="info" :closable="false" show-icon style="margin-bottom: 6px"
              :title="`来自代码库（${viewer.doc.source?.replace('repo:', '')}）：内容、标题、类型和技术栈请改代码库中的文件并提交，服务器拉代码后自动生效；启用、权威度、语言在列表中调整，文件更新后保留。${viewer.doc.source?.includes('/_prompt/') ? '这是代码规则：不参与检索，生成、修复和复查代码时按语言整份放进提示词。' : ''}`" />
            <template v-if="viewer.doc.kind === 'recipe'">
              <h4>参考程序 <span class="muted" style="font-weight: 400">按配方运行流水线，CATIA 中测试通过并发布的程序；需求命中这个配方时，生成和修复代码会参考它</span></h4>
              <p v-if="!refs.list.length" class="muted">还没有参考程序。</p>
              <div v-for="r in refs.list" :key="r.language" class="entry" @click="viewRef(r.language)">
                <span>{{ REF_LANGS[r.language] ?? r.language }} · {{ r.lines }} 行<template v-if="r.task_id"> · 任务 #{{ r.task_id }}</template><template v-if="r.release"> · 发布 v{{ r.release }}</template></span>
                <span :class="r.stale.length ? 'warn' : 'muted'">{{ r.stale.length ? r.stale.join("；") : "有效" }} · {{ fmtTime(r.saved_at) }}</span>
              </div>
              <div style="display: flex; gap: 8px; align-items: center; margin-top: 8px">
                <el-select v-model="refs.language" style="width: 120px"><el-option v-for="(v, k) in REF_LANGS" :key="k" :value="k" :label="v" /></el-select>
                <el-button :loading="refs.starting" @click="startRef">生成参考程序</el-button>
              </div>
              <template v-if="refs.code">
                <p class="muted">{{ REF_LANGS[refs.code.language] ?? refs.code.language }} 参考程序（任务 #{{ refs.code.task_id }}）</p>
                <pre class="ref-code">{{ refs.code.code }}</pre>
              </template>
            </template>
            <h4 v-if="viewer.doc.kind === 'recipe'">配方内容</h4>
            <div v-for="(t, i) in viewer.doc.chunks_text" :key="i" class="chunk"><span class="chunk-no">#{{ i + 1 }}</span><pre>{{ t }}</pre></div>
          </template>
        </template>
      </div>
    </el-drawer>

    <el-dialog v-model="enrichOpen" title="离线增强" width="min(560px, 94vw)">
      <p class="muted" style="margin-top: 0">
        用当前配置的大模型为每个片段生成中文摘要、可能的提问、关键词和用到的 API，并写入索引和向量，让中文提问能检索到英文资料和代码。
        每个片段调用一次大模型，只处理尚未增强的片段，可以随时中断后继续。
      </p>
      <el-form label-position="top">
        <el-form-item label="资料类型">
          <el-checkbox-group v-model="enrich.kinds"><el-checkbox v-for="k in ENRICH_KINDS" :key="k" :value="k">{{ kindLabel(k) }}</el-checkbox></el-checkbox-group>
        </el-form-item>
        <el-form-item label="本次最多处理（留空 = 全部）"><el-input-number v-model="enrich.limit" :min="1" :step="100" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="enrichOpen = false">取消</el-button>
        <el-button type="primary" :disabled="!enrich.kinds.length" @click="startJob('enrich', { kinds: enrich.kinds, limit: enrich.limit })">开始</el-button>
      </template>
    </el-dialog>
    <el-dialog v-model="glossaryOpen" title="中英文术语表" width="min(820px, 94vw)">
      <p class="muted" style="margin-top: 0">
        查询中出现左边的中文词时，自动加上右边的英文词参与关键词检索；CATIA API 名也会反向标注这些中文词。
        内置 {{ Object.keys(glossary?.builtin ?? {}).length }} 条，自定义 {{ Object.keys(glossary?.custom ?? {}).length }} 条。
        修改后，新入库的资料立即生效；已有资料需要“重新分词”。
      </p>
      <div style="display: flex; gap: 8px; flex-wrap: wrap">
        <el-input v-model="term.zh" placeholder="中文术语，如 焊点" style="width: 160px" />
        <el-input v-model="term.en" placeholder="英文检索词，逗号分隔，如 spotweld, weld" style="flex: 1; min-width: 220px" @keyup.enter="addTerm" />
        <el-button type="primary" @click="addTerm">添加</el-button>
        <el-button :disabled="running" @click="startJob('retokenize')">重新分词</el-button>
      </div>
      <h4>候选术语 <span class="muted" style="font-weight: 400">从离线增强结果和 API 说明中统计得到，采纳后生效</span>
        <el-button size="small" style="margin-left: 8px" @click="glossaryCall('/api/kb/glossary/mine')">重新挖掘</el-button></h4>
      <el-empty v-if="!glossary?.candidates?.length" description="暂无候选（先做离线增强或导入 CHM 帮助）" :image-size="60" />
      <el-table v-else :data="glossary.candidates" size="small" max-height="240">
        <el-table-column prop="zh" label="中文" width="120" />
        <el-table-column label="英文" min-width="180"><template #default="{ row }">{{ row.en.join(", ") }}<span v-if="row.existing.length" class="muted">（已有 {{ row.existing.join(", ") }}）</span></template></el-table-column>
        <el-table-column label="关联度 / 共现" width="120"><template #default="{ row }">{{ row.score }} / {{ row.support }}</template></el-table-column>
        <el-table-column width="150"><template #default="{ row }">
          <el-button size="small" type="primary" plain @click="saveTerm(row.zh, [...row.existing, ...row.en])">采纳</el-button>
          <el-button size="small" @click="glossaryCall(`/api/kb/glossary/candidates/${encodeURIComponent(row.zh)}/dismiss`)">忽略</el-button>
        </template></el-table-column>
      </el-table>
      <h4>自定义术语</h4>
      <div class="terms">
        <span v-for="(en, zh) in glossary?.custom ?? {}" :key="zh" class="term">{{ zh }} → {{ en.join(", ") }}
          <el-button link size="small" @click="glossaryCall(`/api/kb/glossary/terms/${encodeURIComponent(zh)}`, 'DELETE')">✕</el-button></span>
        <span v-if="!Object.keys(glossary?.custom ?? {}).length" class="muted">暂无</span>
      </div>
      <h4>内置术语 <span class="muted" style="font-weight: 400">assets/glossary.json；点 ✕ 可停用</span></h4>
      <div class="terms">
        <span v-for="(en, zh) in glossary?.builtin ?? {}" :key="zh" class="term">{{ zh }} → {{ en.join(", ") }}
          <el-button link size="small" @click="glossaryCall(`/api/kb/glossary/terms/${encodeURIComponent(zh)}`, 'DELETE')">✕</el-button></span>
      </div>
    </el-dialog>
    <el-dialog v-model="adding" title="新增知识" width="min(760px, 94vw)">
      <el-form label-position="top">
        <el-form-item label="技术栈"><el-select v-model="form.stack"><el-option v-for="s in KB_STACKS" :key="s.value" :value="s.value" :label="s.label" /></el-select></el-form-item>
        <el-form-item label="类型"><el-select v-model="form.kind"><el-option v-for="k in KINDS.filter((x) => x.value !== 'api')" :key="k.value" :value="k.value" :label="k.label" /></el-select></el-form-item>
        <el-form-item label="标题" required><el-input v-model="form.title" /></el-form-item>
        <el-form-item label="内容（Markdown；代码请选择“代码”类型）" required><el-input v-model="form.content" type="textarea" :rows="10" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="adding = false">取消</el-button><el-button type="primary" @click="addDoc">保存</el-button></template>
    </el-dialog>
  </div>
</template>

<style scoped>
.job { display: flex; align-items: center; gap: 12px; padding: 6px 0; }
.job-name { width: 110px; flex: none; font-weight: 500; font-size: 13px; }
.job-info { width: 260px; flex: none; font-size: 12px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.hit { border-top: 1px solid var(--kbe-sep); padding: 10px 0; }
.terms { display: flex; flex-wrap: wrap; gap: 6px; max-height: 200px; overflow: auto; }
.term { background: var(--kbe-fill-2); border-radius: 980px; padding: 2px 4px 2px 10px; font-size: 12.5px; }
.rag-tiles { grid-template-columns: repeat(3, 1fr); }
.group { display: flex; gap: 8px; flex-wrap: wrap; }
.add-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 10px 12px; margin-bottom: 12px; border-radius: 12px; background: var(--kbe-fill-2); }
.add-label { font-size: 13px; color: var(--kbe-text-2); margin-right: 4px; }
.folder-bar { padding: 10px 12px; margin-bottom: 10px; border-radius: 12px; border: 1px dashed var(--kbe-separator, var(--el-border-color)); }
.folder-main { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; }
.folder-bar .hint { font-size: 12px; margin-top: 4px; line-height: 1.6; }
.folder-bar .warn { color: var(--kbe-orange); }
.path-link { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; max-width: 100%; height: auto; padding: 0; white-space: normal; word-break: break-all; text-align: left; }
.path-link.missing { color: var(--kbe-text-3, var(--el-text-color-secondary)); text-decoration: line-through; }
.file-text .path-link.sub { display: block; margin: 1px 0 0; }
.add-bar .hint { font-size: 12px; }
.select-all { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 13px; margin-bottom: 10px; }
.made-tag { margin-left: 6px; cursor: pointer; }
.dup-group { border: 1px solid var(--el-border-color-lighter); border-radius: 10px; padding: 6px 10px; margin-bottom: 10px; }
.dup-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 4px 0; font-size: 13px; }
.spacer { flex: 1; }
.overview { margin-bottom: 20px; }
.degraded { margin-bottom: 20px; border-radius: 12px; }
.file { display: flex; align-items: center; gap: 10px; }
.file-text { min-width: 0; }
.file .sub { font-size: 12px; margin-top: 1px; }
.ext { flex: none; width: 40px; height: 40px; border-radius: 10px; display: grid; place-items: center; font-size: 10.5px; font-weight: 600;
  letter-spacing: 0.02em; color: var(--kbe-accent); background: var(--kbe-accent-soft); overflow: hidden; }
.ext.chm, .ext.typelib, .ext.repo { color: var(--kbe-green); background: color-mix(in srgb, var(--kbe-green) 14%, transparent); }
.ext.builtin { color: var(--kbe-text-2); background: var(--kbe-fill); }
.title-link { font-weight: 500; height: auto; padding: 0; white-space: normal; text-align: left; justify-content: flex-start; }
.kind-tag { margin: 0 4px 2px 0; }
.ops { display: flex; align-items: center; gap: 12px; }
.ops .el-button + .el-button { margin-left: 0; }
.foot { font-size: 12.5px; margin: 12px 0 0; }
.entry { display: flex; justify-content: space-between; gap: 12px; padding: 8px 10px; border-radius: 10px; cursor: pointer; font-size: 13.5px; }
.entry:hover, .entry.active { background: var(--kbe-fill-2); }
.entry .muted { flex: none; font-size: 12px; }
.entry .warn { flex: none; font-size: 12px; color: var(--kbe-orange); }
.ref-code { margin: 0; padding: 12px 14px; border-radius: 12px; background: var(--kbe-fill-2); white-space: pre; overflow: auto; max-height: 480px; font-size: 12px; line-height: 1.5; }
.chunk { position: relative; margin-bottom: 10px; }
.chunk pre { margin: 0; padding: 12px 14px; border-radius: 12px; background: var(--kbe-fill-2); white-space: pre-wrap; word-break: break-word; font-size: 12.5px; line-height: 1.55; }
.chunk-no { position: absolute; right: 10px; top: 6px; font-size: 11px; color: var(--kbe-text-3); }
@media (max-width: 768px) {
  .job { flex-wrap: wrap; } .job-info { width: 100%; } .rag-tiles { grid-template-columns: repeat(2, 1fr); }
  .overview { grid-template-columns: repeat(2, 1fr); } .add-bar .hint, .spacer { display: none; }
}
.stat-runs { padding: 4px 16px 8px 48px; }
.stat-run { display: flex; gap: 10px; align-items: baseline; padding: 3px 0; }
.stat-run > * { flex-shrink: 0; }
.stat-run .stat-reason { flex: 1 1 0; min-width: 0; color: var(--kbe-text-3); white-space: pre-wrap; overflow-wrap: anywhere; }
.cand-task { display: block; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
</style>
