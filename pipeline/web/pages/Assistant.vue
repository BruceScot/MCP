<script setup lang="ts">
// Design assistant / CATIA console: chat with the model, which operates the designer's CATIA through catia-mcp.
// Read-only tools (query, measure, interference, screenshot) run directly; tools that change the model come back
// as a plan ("pending") and only run after the user clicks 执行.
import { can } from "@shared/session";
import PageHeader from "@shared/components/PageHeader.vue";
import FoldText from "../components/FoldText.vue";
import ThinkingBlock from "../components/ThinkingBlock.vue";
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { useRouter } from "vue-router";
import { api, post } from "@shared/api";
import { KINDS, kindLabel, kindRank } from "../kinds";
import { assistantBusy, assistantClearedAt, assistantMode, assistantMsgs } from "../assistantState";

type Step = { tool: string; args?: any; ok?: boolean; result?: string; confirmed?: boolean };
type PlanStep = { tool: string; title?: string | null; tier?: string | null; args: Record<string, any> };
type Pending = {
  tool: string;
  args: Record<string, any>;
  title?: string;
  group?: string;
  tier?: string;
  steps?: PlanStep[]; // catia_batch: every step runs after one confirmation
  state: "waiting" | "done" | "failed" | "cancelled";
};
type Msg = { role: "user" | "assistant"; content: string; thinking?: string; steps?: Step[]; images?: { mimeType: string; data: string }[]; pending?: Pending | null; request?: { request_id: number; title: string } | null; knowledge?: KnowledgeHit[] };
type KnowledgeHit = { doc_id: number; kind: string; title: string };
// knowledge an answer's searches hit, grouped by kind in knowledge-base priority order (as on the task page)
const knowledgeGroups = (hits: KnowledgeHit[]) =>
  KINDS.map((k) => ({ ...k, items: hits.filter((d) => d.kind === k.value) }))
    .filter((g) => g.items.length)
    .sort((a, b) => kindRank(a.value) - kindRank(b.value));
type ToolInfo = { name: string; title: string; description: string; group: string; tier: string; confirm: boolean };
type Group = { group: string; label: string; tools: ToolInfo[] };

const msgs = assistantMsgs as unknown as import("vue").Ref<Msg[]>; // kept across pages (assistantState.ts)
const router = useRouter();
const drafting = ref(false);

// What the designer did here by hand becomes a KBE tool requirement (prefilled on the "submit requirement" page).
async function toRequirement() {
  drafting.value = true;
  try {
    const draft = await post("/api/assistant/to-requirement", {
      messages: msgs.value.filter((m) => m.content).map((m) => ({ role: m.role, content: m.content })),
      steps: msgs.value.flatMap((m) => (m.steps ?? []).map((s) => ({ tool: s.tool, args: s.args ?? {}, ok: s.ok ?? null }))),
    });
    router.push({ path: "/new", state: { draft: JSON.parse(JSON.stringify(draft)) } });
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    drafting.value = false;
  }
}
// For debugging: the conversation as shown (tool calls with arguments and results) plus the platform's record of
// this user's assistant model and tool calls of the last 24 hours (since the conversation was last cleared).
const exporting = ref(false);
function clearChat() {
  msgs.value = [];
  assistantClearedAt.value = new Date().toISOString(); // the exported log starts here
}
async function exportLog() {
  exporting.value = true;
  try {
    const since = assistantClearedAt.value ? `&since=${encodeURIComponent(assistantClearedAt.value)}` : "";
    const trace = await api(`/api/assistant/trace?hours=24${since}`);
    const log = {
      format: "kbe-assistant-log/1",
      exported_at: new Date().toISOString(),
      node: node.value,
      catia: catia.value,
      tool_mode: mode.value,
      messages: msgs.value.map(({ images, ...m }) => ({ ...m, ...(images?.length ? { images: images.length } : {}) })),
      trace,
    };
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(log, null, 1)], { type: "application/json" }));
    a.download = `kbe_assistant_${new Date().toISOString().slice(0, 19).replace(/[-:T]/g, "")}.json`;
    a.click();
    URL.revokeObjectURL(a.href);
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    exporting.value = false;
  }
}
// The design model open in CATIA (and what is selected in it) -> case / rule / recipe drafts for review.
const modelOpen = ref(false);
const modelBusy = ref(false);
const modelNote = ref("");
const modelResult = ref<any>(null);
// shown by knowledge-base priority (the order knowledge goes into prompts; 1 = first)
const modelDrafts = computed(() =>
  [...(modelResult.value?.drafts ?? [])].sort((a: any, b: any) => kindRank(a.kind) - kindRank(b.kind)),
);
const PRIORITY_TEXT = KINDS.map((k, i) => `${i + 1} ${k.label}`).join(" > ");
async function analyseModel() {
  modelBusy.value = true;
  modelResult.value = null;
  try {
    modelResult.value = await post("/api/assistant/model-knowledge", { note: modelNote.value });
    ElMessage.success(`已生成 ${modelResult.value.drafts.length} 条知识草稿，管理员在“知识审核”中确认后才会使用`);
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    modelBusy.value = false;
  }
}

// A macro the designer recorded in CATIA -> an operation recipe draft (call chain for C# / Python programs).
const macroOpen = ref(false);
const macroSaving = ref(false);
const macroForm = ref({ title: "", description: "", code: "" });
async function readMacroFile(file: File) {
  const buf = await file.arrayBuffer();
  const bom = new Uint8Array(buf.slice(0, 2));
  // CATIA writes recorded macros in the system code page (GBK on Chinese Windows) unless saved as UTF-8 / UTF-16
  const enc = bom[0] === 0xff && bom[1] === 0xfe ? "utf-16le" : new Uint8Array(buf.slice(0, 3))[0] === 0xef ? "utf-8" : "gbk";
  macroForm.value.code = new TextDecoder(enc).decode(buf);
  if (!macroForm.value.title) macroForm.value.title = file.name.replace(/\.[^.]+$/, "");
  return false;
}
async function saveMacro() {
  macroSaving.value = true;
  try {
    const doc = await post("/api/kb/recipes/from-macro", macroForm.value);
    ElMessage.success(`已生成配方草稿「${doc.title}」，管理员在“知识审核”中采纳后用于 C# / Python 程序生成`);
    macroOpen.value = false;
    macroForm.value = { title: "", description: "", code: "" };
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    macroSaving.value = false;
  }
}

const input = ref("");
const busy = assistantBusy;
const mode = assistantMode;
const node = ref<any>({ connected: false, ready: false });
const catia = ref<any>(null);
// The tool list takes a column next to the chat: hidden by default so the chat gets the width.
const showTools = ref(false);
const groups = ref<Group[]>([]);
const list = ref<HTMLDivElement>();

// Chinese names for the common tools; others show catia-mcp's own title.
const ZH: Record<string, string> = {
  catia_status: "CATIA 状态", catia_get_tree: "结构树", catia_list_documents: "打开的文档", catia_new_part: "新建零件",
  catia_save: "保存", catia_save_as: "另存为", catia_save_to_folder: "保存到文件夹", catia_update: "更新", catia_list_parameters: "参数列表", catia_set_parameter: "修改参数",
  catia_create_parameter: "新建参数", catia_measure: "测量元素", catia_measure_body: "测量实体", catia_measure_distance: "测量距离",
  catia_measure_angle: "测量角度", catia_list_faces: "列出面", catia_list_edges: "列出边", catia_screenshot: "截图",
  catia_fit_all: "全部适应", catia_set_view: "切换视角", catia_translate_body: "平移实体", catia_rotate_body: "旋转实体",
  catia_gsd_translate: "平移曲线/曲面", catia_gsd_rotate: "旋转曲线/曲面", catia_list_components: "部件列表",
  catia_check_interference: "干涉检查", catia_measure_components: "部件间距离", catia_measure_component: "部件质量特性",
  catia_move_component: "移动/转动部件", catia_rotation_sweep: "旋转校核", catia_set_position: "部件绝对定位", catia_add_constraint: "装配约束",
  catia_add_components: "插入部件", catia_get_properties: "读取属性", catia_set_properties: "设置属性",
  catia_apply_material: "应用材料", catia_create_sketch: "草图", catia_pad: "凸台", catia_pocket: "凹槽",
  catia_fillet: "倒圆角", catia_gsd_point: "点", catia_batch: "批量执行",
};
const byName = computed(
  () => Object.fromEntries(groups.value.flatMap((g) => g.tools).map((t) => [t.name, { ...t, title: ZH[t.name] ?? t.title }])) as Record<string, ToolInfo>,
);
const groupLabel = computed(() => Object.fromEntries(groups.value.map((g) => [g.group, g.label])) as Record<string, string>);
const waiting = computed(() => msgs.value.some((m) => m.pending?.state === "waiting"));
const allTools = computed(() => groups.value.flatMap((g) => g.tools));
const writeCount = computed(() => allTools.value.filter((t) => t.confirm).length);

watch(() => msgs.value.length, async () => { await nextTick(); list.value?.scrollTo({ top: list.value.scrollHeight, behavior: "smooth" }); });

async function loadTools() {
  try {
    const r = await api("/api/assistant/tools");
    node.value = r.node;
    groups.value = r.groups;
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
async function refreshStatus(notify = false) {
  const r = await post("/api/assistant/status");
  node.value = r.node;
  if (!r.busy) catia.value = r.catia;
  if (r.error) ElMessage.warning(r.error);
  else if (!notify) {
    /* opened the page: no message */
  } else if (r.busy) ElMessage.info("CATIA 正在执行操作，稍后再刷新");
  else if (r.catia) ElMessage.success(`连接 CATIA 成功：${r.catia.catia?.label ?? "CATIA"}`);
  else if (!r.node?.ready) ElMessage.warning("执行节点未就绪：请确认设计师电脑上的 Bridge 已启动");
  if (r.node.ready) loadTools();
}
// The bridge may still be connecting, or CATIA not started yet, when the page opens: keep checking while the page
// is open (the server skips the CATIA check while CATIA is in use).
let poller: number | undefined;
function stopPoll() {
  if (poller !== undefined) {
    window.clearTimeout(poller);
    poller = undefined;
  }
}
async function poll() {
  if (busy.value) return;
  try {
    const r = await post("/api/assistant/status");
    node.value = r.node;
    if (!r.busy) catia.value = r.catia;
    if (r.node.ready && !groups.value.length) await loadTools();
  } catch {
    /* server not reachable yet: keep polling */
  }
}
onMounted(async () => {
  nextTick(() => list.value?.scrollTo({ top: list.value.scrollHeight }));
  await loadTools();
  if (node.value.ready && groups.value.length) await refreshStatus();
  else await poll();
  schedule();
  document.addEventListener("visibilitychange", onVisible);
});
onUnmounted(() => {
  stopPoll();
  document.removeEventListener("visibilitychange", onVisible);
});
// Every catia_status call reaches the user's node (and its log), so poll slowly once the node is ready;
// while it is not, poll often so the page notices it connecting.
function schedule() {
  stopPoll();
  poller = window.setTimeout(async () => {
    await poll();
    schedule();
  }, node.value.ready ? 300000 : 10000);
}
function onVisible() {
  if (document.visibilityState === "visible") poll().then(schedule);
}

// What the model sees of earlier turns: its plans and whether they were cancelled.
function historyText(m: Msg): string {
  if (!m.pending) return m.content;
  const plan = `\n【计划调用】${m.pending.tool} 参数：${JSON.stringify(m.pending.args)}`;
  return m.content + plan + (m.pending.state === "cancelled" ? "\n（用户取消了这个操作）" : "");
}
async function ask(history: Msg[], confirmed?: { tool: string; args: any }) {
  busy.value = true;
  try {
    const r = await post("/api/assistant/chat", {
      messages: history.map((m) => ({ role: m.role, content: historyText(m) })),
      confirmed,
    });
    mode.value = r.mode;
    msgs.value = [
      ...msgs.value,
      {
        role: "assistant",
        content: r.answer,
        thinking: r.thinking || undefined,
        steps: r.steps,
        images: r.images,
        pending: r.pending ? { ...r.pending, state: "waiting" } : null,
        request: r.capability_request,
        knowledge: r.knowledge?.length ? r.knowledge : undefined,
      },
    ];
    return r;
  } catch (e: any) {
    ElMessage.error(e.message);
    return null;
  } finally {
    busy.value = false;
  }
}
async function send() {
  const text = input.value.trim();
  if (!text || busy.value) return;
  for (const m of msgs.value) if (m.pending?.state === "waiting") m.pending.state = "cancelled"; // a new request replaces the plan
  msgs.value = [...msgs.value, { role: "user", content: text }];
  input.value = "";
  if (!(await ask(msgs.value))) {
    msgs.value = msgs.value.slice(0, -1);
    input.value = text;
  }
}
async function execute(m: Msg) {
  if (!m.pending || busy.value) return;
  const p = m.pending;
  p.state = "done";
  const r = await ask(msgs.value, { tool: p.tool, args: p.args });
  if (!r) p.state = "waiting";
  else if (r.steps?.[0]?.confirmed && r.steps[0].ok === false) p.state = "failed";
}
function cancel(m: Msg) {
  if (m.pending) m.pending.state = "cancelled";
}
function onKey(e: KeyboardEvent) {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
}

// while the assistant waits for an answer, the CATIA queue is checked: its tool calls wait behind running tests
const busyText = computed(() => {
  const q = node.value.queue;
  const mine = q?.waiting?.filter((w: any) => w.kind === "assistant").length;
  return mine && q.holder ? `正在排队等 CATIA（CATIA 正在${q.holder.label}）` : "思考中";
});
// while a turn runs: the model's thinking and tool steps so far (polled), and the stop button
const live = ref<{ thinking: string; steps: { text: string; ok: boolean | null }[]; since: string } | null>(null);
const stopping = ref(false);
async function stop() {
  stopping.value = true;
  try { await post("/api/assistant/stop"); } catch (e: any) { ElMessage.error(e.message); } finally { stopping.value = false; }
}
let queuePoll: number | undefined;
let livePoll: number | undefined;
watch(busy, (b) => {
  if (b && queuePoll === undefined) queuePoll = window.setInterval(async () => { try { node.value = (await api("/api/assistant/tools")).node; } catch { /* keep the last state */ } }, 3000);
  if (!b && queuePoll !== undefined) { window.clearInterval(queuePoll); queuePoll = undefined; }
  if (b && livePoll === undefined) livePoll = window.setInterval(async () => { try { live.value = await api("/api/assistant/live"); } catch { /* keep the last state */ } }, 1000);
  if (!b && livePoll !== undefined) { window.clearInterval(livePoll); livePoll = undefined; live.value = null; }
}, { immediate: true });
onUnmounted(() => {
  if (queuePoll !== undefined) window.clearInterval(queuePoll);
  if (livePoll !== undefined) window.clearInterval(livePoll);
  queuePoll = livePoll = undefined;
});
const nodeTag = computed(() => {
  if (!node.value.connected) return { type: "info" as const, text: "未连接执行节点" };
  if (!node.value.ready) return { type: "warning" as const, text: `${node.value.hostname}：CATIA 服务未就绪` };
  const q = node.value.queue;
  if (q?.holder) {
    const more = q.waiting?.length ? `，另有 ${q.waiting.length} 个在排队（你的操作会排在后面）` : "";
    return { type: "warning" as const, text: `${node.value.hostname}：CATIA 正在${q.holder.label}${more}` };
  }
  if (node.value.busy_task) return { type: "warning" as const, text: `${node.value.hostname}：正在执行任务 ${node.value.busy_task}` };
  return { type: "success" as const, text: `${node.value.hostname}：已连接` };
});
const catiaText = computed(() => {
  const c = catia.value;
  if (!c) return "";
  const docs = (c.documents || []).map((d: any) => d.name).join("、");
  return `${c.catia?.label ?? "CATIA"}${c.active_document ? ` · 活动文档 ${c.active_document}` : ""}${docs ? ` · 打开 ${docs}` : " · 未打开文档"}`;
});
const fmtArg = (v: any) => (typeof v === "string" ? v : JSON.stringify(v));
const stepTitle = (s: Step) => `${byName.value[s.tool]?.title ?? s.tool}${s.confirmed ? "（已确认）" : ""}${s.ok === false ? " · 失败" : ""}`;
const EXAMPLES = [
  "检查当前装配有没有干涉",
  "测量 Part1.1 和 Part2.1 之间的最小距离",
  "把 Part2.1 沿 X 方向移动 5 mm",
  "把当前零件的零件号改成 KBE-001，版本 B",
  "测量 PartBody 的体积和重心，密度 7850",
];
</script>

<template>
  <div class="page">
    <PageHeader title="设计助手" subtitle="用对话操作本机 CATIA：查询、测量、干涉检查、移动 / 转动、属性设置。修改模型前需要你确认">
      <el-tag :type="nodeTag.type">{{ nodeTag.text }}</el-tag>
      <el-tag v-if="mode" type="info">工具调用：{{ mode === "native" ? "原生" : "平台模拟" }}</el-tag>
      <el-button @click="refreshStatus(true)">刷新状态</el-button>
      <el-button :type="showTools ? 'primary' : 'default'" plain title="显示 / 隐藏助手可以使用的 CATIA 工具列表" @click="showTools = !showTools">
        CATIA 工具{{ allTools.length ? `（${allTools.length}）` : "" }}
      </el-button>
      <el-button :disabled="!msgs.length" title="同时清空导出日志中此前的模型和工具调用记录" @click="clearChat">清空对话</el-button>
      <el-button :loading="exporting" title="下载对话、每一步 CATIA 操作的参数和结果，以及平台记录的模型调用（最近 24 小时），用于排查问题" @click="exportLog">导出日志</el-button>
      <el-button title="分析 CATIA 中打开的设计数模（和选中的元素），整理成案例、设计规则和配方草稿" @click="modelOpen = true">数模 → 知识</el-button>
      <el-button v-if="can('kb.manage')" title="把在 CATIA 中录制的宏（工具 → 宏 → 开始录制）整理成操作配方，供 C# / Python 程序生成参考" @click="macroOpen = true">录制宏 → 配方</el-button>
      <el-button type="primary" :disabled="!msgs.some((m) => m.role === 'user') || busy" :loading="drafting" title="把这段对话中的操作整理成 KBE 工具需求，确认后提交给平台生成代码" @click="toRequirement">生成 KBE 工具</el-button>
    </PageHeader>

    <div :class="['layout', { 'no-tools': !showTools }]">
      <el-card class="chat" shadow="never">
        <div v-if="catiaText" class="catia-line muted">{{ catiaText }}</div>
        <div ref="list" class="msgs">
          <div v-if="!msgs.length" class="empty">
            <p class="muted">可以这样说：</p>
            <button v-for="e in EXAMPLES" :key="e" class="example" @click="input = e">{{ e }}</button>
          </div>
          <div v-for="(m, i) in msgs" :key="i" :class="['msg', `r-${m.role}`]">
            <ThinkingBlock v-if="m.role === 'assistant' && m.thinking" :thinking="m.thinking" />
            <div v-if="m.content" class="bubble"><FoldText :text="m.content" :markdown="m.role === 'assistant'" /></div>
            <div v-if="m.steps?.length" class="steps">
              <el-popover v-for="(s, j) in m.steps" :key="j" placement="bottom-start" :width="420" trigger="click">
                <template #reference>
                  <span :class="['step', { bad: s.ok === false, done: s.confirmed }]">{{ stepTitle(s) }}</span>
                </template>
                <div class="pop">
                  <b>{{ s.tool }}</b>
                  <code>{{ JSON.stringify(s.args) }}</code>
                  <pre class="log">{{ s.result }}</pre>
                </div>
              </el-popover>
            </div>
            <el-collapse v-if="m.knowledge?.length && can('kb.manage')" class="knowledge-used">
              <el-collapse-item>
                <template #title>
                  <span class="muted">命中的知识 {{ m.knowledge.length }} 条：</span>
                  <span v-for="g in knowledgeGroups(m.knowledge)" :key="g.value" class="kgroup-sum">{{ g.label }} {{ g.items.length }}</span>
                </template>
                <div class="kgroup-hint muted">按知识库优先级排列</div>
                <div v-for="g in knowledgeGroups(m.knowledge)" :key="g.value" class="kgroup">
                  <span class="kgroup-label">{{ g.label }}</span>
                  <span class="kgroup-items">
                    <router-link v-for="d in g.items" :key="d.doc_id" :to="`/kb?doc=${d.doc_id}`">
                      <el-tag size="small" :type="g.value === 'recipe' ? 'success' : 'info'">{{ d.title.replace(/^配方：/, "") }}</el-tag>
                    </router-link>
                  </span>
                </div>
              </el-collapse-item>
            </el-collapse>
            <div v-if="m.images?.length" class="images">
              <el-image
                v-for="(img, k) in m.images"
                :key="k"
                :src="`data:${img.mimeType};base64,${img.data}`"
                :preview-src-list="m.images.map((x) => `data:${x.mimeType};base64,${x.data}`)"
                :initial-index="k"
                fit="contain"
                class="shot"
              />
            </div>
            <router-link v-if="m.request" :to="`/capabilities?id=${m.request.request_id}`" class="request-link">
              已提交能力需求 #{{ m.request.request_id }}：{{ m.request.title }} →
            </router-link>
            <div v-if="m.pending" :class="['plan', m.pending.state]">
              <div class="plan-head">
                <span class="plan-badge">{{ m.pending.state === "waiting" ? "待确认" : m.pending.state === "done" ? "已执行" : m.pending.state === "failed" ? "执行失败" : "已取消" }}</span>
                <b v-if="m.pending.steps">一次执行 {{ m.pending.steps.length }} 步</b>
                <b v-else>{{ byName[m.pending.tool]?.title ?? m.pending.title ?? m.pending.tool }}</b>
                <span class="muted">{{ groupLabel[m.pending.group || ""] ?? m.pending.group }} · {{ m.pending.tool }}</span>
              </div>
              <ol v-if="m.pending.steps" class="plan-steps">
                <li v-for="(st, i) in m.pending.steps" :key="i">
                  <div>
                    <b>{{ byName[st.tool]?.title ?? st.title ?? st.tool }}</b>
                    <span class="muted"> · {{ st.tool }}</span>
                  </div>
                  <div class="muted step-args">
                    <span v-for="(v, k) in st.args" :key="k">{{ k }}={{ fmtArg(v) }}</span>
                  </div>
                </li>
              </ol>
              <dl v-else class="args">
                <template v-for="(v, k) in m.pending.args" :key="k">
                  <dt>{{ k }}</dt>
                  <dd>{{ fmtArg(v) }}</dd>
                </template>
                <dd v-if="!Object.keys(m.pending.args).length" class="muted">（无参数）</dd>
              </dl>
              <div v-if="m.pending.state === 'waiting'" class="plan-actions">
                <el-button size="small" :disabled="busy" @click="cancel(m)">取消</el-button>
                <el-button size="small" type="primary" :loading="busy" @click="execute(m)">执行</el-button>
              </div>
            </div>
          </div>
          <div v-if="busy" class="msg r-assistant">
            <ThinkingBlock live :label="busyText" :thinking="live?.thinking" :steps="live?.steps" :since="live?.since" />
          </div>
        </div>
        <div class="composer">
          <el-input
            v-model="input"
            type="textarea"
            :autosize="{ minRows: 2, maxRows: 6 }"
            :placeholder="waiting ? '有待确认的操作；直接输入新的要求会取消它' : '输入要求，Enter 发送，Shift+Enter 换行'"
            @keydown="onKey"
          />
          <el-button v-if="busy" type="danger" plain :loading="stopping" class="send" title="停止这一轮回答；已经发给 CATIA 的操作仍会执行完" @click="stop">停止</el-button>
          <el-button v-else type="primary" class="send" @click="send">发送</el-button>
        </div>
      </el-card>

      <el-card v-if="showTools" class="tools" shadow="never">
        <div class="tools-head">
          <b>可用的 CATIA 工具</b>
          <span class="count">{{ allTools.length }} 个 <el-button link size="small" @click="showTools = false">隐藏</el-button></span>
        </div>
        <template v-if="groups.length">
          <p class="muted hint">
            助手可直接使用下列全部工具。<span class="lock">需确认</span> 的工具会修改模型，执行前需要你确认（共 {{ writeCount }} 个）。
          </p>
          <el-collapse class="group-list">
            <el-collapse-item v-for="g in groups" :key="g.group" :name="g.group">
              <template #title>
                <span class="g-title">{{ g.label }}</span>
                <span class="muted g-count">{{ g.tools.length }}</span>
              </template>
              <div v-for="t in g.tools" :key="t.name" class="tool-row">
                <div class="t-name">
                  {{ byName[t.name]?.title ?? t.title }}
                  <span v-if="t.confirm" class="lock">需确认</span>
                  <span class="muted t-id">{{ t.name }}</span>
                </div>
                <div class="muted t-desc">{{ t.description }}</div>
              </div>
            </el-collapse-item>
          </el-collapse>
        </template>
        <el-empty v-else :image-size="64" description="执行节点未连接或未就绪：只能查询知识库。请确认设计师电脑上的 Bridge 已启动并连接 CATIA，稍候自动刷新。" />
      </el-card>
    </div>

    <el-dialog v-model="modelOpen" title="设计数模 → 知识" width="min(720px, 94vw)">
      <p class="muted macro-tip">
        在 CATIA 中打开一个已有的设计数模并设为当前文档；需要重点说明的面、边、点或特征可以先在 CATIA 中选中（按住 Ctrl 多选）。
        平台读取特征、尺寸、参数和选中元素的测量值，截一张图交给视觉模型，再由大模型整理成<b>案例、设计规则和配方</b>草稿。
        草稿都进入“知识审核”，管理员确认后才会被检索使用。
      </p>
      <el-input v-model="modelNote" type="textarea" :rows="3" maxlength="4000" placeholder="说明（可选）：这是什么零件 / 检具，选中的元素是什么，哪些尺寸由零件决定" />
      <div v-if="modelResult" class="model-result">
        <div class="muted">数模：{{ modelResult.document }}</div>
        <div v-for="d in modelDrafts" :key="d.id" class="draft">
          <el-tag size="small" :type="d.kind === 'recipe' ? 'warning' : d.kind === 'rule' ? 'success' : 'info'">{{ kindLabel(d.kind) }} · 优先级 {{ kindRank(d.kind) + 1 }}</el-tag>
          <span>{{ d.title }}</span>
          <el-tag size="small" type="info" effect="plain">待审核</el-tag>
        </div>
        <div v-if="modelResult.relations?.length" class="questions">
          <div class="muted">元素之间的关系（被引用的元素要先建，已写入案例）：</div>
          <div v-for="(r, i) in modelResult.relations" :key="i">· {{ r }}</div>
        </div>
        <div v-if="modelResult.order?.length" class="questions">
          <div class="muted">建模顺序：</div>
          <div v-for="(o, i) in modelResult.order" :key="i">{{ i + 1 }}. {{ o }}</div>
        </div>
        <div class="muted prio">知识库优先级（检索命中后放进 Prompt 的先后，数字小的在前）：{{ PRIORITY_TEXT }}</div>
        <div v-if="modelResult.questions?.length" class="questions">
          <div class="muted">需要你确认：</div>
          <div v-for="(q, i) in modelResult.questions" :key="i">· {{ q }}</div>
        </div>
        <details class="picture"><summary>截图描述</summary><FoldText :text="modelResult.picture" /></details>
      </div>
      <template #footer>
        <el-button @click="modelOpen = false">关闭</el-button>
        <el-button v-if="modelResult && can('kb.manage')" @click="router.push('/review')">去知识审核</el-button>
        <el-button type="primary" :loading="modelBusy" :disabled="!node.ready" @click="analyseModel">{{ modelResult ? "重新分析" : "分析并生成知识草稿" }}</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="macroOpen" title="录制宏 → 操作配方" width="min(680px, 94vw)">
      <p class="muted macro-tip">
        在 CATIA 中“工具 → 宏 → 开始录制”，做一遍要自动化的操作，停止录制后把宏文件（.CATScript / .catvbs）选进来或粘贴。
        平台用大模型把它整理成与语言无关的调用链（去掉界面操作和固定对象名），作为草稿进入“知识审核”，采纳后在 C# / Python 程序的方案、生成和修复中参考。
      </p>
      <el-form label-position="top">
        <el-form-item label="操作名称"><el-input v-model="macroForm.title" placeholder="例如：在几何集中创建坐标点" maxlength="200" /></el-form-item>
        <el-form-item label="操作说明（可选）">
          <el-input v-model="macroForm.description" type="textarea" :rows="2" placeholder="录制时做了什么、前提条件、哪些值是可变的" maxlength="2000" />
        </el-form-item>
        <el-form-item label="录制的宏">
          <div class="macro-code">
            <el-upload :show-file-list="false" accept=".CATScript,.catvbs,.vbs,.bas,.txt" :before-upload="readMacroFile">
              <el-button size="small">选择宏文件</el-button>
            </el-upload>
            <el-input v-model="macroForm.code" type="textarea" :rows="10" placeholder="或直接粘贴宏代码" class="mono" />
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="macroOpen = false">取消</el-button>
        <el-button type="primary" :loading="macroSaving" :disabled="macroForm.code.trim().length < 10" @click="saveMacro">生成配方草稿</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.model-result { margin-top: 12px; display: flex; flex-direction: column; gap: 6px; font-size: 13px; }
.model-result .draft { display: flex; gap: 8px; align-items: center; }
.model-result .prio { font-size: 12px; line-height: 1.6; }
.model-result .questions { margin-top: 4px; line-height: 1.6; }
.model-result .picture summary { cursor: pointer; color: var(--kbe-text-2); }
.macro-tip { margin: 0 0 12px; font-size: 13px; line-height: 1.6; }
.macro-code { display: flex; flex-direction: column; gap: 8px; width: 100%; }
.mono :deep(textarea) { font-family: "SF Mono", Menlo, Consolas, monospace; font-size: 12.5px; }
.layout { display: grid; grid-template-columns: minmax(0, 1fr) 320px; gap: 16px; align-items: start; }
.layout.no-tools { grid-template-columns: minmax(0, 1fr); }
.chat :deep(.el-card__body) { display: flex; flex-direction: column; gap: 10px; }
.catia-line { font-size: 12.5px; padding: 6px 10px; background: var(--kbe-fill-2); border-radius: 10px; }
.msgs { min-height: 360px; max-height: calc(100vh - 330px); overflow-y: auto; display: flex; flex-direction: column; gap: 12px; padding: 4px 2px; }
.empty { display: flex; flex-direction: column; align-items: flex-start; gap: 8px; padding: 12px 4px; }
.empty p { margin: 0 0 2px; font-size: 13px; }
.example { border: 1px solid var(--kbe-sep); background: var(--kbe-surface); color: var(--kbe-text); border-radius: 980px; padding: 6px 14px; font-size: 13.5px; cursor: pointer; text-align: left; }
.example:hover { border-color: var(--kbe-accent); color: var(--kbe-accent); }
.msg { display: flex; flex-direction: column; gap: 6px; max-width: 88%; }
.msg.r-user { align-self: flex-end; align-items: flex-end; }
.msg.r-assistant { align-self: flex-start; }
.bubble { white-space: pre-wrap; word-break: break-word; padding: 9px 13px; border-radius: 16px; font-size: 14px; line-height: 1.55; }
.r-user .bubble { background: var(--kbe-accent); color: #fff; border-bottom-right-radius: 5px; }
.r-user .bubble :deep(.fold) { color: #fff; }
.r-assistant .bubble { background: var(--kbe-fill-2); border-bottom-left-radius: 5px; }
.steps { display: flex; flex-wrap: wrap; gap: 5px; }
.knowledge-used { margin-top: 6px; max-width: 100%; }
.knowledge-used :deep(.el-collapse-item__header) { height: auto; min-height: 32px; line-height: 1.6; flex-wrap: wrap; }
.knowledge-used .kgroup-sum { margin-left: 8px; font-size: 13px; }
.knowledge-used .kgroup { display: flex; gap: 8px; align-items: flex-start; margin-top: 6px; }
.knowledge-used .kgroup-label { flex: 0 0 72px; font-size: 13px; color: var(--el-text-color-secondary); line-height: 24px; }
.knowledge-used .kgroup-items { display: flex; flex-wrap: wrap; gap: 6px; min-width: 0; }
.knowledge-used .kgroup-hint { font-size: 12px; }
.knowledge-used .kgroup-items a { max-width: 100%; }
.knowledge-used .kgroup-items .el-tag { max-width: 100%; white-space: normal; word-break: break-all; height: auto; min-height: 24px; }
.step { font-size: 12px; color: var(--kbe-text-2); background: var(--kbe-fill-2); border-radius: 980px; padding: 2px 9px; cursor: pointer; }
.step.done { color: var(--kbe-green); }
.step.bad { color: var(--kbe-red); }
.pop { display: flex; flex-direction: column; gap: 6px; }
.pop code { font-size: 12px; word-break: break-all; }
.pop .log { max-height: 260px; margin: 0; }
.images { display: flex; flex-wrap: wrap; gap: 8px; }
.shot { width: 280px; max-width: 100%; border-radius: 12px; border: 1px solid var(--kbe-sep); background: var(--kbe-surface-2); }
.plan { border: 1px solid var(--kbe-sep); border-left: 3px solid var(--kbe-orange); border-radius: 12px; padding: 10px 12px; background: var(--kbe-surface); min-width: 260px; }
.plan.done { border-left-color: var(--kbe-green); }
.plan.cancelled { border-left-color: var(--kbe-text-3); opacity: 0.7; }
.plan-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 8px; }
.plan-head .muted { font-size: 12px; }
.plan-badge { font-size: 11.5px; font-weight: 600; color: var(--kbe-orange); }
.plan.done .plan-badge { color: var(--kbe-green); }
.plan.failed { border-left-color: var(--kbe-red); }
.plan.failed .plan-badge { color: var(--kbe-red); }
.plan.cancelled .plan-badge { color: var(--kbe-text-3); }
.args { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 3px 12px; margin: 8px 0 0; font-size: 13px; }
.args dt { color: var(--kbe-text-2); }
.args dd { margin: 0; word-break: break-all; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12.5px; }
.plan-steps { margin: 8px 0 0; padding-left: 20px; display: grid; gap: 6px; }
.plan-steps li { font-size: 13px; }
.step-args { font-size: 12px; display: flex; flex-wrap: wrap; gap: 2px 10px; word-break: break-all; }
.plan-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 10px; }
.composer { display: flex; gap: 8px; align-items: stretch; }
.send { height: auto; }
.tools { position: sticky; top: 16px; }
.tools-head { display: flex; justify-content: space-between; align-items: baseline; }
.count { font-size: 12.5px; color: var(--kbe-text-2); font-variant-numeric: tabular-nums; }
.hint { font-size: 12px; line-height: 1.5; margin: 8px 0 6px; }
.lock { font-size: 11px; color: var(--kbe-orange); border: 1px solid currentColor; border-radius: 4px; padding: 0 4px; margin-left: 6px; }
.group-list { border: none; max-height: calc(100vh - 360px); overflow-y: auto; }
.g-title { font-weight: 600; }
.g-count { font-size: 12px; margin-left: 8px; }
.tool-row { padding: 2px 0 6px; }
.t-name { font-size: 13px; }
.t-id { font-size: 11px; margin-left: 8px; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
.t-desc { font-size: 11.5px; line-height: 1.4; }
@media (max-width: 960px) {
  .layout { grid-template-columns: minmax(0, 1fr); }
  .tools { position: static; }
  .group-list { max-height: none; }
  .msg { max-width: 100%; }
  .msgs { max-height: none; min-height: 240px; }
}
.request-link { display: inline-block; margin-top: 8px; font-size: 13px; }
</style>
