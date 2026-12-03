<script setup lang="ts">
// Design assistant / CATIA console: chat with the model, which operates the designer's CATIA through catia-mcp.
// Read-only tools (query, measure, interference, screenshot) run directly; tools that change the model come back
// as a plan ("pending") and only run after the user clicks 执行.
import PageHeader from "../components/PageHeader.vue";
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { api, post } from "../api";

type Step = { tool: string; args?: any; ok?: boolean; result?: string; confirmed?: boolean };
type Pending = { tool: string; args: Record<string, any>; title?: string; group?: string; state: "waiting" | "done" | "cancelled" };
type Msg = { role: "user" | "assistant"; content: string; steps?: Step[]; images?: { mimeType: string; data: string }[]; pending?: Pending | null };
type ToolInfo = { name: string; title: string; description: string; group: string; tier: string; confirm: boolean };
type Group = { group: string; label: string; tools: ToolInfo[] };
type Preset = { key: string; label: string; tools: string[] };

const STORE = "kbe.assistant.tools";
const msgs = ref<Msg[]>([]);
const input = ref("");
const busy = ref(false);
const mode = ref("");
const node = ref<any>({ connected: false, ready: false });
const catia = ref<any>(null);
const limit = ref(12);
const groups = ref<Group[]>([]);
const presets = ref<Preset[]>([]);
const preset = ref("inspect");
const selected = ref<string[]>([]);
const list = ref<HTMLDivElement>();

// Chinese names for the common tools; others show catia-mcp's own title.
const ZH: Record<string, string> = {
  catia_status: "CATIA 状态", catia_get_tree: "结构树", catia_list_documents: "打开的文档", catia_new_part: "新建零件",
  catia_save: "保存", catia_update: "更新", catia_list_parameters: "参数列表", catia_set_parameter: "修改参数",
  catia_create_parameter: "新建参数", catia_measure: "测量元素", catia_measure_body: "测量实体", catia_measure_distance: "测量距离",
  catia_measure_angle: "测量角度", catia_list_faces: "列出面", catia_list_edges: "列出边", catia_screenshot: "截图",
  catia_fit_all: "全部适应", catia_set_view: "切换视角", catia_translate_body: "平移实体", catia_rotate_body: "旋转实体",
  catia_gsd_translate: "平移曲线/曲面", catia_gsd_rotate: "旋转曲线/曲面", catia_list_components: "部件列表",
  catia_check_interference: "干涉检查", catia_measure_components: "部件间距离", catia_measure_component: "部件质量特性",
  catia_move_component: "移动/转动部件", catia_set_position: "部件绝对定位", catia_add_constraint: "装配约束",
  catia_add_components: "插入部件", catia_get_properties: "读取属性", catia_set_properties: "设置属性",
  catia_apply_material: "应用材料", catia_create_sketch: "草图", catia_pad: "凸台", catia_pocket: "凹槽",
  catia_fillet: "倒圆角", catia_gsd_point: "点", catia_batch: "批量执行",
};
const byName = computed(
  () => Object.fromEntries(groups.value.flatMap((g) => g.tools).map((t) => [t.name, { ...t, title: ZH[t.name] ?? t.title }])) as Record<string, ToolInfo>,
);
const groupLabel = computed(() => Object.fromEntries(groups.value.map((g) => [g.group, g.label])) as Record<string, string>);
const waiting = computed(() => msgs.value.some((m) => m.pending?.state === "waiting"));
const writeCount = computed(() => selected.value.filter((n) => byName.value[n]?.confirm).length);

function loadSaved(): { preset: string; tools: string[] } | null {
  try {
    return JSON.parse(localStorage.getItem(STORE) || "null");
  } catch {
    return null;
  }
}
watch([preset, selected], () => {
  try {
    localStorage.setItem(STORE, JSON.stringify({ preset: preset.value, tools: selected.value }));
  } catch {
    /* private mode: not remembered */
  }
});
watch(() => msgs.value.length, async () => { await nextTick(); list.value?.scrollTo({ top: list.value.scrollHeight, behavior: "smooth" }); });

async function loadTools() {
  try {
    const r = await api("/api/assistant/tools");
    node.value = r.node;
    limit.value = r.limit;
    groups.value = r.groups;
    presets.value = r.presets;
    const saved = loadSaved();
    const names = new Set(r.groups.flatMap((g: Group) => g.tools.map((t) => t.name)));
    if (saved?.preset === "custom" && saved.tools.length) {
      preset.value = "custom";
      selected.value = saved.tools.filter((n) => names.has(n));
    } else {
      applyPreset(saved?.preset && r.presets.some((p: Preset) => p.key === saved.preset) ? saved.preset : "inspect");
    }
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
async function refreshStatus() {
  const r = await post("/api/assistant/status");
  node.value = r.node;
  catia.value = r.catia;
  if (r.error) ElMessage.warning(r.error);
  if (r.node.ready && !groups.value.length) loadTools();
}
onMounted(async () => { await loadTools(); if (node.value.ready) refreshStatus(); });

function applyPreset(key: string) {
  preset.value = key;
  const p = presets.value.find((x) => x.key === key);
  if (p) selected.value = [...p.tools];
}
function toggle(name: string, on: boolean) {
  preset.value = "custom";
  selected.value = on ? [...selected.value, name] : selected.value.filter((n) => n !== name);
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
      tools: selected.value,
      confirmed,
    });
    mode.value = r.mode;
    if (r.omitted?.length) ElMessage.warning(`工具超过上限 ${limit.value} 个，未使用：${r.omitted.join(", ")}`);
    msgs.value = [
      ...msgs.value,
      { role: "assistant", content: r.answer, steps: r.steps, images: r.images, pending: r.pending ? { ...r.pending, state: "waiting" } : null },
    ];
    return true;
  } catch (e: any) {
    ElMessage.error(e.message);
    return false;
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
  m.pending.state = "done";
  if (!(await ask(msgs.value, { tool: m.pending.tool, args: m.pending.args }))) m.pending.state = "waiting";
}
function cancel(m: Msg) {
  if (m.pending) m.pending.state = "cancelled";
}
function onKey(e: KeyboardEvent) {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
}

const nodeTag = computed(() => {
  if (!node.value.connected) return { type: "info" as const, text: "未连接执行节点" };
  if (!node.value.ready) return { type: "warning" as const, text: `${node.value.hostname}：CATIA 服务未就绪` };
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
const stepTitle = (s: Step) => `${byName.value[s.tool]?.title ?? s.tool}${s.confirmed ? "（已确认）" : ""}`;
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
      <el-button @click="refreshStatus">刷新状态</el-button>
      <el-button :disabled="!msgs.length" @click="msgs = []">清空对话</el-button>
    </PageHeader>

    <div class="layout">
      <el-card class="chat" shadow="never">
        <div v-if="catiaText" class="catia-line muted">{{ catiaText }}</div>
        <div ref="list" class="msgs">
          <div v-if="!msgs.length" class="empty">
            <p class="muted">可以这样说：</p>
            <button v-for="e in EXAMPLES" :key="e" class="example" @click="input = e">{{ e }}</button>
          </div>
          <div v-for="(m, i) in msgs" :key="i" :class="['msg', `r-${m.role}`]">
            <div v-if="m.content" class="bubble">{{ m.content }}</div>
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
            <div v-if="m.pending" :class="['plan', m.pending.state]">
              <div class="plan-head">
                <span class="plan-badge">{{ m.pending.state === "waiting" ? "待确认" : m.pending.state === "done" ? "已执行" : "已取消" }}</span>
                <b>{{ byName[m.pending.tool]?.title ?? m.pending.title ?? m.pending.tool }}</b>
                <span class="muted">{{ groupLabel[m.pending.group || ""] ?? m.pending.group }} · {{ m.pending.tool }}</span>
              </div>
              <dl class="args">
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
          <div v-if="busy" class="msg r-assistant"><div class="bubble muted">正在处理…</div></div>
        </div>
        <div class="composer">
          <el-input
            v-model="input"
            type="textarea"
            :autosize="{ minRows: 2, maxRows: 6 }"
            :placeholder="waiting ? '有待确认的操作；直接输入新的要求会取消它' : '输入要求，Enter 发送，Shift+Enter 换行'"
            @keydown="onKey"
          />
          <el-button type="primary" :loading="busy" class="send" @click="send">发送</el-button>
        </div>
      </el-card>

      <el-card class="tools" shadow="never">
        <div class="tools-head">
          <b>可用的 CATIA 工具</b>
          <span :class="['count', { over: selected.length > limit }]">{{ selected.length }} / {{ limit }}</span>
        </div>
        <template v-if="groups.length">
          <div class="presets">
            <button v-for="p in presets" :key="p.key" :class="['chip', { on: preset === p.key }]" @click="applyPreset(p.key)">{{ p.label }}</button>
            <span v-if="preset === 'custom'" class="chip on">自定义</span>
          </div>
          <p class="muted hint">
            模型一次只看前 {{ limit }} 个工具。<span class="lock">需确认</span> 的工具会修改模型（当前选中 {{ writeCount }} 个）。
          </p>
          <el-collapse class="group-list">
            <el-collapse-item v-for="g in groups" :key="g.group" :name="g.group">
              <template #title>
                <span class="g-title">{{ g.label }}</span>
                <span class="muted g-count">{{ g.tools.filter((t) => selected.includes(t.name)).length }} / {{ g.tools.length }}</span>
              </template>
              <div v-for="t in g.tools" :key="t.name" class="tool-row">
                <el-checkbox :model-value="selected.includes(t.name)" @change="(v: any) => toggle(t.name, !!v)">
                  <span class="t-name">{{ byName[t.name]?.title ?? t.title }}</span>
                  <span v-if="t.confirm" class="lock">需确认</span>
                </el-checkbox>
                <div class="muted t-desc">{{ t.description }}</div>
              </div>
            </el-collapse-item>
          </el-collapse>
        </template>
        <el-empty v-else :image-size="64" description="未连接执行节点：只能查询知识库。请在设计师电脑上启动 Bridge 并打开 CATIA。" />
      </el-card>
    </div>
  </div>
</template>

<style scoped>
.layout { display: grid; grid-template-columns: minmax(0, 1fr) 320px; gap: 16px; align-items: start; }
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
.r-assistant .bubble { background: var(--kbe-fill-2); border-bottom-left-radius: 5px; }
.steps { display: flex; flex-wrap: wrap; gap: 5px; }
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
.plan.cancelled .plan-badge { color: var(--kbe-text-3); }
.args { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 3px 12px; margin: 8px 0 0; font-size: 13px; }
.args dt { color: var(--kbe-text-2); }
.args dd { margin: 0; word-break: break-all; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12.5px; }
.plan-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 10px; }
.composer { display: flex; gap: 8px; align-items: stretch; }
.send { height: auto; }
.tools { position: sticky; top: 16px; }
.tools-head { display: flex; justify-content: space-between; align-items: baseline; }
.count { font-size: 12.5px; color: var(--kbe-text-2); font-variant-numeric: tabular-nums; }
.count.over { color: var(--kbe-red); font-weight: 600; }
.presets { display: flex; flex-wrap: wrap; gap: 6px; margin: 10px 0 6px; }
.chip { border: 1px solid var(--kbe-sep); background: var(--kbe-surface); color: var(--kbe-text); border-radius: 980px; padding: 4px 11px; font-size: 12.5px; cursor: pointer; }
.chip.on { background: var(--kbe-accent); border-color: var(--kbe-accent); color: #fff; }
.hint { font-size: 12px; line-height: 1.5; margin: 4px 0 6px; }
.lock { font-size: 11px; color: var(--kbe-orange); border: 1px solid currentColor; border-radius: 4px; padding: 0 4px; margin-left: 6px; }
.group-list { border: none; max-height: calc(100vh - 360px); overflow-y: auto; }
.g-title { font-weight: 600; }
.g-count { font-size: 12px; margin-left: 8px; }
.tool-row { padding: 2px 0 6px; }
.t-name { font-size: 13px; }
.t-desc { font-size: 11.5px; line-height: 1.4; padding-left: 24px; }
@media (max-width: 960px) {
  .layout { grid-template-columns: minmax(0, 1fr); }
  .tools { position: static; }
  .group-list { max-height: none; }
  .msg { max-width: 100%; }
  .msgs { max-height: none; min-height: 240px; }
}
</style>
