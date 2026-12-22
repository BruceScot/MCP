<script setup lang="ts">
import PageHeader from "../components/PageHeader.vue";
import { allows } from "../session";
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import CodeEditor from "../components/CodeEditor.vue";
import TaskChat from "../components/TaskChat.vue";
import SpecView from "../components/SpecView.vue";
import TestSpecView from "../components/TestSpecView.vue";
import { KINDS, kindRank } from "../kinds";
import { api, assertionText, authHeaders, editorLanguage, fmtTime, langLabel, languageStack, post, stackLabel, STAGES } from "../api";

const TERMINAL = new Set(["done", "cancelled", "failed", "needs_human", "waiting_human"]);
const route = useRoute();
const id = route.params.id as string;
const task = ref<any>(null);
const trace = ref<any[]>([]);
const tab = ref("spec");
const version = ref<number | null>(null);
const diff = ref(false);
const admin = computed(() => allows("admin")); // only admins see code and the knowledge base, and do the code review
const manualOpen = ref(false); // manual acceptance checks: collapsed (often long)
const editCode = ref<string | null>(null);
const specText = ref<string | null>(null);
const specBefore = ref<string | null>(null); // set while a revision from the discussion is shown as a diff
const rejecting = ref(false);
const comment = ref("");
// where a rejected code review goes back to (server: actions.reject)
const REJECT_TARGETS = [
  { value: "code", label: "修改代码", hint: "代码不对：按意见修改代码，再按意见重新设计测试并运行" },
  { value: "test", label: "重新设计测试", hint: "代码没问题，测试有遗漏或写错：代码不变，按意见重新设计测试并运行" },
  { value: "spec", label: "修改规格", hint: "需求理解错了：按意见重新整理规格，之后重新生成方案、代码和测试" },
];
const rejectTarget = ref("code");
const respecing = ref(false); // "修改规格" from any stage the task stopped in (server: actions.revise_spec)
const canRespec = computed(() => task.value && !["running", "queued", "done"].includes(task.value.status));
// where the task stands in the queue for the designer's CATIA (server: NodeConnection.task_queue)
const queueText = computed(() => {
  const q = task.value?.catia_queue;
  if (!q) return "";
  if (q.state === "running") return `正在使用 CATIA（${fmtTime(q.since)} 开始）`;
  return `排队等待 CATIA：前面还有 ${q.ahead} 个${q.holder ? `，正在${q.holder.label}` : ""}`;
});
function openReject() {
  // stopped because the checks could not run: the test is the usual suspect
  rejectTarget.value = task.value?.context?.blocker?.category === "verification" ? "test" : "code";
  rejecting.value = true;
}
const traceDetail = ref<any>(null);
const fullSource = ref<string | null>(null);
const specMode = ref<"read" | "json">("read");
const testMode = ref<"read" | "json">("read");
// what looking at the test model said about failed assertions (server: workflow/investigate.py)
const INVESTIGATION: Record<string, string> = { code: "代码没有做到规格要求，交给修复", test: "代码符合规格，是断言写错了，重新设计测试", unsure: "无法判断，按断言结果交给修复" };

async function load() {
  try {
    task.value = await api(`/api/tasks/${id}`);
    trace.value = await api(`/api/tasks/${id}/trace`);
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
let timer = 0;
onMounted(() => {
  load();
  timer = window.setInterval(() => { if (!task.value || !TERMINAL.has(task.value.status)) load(); }, 2000);
});
const now = ref(Date.now());
const clock = window.setInterval(() => (now.value = Date.now()), 1000);
onBeforeUnmount(() => { clearInterval(timer); clearInterval(clock); });

const ctx = computed(() => task.value?.context ?? {});
const lang = computed(() => task.value?.requirement?.language ?? "catscript");
const versions = computed<any[]>(() => task.value?.code_versions ?? []);
const cv = computed(() => versions.value.find((v) => v.version === version.value) ?? versions.value[versions.value.length - 1]);
const prev = computed(() => (cv.value ? versions.value.find((v) => v.version === cv.value.version - 1) : undefined));
const current = computed(() => Math.max(0, STAGES.findIndex((s) => s.key === task.value?.stage)));
// what the running stage is doing right now (model call, knowledge search, node), with how long it has taken
const activity = computed(() => {
  const a = task.value?.status === "running" ? task.value.activity : null;
  if (!a) return "";
  const secs = Math.max(0, Math.round((now.value - new Date(a.since).getTime()) / 1000));
  return secs >= 3 ? `${a.text} · ${secs} 秒` : a.text;
});
// the state of a stage that is not running, after the stage name (the running one shows its activity there)
const stepNote = computed(() => {
  const st = task.value?.status;
  return ({ queued: "排队中", waiting_human: "待人工处理", needs_human: "需人工处理", failed: "失败", waiting_node: "等待执行节点" } as Record<string, string>)[st] ?? "";
});
// stopped, or waiting for spec confirmation / code review: the designer can discuss it with the model
// the discussion can drive the whole pipeline (every operation is confirmed with a button): open whenever it waits
const canDiscuss = computed(() => ["needs_human", "failed", "cancelled", "waiting_node", "waiting_human"].includes(task.value?.status));
// at review after a verification problem, retry designs the test again
const redoTest = computed(() => task.value?.status === "waiting_human" && ctx.value.blocker?.category === "verification");
const acceptanceText = (n: number) => ctx.value.spec?.acceptance?.[n - 1] ?? `验收标准 ${n}`;
const canEditSpec = computed(() => task.value?.stage === "spec_review" && task.value?.status === "waiting_human");
const manualCriteria = computed<number[]>(() => (ctx.value.test_spec?.manual_checks ?? []).flatMap((m: any) => m.criteria ?? []));
// the reading view follows unconfirmed JSON edits while they parse
const specShown = computed(() => {
  if (specText.value === null) return ctx.value.spec;
  try { return JSON.parse(specText.value); } catch { return ctx.value.spec; }
});
const lastRun = computed(() => task.value?.test_runs?.[task.value.test_runs.length - 1]);
// semi-automatic / manual tests (C# / VB.NET on CATIA): the platform builds the test model, the designer operates
const TEST_MODES: Record<string, string> = { auto: "自动", semi: "半自动", manual: "手动" };
const modeSupported = computed(() => ["csharp", "vbnet"].includes(lang.value));
const runMode = computed(() => (modeSupported.value ? ctx.value.test_mode : null) || "auto");
const APPROACH_MODES: Record<string, string> = { auto: "自动", manual: "手动" };
const approachSupported = computed(() => languageStack(lang.value) === "catia" && lang.value !== "mcppy");
const approachMode = computed(() => ctx.value.approach_mode || "auto");
const approachModeLocked = computed(
  () => ["running", "queued", "done"].includes(task.value?.status) || !["spec", "spec_review", "approach"].includes(task.value?.stage),
);
const pendingVerdict = computed(() => (task.value?.stage === "execute" && task.value?.status === "waiting_human" ? ctx.value.pending_verdict : null));
const verdictNote = ref("");
// selection (选型): the model's options, waiting for the designer's choice or answer
const approach = computed(() => (task.value?.stage === "approach" && task.value?.status === "waiting_human" ? ctx.value.approach : null));
const approachKey = ref("");
const approachNote = ref("");
const approachReply = ref("");
// questions name the options they are about (older tasks: plain strings, about all options)
const qText = (q: any) => (typeof q === "string" ? q : q.text);
const qKeys = (q: any, a: any) => (typeof q === "string" || !q.options?.length ? a.options.map((o: any) => o.key) : q.options);
const qAbout = (q: any, a: any) => { const k = qKeys(q, a); return k.length === a.options.length && k.length > 1 ? "选哪条方案" : `方案 ${k.join("、")}`; };
const qFor = (key: string, a: any) => (a.questions ?? []).filter((q: any) => qKeys(q, a).length === 1 && qKeys(q, a)[0] === key);
// the chosen option (选型结论), shown under the steps and in the 技术方案 tab
const chosen = computed<any>(() => {
  const c = ctx.value.approach_choice;
  const o = (ctx.value.approach?.options ?? []).find((x: any) => x.key === c?.key);
  return o ? { ...o, note: c.note ?? "", by: c.by ? `${c.by} 选定` : c.auto ? "平台按推荐自动选定" : c.skipped ? "跳过选型，按推荐" : "" } : null;
});
watch(approach, (a) => { if (a && !a.options.some((o: any) => o.key === approachKey.value)) approachKey.value = a.recommended; }, { immediate: true });
async function chooseApproach() {
  const o = approach.value?.options.find((x: any) => x.key === approachKey.value);
  let confirm = false;
  if (o?.infeasible) {  // judged infeasible by an earlier code review: each attempt costs a whole repair round
    try {
      await ElMessageBox.confirm(`代码复查曾判定方案 ${o.key} 不可行：${o.infeasible}\n\n仍然选择它？`, "方案可能不可行", { type: "warning", confirmButtonText: "仍然选择" });
    } catch { return; }
    confirm = true;
  }
  await act("approach/choose", { key: approachKey.value, note: approachNote.value, confirm });
  approachNote.value = "";
}
async function discussApproach() {
  if (!approachReply.value.trim()) return;
  await act("approach/discuss", { message: approachReply.value });
  approachReply.value = "";
}
const verdictRun = computed(() => (pendingVerdict.value ? lastRun.value : null));
const verdictFailed = computed(() => (verdictRun.value?.assertions ?? []).filter((r: any) => !r.ok));
const manualOpsOpen = ref<string[]>([]);
const manualOpsText = ref<string | null>(null);
watch(approach, (a) => { if (a) manualOpsOpen.value = ["m"]; }, { immediate: true });
async function saveManualOps() {
  await act("manual-ops", { text: manualOpsText.value ?? "" });
  manualOpsText.value = null;
}
async function setApproachMode(mode: string) {
  await act("approach-mode", { mode });
}
async function setTestMode(mode: string) {
  await act("test-mode", { mode });
}
async function giveVerdict(ok: boolean, retry = false) {
  if (!ok && !retry && !verdictNote.value.trim()) {
    ElMessage.warning("请写明哪里不符合需求：修复代码时要用到");
    return;
  }
  await act("verdict", { ok, retry, comment: verdictNote.value });
  verdictNote.value = "";
}
const alertType = computed(() => (["failed", "needs_human"].includes(task.value?.status) ? "error" : task.value?.status === "done" ? "success" : task.value?.status === "waiting_human" ? "warning" : "info"));
const repairNote = computed(() => {
  if (!cv.value?.notes || cv.value.source !== "repair") return null;
  try { return JSON.parse(cv.value.notes); } catch { return null; }
});
const reviewNote = computed(() => {
  try { return JSON.parse(cv.value?.notes || "{}").review || null; } catch { return null; }
});
const sourceName = (s: string) => ({ generate: "生成", repair: "修复", human: "人工" } as Record<string, string>)[s] ?? s;
const json = (v: any) => JSON.stringify(v ?? {}, null, 2);

async function act(path: string, body: any = {}) {
  try {
    await post(`/api/tasks/${id}/${path}`, body);
    ElMessage.success("已提交");
    rejecting.value = false;
    respecing.value = false;
    comment.value = "";
    specText.value = null;
    specBefore.value = null;
    specVersion.value = null;
    load();
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
async function stop() {
  const running = languageStack(lang.value) === "teamcenter" ? "Teamcenter 中已经开始运行的程序" : "CATIA 中已经开始运行的宏";
  const note = task.value.stage === "execute" ? `${running}不会被中断。` : "";
  try {
    await ElMessageBox.confirm(`停止正在运行的 ${task.value.stage} 阶段？${note}停止后可以点“重试”从这个阶段重新开始。`, "停止任务", { type: "warning" });
  } catch {
    return;
  }
  act("cancel");
}
async function approve() {
  if (task.value.stage === "spec_review" && specText.value !== null) {
    try { return act("approve", { spec: JSON.parse(specText.value), spec_source: "edit" }); } catch { return ElMessage.error("规格 JSON 格式错误"); }
  }
  if (task.value.stage === "spec_review" && unappliedReplies.value) {
    // task 15: the answers in the discussion never reached the spec
    try {
      await ElMessageBox.confirm(
        `规格讨论中有 ${unappliedReplies.value} 条您的回复还没有写进规格。要让它们生效，请在讨论区点“生成结论”→“修订规格”，核对修订版后再确认。`,
        "规格还没有按讨论修改", { confirmButtonText: "忽略讨论，直接确认", cancelButtonText: "先去修订", type: "warning", distinguishCancelAndClose: true },
      );
    } catch {
      return;
    }
    return act("approve", { ignore_discussion: true });
  }
  return act("approve");
}
// spec versions (context.spec_versions): the latest is the current spec; an older one is shown read-only
const SPEC_SOURCES: Record<string, string> = {
  generate: "模型生成", regenerate: "按意见重新生成", edit: "设计师修改", revise: "按讨论修订", skip: "跳过规格阶段", earlier: "之前的规格",
};
const specVersions = computed<any[]>(() => ctx.value.spec_versions ?? []);
const specVersion = ref<number | null>(null);
const oldSpec = computed(() => {
  const n = specVersions.value.length;
  if (specVersion.value === null || !n || specVersion.value === specVersions.value[n - 1].version) return null;
  return specVersions.value.find((v) => v.version === specVersion.value) ?? null;
});
const specVersionLabel = (v: any) =>
  `v${v.version} · ${SPEC_SOURCES[v.source] ?? v.source}${v.by ? ` · ${v.by}` : ""}${v.created_at ? ` · ${fmtTime(v.created_at)}` : ""}`;
const unappliedReplies = computed(() => {
  const vs = specVersions.value;
  const since = vs.length ? vs[vs.length - 1].created_at ?? "" : "";
  return (ctx.value.task_chat ?? []).filter((m: any) => m.stage === "spec_review" && m.role === "user" && (m.at ?? "") >= since).length;
});
// The spec in the editor (with unsaved edits) for the discussion; throws on invalid JSON.
const editorSpec = () => (specText.value !== null ? JSON.parse(specText.value) : ctx.value.spec);
// The revision is already the current spec (a new version); show what it changed against the spec before it.
async function onRevised(spec: any) {
  specVersion.value = null;
  specBefore.value = specText.value ?? json(ctx.value.spec);
  specText.value = json(spec);
  tab.value = "spec";
  specMode.value = "json";
  await load();
}
// spec discussions of older tasks were kept apart (spec_chat)
const chatHistory = computed(() => [...(ctx.value.spec_chat ?? []).map((m: any) => ({ ...m, stage: "spec_review" })), ...(ctx.value.task_chat ?? [])]);
function discardRevision() {
  specText.value = specBefore.value === json(ctx.value.spec) ? null : specBefore.value;
  specBefore.value = null;
}
async function submitCode() {
  try {
    await post(`/api/tasks/${id}/code`, { code: editCode.value, note: "人工修改", language: lang.value });
    editCode.value = null;
    ElMessage.success("已提交新版本，重新检查");
    load();
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
const SKIPPABLE = ["waiting_human", "waiting_node", "needs_human", "failed", "cancelled"];
const canSkip = computed(() => SKIPPABLE.includes(task.value?.status) && task.value?.stage !== "done" && (task.value?.stage !== "review" || admin.value));
const SKIP_NOTE: Record<string, string> = {
  spec: "用需求原文作为规格（没有验收标准）。",
  plan: "不做技术方案，直接生成代码。",
  generate: "使用已有的最新代码。",
  check: "不管检查结果，直接设计测试。",
  repair: "不再修复，用当前代码继续。",
  testspec: "改用最简测试：在新建的测试模型上运行一次，只检查能正常运行。",
  execute: "不在目标系统中验证，直接进入评审。",
  review: "不评审，直接发布。",
  publish: "不发布，直接结束任务。",
};
// knowledge this task retrieved, grouped by kind in priority order (the order it goes into a prompt)
const knowledgeUsed = computed(() => {
  const all = Object.values<any>(ctx.value.knowledge_used ?? ctx.value.recipes_used ?? {});
  return KINDS.map((k) => ({ ...k, items: all.filter((d) => (d.kind ?? "recipe") === k.value) }))
    .filter((g) => g.items.length)
    .sort((a, b) => kindRank(a.value) - kindRank(b.value));
});
const knowledgeCount = computed(() => knowledgeUsed.value.reduce((n, g) => n + g.items.length, 0));
const knowledgeTitle = (d: any) => String(d.title ?? "").replace(/^配方：/, "");
const stageTitle = (k: string) => STAGES.find((s) => s.key === k)?.title ?? k;
async function skip() {
  const stage = task.value.stage;
  let reason = "";
  try {
    const r = await ElMessageBox.prompt(`跳过“${stageTitle(stage)}”：${SKIP_NOTE[stage] ?? ""}可以填写原因（记入审批记录）。`, "跳过此阶段", {
      type: "warning", inputPlaceholder: "原因（可选）", confirmButtonText: "跳过", cancelButtonText: "取消",
    });
    reason = r.value ?? "";
  } catch {
    return;
  }
  act("skip", { reason });
}
async function restart() {
  try {
    await ElMessageBox.confirm("从“需求规格”开始重新运行整个流水线？当前的规格、方案、测试设计会清空；已有的代码版本和测试记录保留为历史。", "重新开始", { type: "warning", confirmButtonText: "重新开始" });
  } catch {
    return;
  }
  act("restart");
}
const DECISION: Record<string, string> = { approve: "通过", reject: "驳回", skip: "跳过", restart: "重新开始", respec: "修改规格", optimize: "优化工具", cancel_optimize: "取消优化" };
// optimising a published tool: back to repair with the request; publishing it again makes the next version
const releases = computed<any[]>(() => task.value?.releases ?? []);
const optimizing = computed<any>(() => ctx.value.optimizing);
const currentRelease = computed(() => releases.value.find((r) => r.current));
async function optimize() {
  let request = "";
  try {
    const r = await ElMessageBox.prompt(
      `写下要优化的内容。流水线回到“自动修复”按要求修改代码，再检查、重新设计测试、运行验证和评审；评审通过后发布为 v${Math.max(0, ...releases.value.map((x) => x.version)) + 1}。优化期间用户仍使用当前版本；不满意可以“取消优化”。`,
      "优化工具",
      { inputType: "textarea", inputPlaceholder: "例如：结果对话框增加干涉位置列表；角度步长改为可输入", confirmButtonText: "开始优化", inputValidator: (v) => !!v?.trim() || "请填写优化内容" },
    );
    request = r.value ?? "";
  } catch {
    return;
  }
  act("optimize", { request });
}
async function cancelOptimize() {
  try {
    await ElMessageBox.confirm(
      `取消这次优化？优化中生成的代码版本和测试记录会被删除，任务回到已发布的 v${optimizing.value.release_version}。`,
      "取消优化",
      { type: "warning", confirmButtonText: "取消优化", cancelButtonText: "继续优化" },
    );
  } catch {
    return;
  }
  act("optimize/cancel");
}
async function showFull() { fullSource.value = (await api(`/api/tasks/${id}/code/${cv.value.version}/full`)).source; }
// manual run of a compiled version on the designer's CATIA, with its dialog (server: workflow/manual_run.py)
const canRun = computed(() => ["csharp", "vbnet"].includes(lang.value) && cv.value?.check?.compiled && cv.value?.check?.ok);
const running = ref(false);
const manualRuns = computed<any[]>(() => ctx.value.manual_runs ?? []);
const lastManual = computed(() => manualRuns.value[manualRuns.value.length - 1]);
async function runManually() {
  try {
    await ElMessageBox.confirm(
      `将在您的 CATIA 中运行第 ${cv.value.version} 版程序，作用于当前打开的文档。程序的对话框会出现在 CATIA 前面，请在那里填写或选择，运行结束后结果显示在这里。`,
      "手动运行",
      { type: "info", confirmButtonText: "运行" },
    );
  } catch {
    return;
  }
  running.value = true;
  try {
    const r = await post(`/api/tasks/${id}/run`, { version: cv.value.version });
    r.ok ? ElMessage.success("运行完成") : ElMessage.warning("运行结束，有错误");
    await load();
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    running.value = false;
  }
}
async function exportTask() {
  const r = await fetch(`/api/tasks/${id}/export`, { headers: authHeaders() });
  if (!r.ok) return ElMessage.error("导出失败");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(await r.blob());
  a.download = `kbe_task_${id}.json`;
  a.click();
  URL.revokeObjectURL(a.href);
}
async function showTrace(row: any) { traceDetail.value = await api(`/api/tasks/${id}/trace/${row.id}`); }
</script>

<template>
  <div v-if="task" class="page">
    <PageHeader :title="task.requirement.title" :subtitle="`需求 #${task.requirement.id} · 任务 #${task.id} · ${stackLabel(languageStack(lang))} · ${langLabel(lang)}`" />

    <el-card>
      <div class="bar">
        <div class="now">
          <span class="muted">当前阶段</span>
          <b>{{ task.status === "done" ? "已完成" : stageTitle(task.stage) }}</b>
          <span v-if="task.status === 'running'" class="activity"><span class="pulse" />{{ activity || "运行中" }}</span>
          <span v-else-if="stepNote" :class="['state', task.status]">{{ stepNote }}</span>
          <span class="mode">
            <span class="muted">选型方式</span>
            <el-select v-if="approachSupported" :model-value="approachMode" size="small" style="width: 96px" :disabled="approachModeLocked"
              title="自动：模型自己判断是否需要询问您；手动：模型列出核心模块和工具，由您选择后再继续（选型完成后不能再改）" @change="setApproachMode">
              <el-option v-for="(label, key) in APPROACH_MODES" :key="key" :value="key" :label="label" />
            </el-select>
            <b v-else>—</b>
          </span>
          <span class="mode">
            <span class="muted">测试方式</span>
            <el-select v-if="modeSupported" :model-value="runMode" size="small" style="width: 96px" :disabled="['running', 'queued', 'done'].includes(task.status)"
              title="半自动：平台建测试模型并启动程序，您在 CATIA 中操作，平台自动检查后由您给出结论；手动：只建模型和启动程序，由您判断" @change="setTestMode">
              <el-option v-for="(label, key) in TEST_MODES" :key="key" :value="key" :label="label" />
            </el-select>
            <b v-else>自动</b>
          </span>
        </div>
        <div class="actions">
          <template v-if="task.status === 'waiting_human' && (task.stage === 'spec_review' || (task.stage === 'review' && admin))">
            <el-button type="primary" @click="approve">{{ task.stage === "spec_review" ? "确认规格" : "评审通过并发布" }}</el-button>
            <el-button type="danger" plain @click="openReject">驳回</el-button>
          </template>
          <el-button v-if="['failed', 'needs_human', 'cancelled', 'waiting_node'].includes(task.status) || redoTest" @click="act('retry')">{{ redoTest ? "重新设计测试" : "重试" }}</el-button>
          <el-button v-if="canRespec && task.stage !== 'spec_review'" @click="comment = ''; respecing = true">修改规格</el-button>
          <el-button v-if="canSkip" @click="skip">跳过此阶段</el-button>
          <el-button v-if="task.status === 'done' && releases.length && !optimizing" type="primary" plain @click="optimize">优化工具</el-button>
          <el-button v-if="!['running', 'queued'].includes(task.status) && !optimizing" @click="restart">重新开始</el-button>
          <el-button v-if="!['done', 'cancelled', 'running'].includes(task.status)" @click="act('cancel')">取消</el-button>
          <el-button v-if="task.status === 'running'" type="danger" plain @click="stop">停止</el-button>
          <el-button :title="admin ? '下载任务的全部记录（JSON），用于分析卡住的原因' : '下载任务的全部记录（JSON，不含代码），发给管理员分析卡住的原因'" @click="exportTask">导出日志</el-button>
        </div>
      </div>
      <div v-if="releases.length" class="versions gap">
        <span class="muted">已发布：</span>
        <el-tag v-for="r in releases" :key="r.id" size="small" :type="r.current ? 'success' : 'info'" effect="plain" :title="r.notes">v{{ r.version }}{{ r.current ? "（当前）" : "" }}</el-tag>
        <router-link to="/releases" class="muted">工具库</router-link>
      </div>
      <el-alert v-if="optimizing" type="warning" :closable="false" show-icon class="gap">
        <template #title>正在优化已发布的 v{{ optimizing.release_version }}{{ optimizing.by ? `（${optimizing.by}）` : "" }}：{{ optimizing.request }}</template>
        <div class="opt">
          <span>评审通过后发布为新版本；在此之前用户仍使用 v{{ currentRelease?.version ?? optimizing.release_version }}。</span>
          <el-tooltip :disabled="task.status !== 'running'" content="请先点“停止”" placement="top">
            <el-button size="small" type="danger" plain :disabled="task.status === 'running'" @click="cancelOptimize">取消优化</el-button>
          </el-tooltip>
        </div>
      </el-alert>
      <div class="steps">
        <el-steps :active="task.status === 'done' ? STAGES.length : current" process-status="process" finish-status="success" align-center style="min-width: 900px">
          <el-step v-for="s in STAGES" :key="s.key" :title="s.title" />
        </el-steps>
      </div>
      <div v-if="chosen && !approach" class="chosen gap">
        <span class="muted">选型：</span><b>{{ chosen.key }}. {{ chosen.title }}</b>
        <el-tag v-for="m in chosen.modules ?? []" :key="m" size="small" type="info">{{ m }}</el-tag>
        <code v-for="x in chosen.tools ?? []" :key="x">{{ x }}</code>
        <el-button link type="primary" size="small" @click="tab = 'approach'">详情</el-button>
      </div>
      <el-collapse v-if="ctx.manual_ops" v-model="manualOpsOpen" class="gap manual-ops">
        <el-collapse-item name="m">
          <template #title>
            <b>手动操作参考</b>
            <span class="muted manual-ops-by">{{ ctx.manual_ops.by ? `${ctx.manual_ops.by} 修改过` : "模型知识，未验证；选型、方案、代码都会参考" }}</span>
          </template>
          <template v-if="manualOpsText === null">
            <div class="manual-ops-text">{{ ctx.manual_ops.text.replace(/\*\*/g, "") || "（空）" }}</div>
            <el-button size="small" :disabled="['running', 'queued'].includes(task.status)" title="改正其中不对的操作；停在选型时会按修改后的内容重新选型"
              @click="manualOpsText = ctx.manual_ops.text">修改</el-button>
          </template>
          <template v-else>
            <el-input v-model="manualOpsText" type="textarea" :autosize="{ minRows: 6, maxRows: 20 }" maxlength="6000" />
            <div class="approach-reply">
              <el-button @click="manualOpsText = null">取消</el-button>
              <el-button type="primary" @click="saveManualOps">保存</el-button>
            </div>
          </template>
        </el-collapse-item>
      </el-collapse>
      <el-collapse v-if="knowledgeCount && admin" class="gap knowledge-used">
        <el-collapse-item name="k">
          <template #title>
            <span class="muted">命中的知识 {{ knowledgeCount }} 条：</span>
            <span v-for="g in knowledgeUsed" :key="g.value" class="kgroup-sum">{{ g.label }} {{ g.items.length }}</span>
          </template>
          <div class="kgroup-hint muted">按知识库优先级排列（也是放进 Prompt 的顺序）；数字是知识库中累计引用它的任务数，鼠标移上去看用于哪些阶段</div>
          <div v-for="g in knowledgeUsed" :key="g.value" class="kgroup">
            <span class="kgroup-label">{{ g.label }}</span>
            <span class="kgroup-items">
              <el-tooltip v-for="d in g.items" :key="d.doc_id" :content="`用于：${d.stages.map(stageTitle).join('、')}；知识库累计被 ${d.ref_count ?? 1} 个任务引用`">
                <router-link :to="`/kb?doc=${d.doc_id}`"><el-tag size="small" :type="g.value === 'recipe' ? 'success' : 'info'">{{ knowledgeTitle(d) }} · {{ d.ref_count ?? 1 }}</el-tag></router-link>
              </el-tooltip>
            </span>
          </div>
        </el-collapse-item>
      </el-collapse>
      <el-alert v-if="task.message" :title="task.message" :type="alertType" show-icon :closable="false" class="gap">
        <template v-if="ctx.blocker?.requests?.length">
          查看能力需求：<router-link v-for="rid in ctx.blocker.requests" :key="rid" :to="`/capabilities?id=${rid}`" style="margin-right: 8px">#{{ rid }}</router-link>
        </template>
      </el-alert>
      <el-alert v-if="task.stage === 'execute' && ['running', 'queued'].includes(task.status) && runMode !== 'auto'" type="warning" show-icon :closable="false" class="gap"
        :title="`${TEST_MODES[runMode]}测试：程序会在您的 CATIA 中启动`">
        平台先新建测试模型，再以交互方式启动程序：对话框已按测试输入预填，请在 CATIA 中操作（需要时点“选择…”点选测试模型中的对象），完成后关闭程序，再回到本页给出结论。
      </el-alert>
      <el-card v-if="approach" shadow="never" class="gap approach">
        <div class="verdict-head">
          <b>选型：请选择{{ approachMode === 'manual' ? '核心模块和工具' : '实现路线' }}</b>
          <span class="muted">{{ approach.reason }}</span>
        </div>
        <el-radio-group v-model="approachKey" class="approach-options">
          <el-radio v-for="o in approach.options" :key="o.key" :value="o.key" border class="approach-option">
            <div class="approach-title"><b>{{ o.key }}. {{ o.title }}</b><el-tag v-if="o.key === approach.recommended" size="small" type="success">推荐</el-tag><el-tag v-if="o.infeasible" size="small" type="danger">复查认为不可行</el-tag></div>
            <div v-if="o.infeasible" class="approach-body bad">不可行的原因：{{ o.infeasible }}</div>
            <div class="approach-body">{{ o.how }}</div>
            <div v-if="o.modules?.length" class="approach-body">模块：<el-tag v-for="m in o.modules" :key="m" size="small" type="info" class="approach-module">{{ m }}</el-tag></div>
            <div v-if="o.tools?.length" class="approach-body">使用：<code v-for="x in o.tools" :key="x">{{ x }}</code></div>
            <div v-if="o.pros || o.cons" class="approach-body"><span v-if="o.pros" class="ok">优点：{{ o.pros }}</span> <span v-if="o.cons" class="bad">缺点：{{ o.cons }}</span></div>
            <div v-if="o.risks?.length" class="approach-body bad">需要确认：{{ o.risks.join("；") }}</div>
            <div v-if="qFor(o.key, approach).length" class="approach-body warn-q">选这条要先回答：{{ qFor(o.key, approach).map(qText).join("；") }}</div>
          </el-radio>
        </el-radio-group>
        <div v-if="approach.test_how" class="approach-body">测试做法：{{ approach.test_how }}</div>
        <div v-if="approach.questions?.length" class="approach-questions">
          <b>请回答：</b>
          <ol><li v-for="(q, i) in approach.questions" :key="i"><el-tag size="small" effect="plain" class="q-about">{{ qAbout(q, approach) }}</el-tag>{{ qText(q) }}</li></ol>
        </div>
        <div class="approach-reply">
          <el-input v-model="approachReply" type="textarea" :rows="2" maxlength="4000" placeholder="回答上面的问题，或追问 / 提出要求：平台会据此修订选项" />
          <el-button :disabled="!approachReply.trim()" @click="discussApproach">发送</el-button>
        </div>
        <div class="approach-reply">
          <el-input v-model="approachNote" maxlength="4000" placeholder="选定时的补充说明（可选）" />
          <el-button type="primary" @click="chooseApproach">按所选方案继续</el-button>
        </div>
      </el-card>
      <el-card v-if="pendingVerdict" shadow="never" class="gap verdict">
        <div class="verdict-head">
          <b>请给出测试结论</b>
          <span class="muted">{{ TEST_MODES[pendingVerdict.mode] }}测试 · 第 {{ pendingVerdict.version }} 版 · 测试模型仍在 CATIA 中打开，给出结论后关闭</span>
        </div>
        <div v-if="verdictRun" class="verdict-facts">
          <span>程序：<b :class="verdictRun.macro?.ok === false ? 'bad' : 'ok'">{{ verdictRun.macro?.ok === false ? "运行出错" : "正常结束" }}</b></span>
          <span v-if="verdictRun.assertions?.length">自动检查：<b :class="verdictFailed.length ? 'bad' : 'ok'">{{ verdictRun.assertions.length - verdictFailed.length }}/{{ verdictRun.assertions.length }} 通过</b></span>
          <span v-else>自动检查：无（手动测试）</span>
        </div>
        <ul v-if="verdictFailed.length" class="verdict-failed">
          <li v-for="(r, i) in verdictFailed" :key="i">{{ r.error ? "（检查写法有误，不算代码问题）" : "" }}{{ r.assertion?.type }}：{{ r.detail }}</li>
        </ul>
        <el-input v-model="verdictNote" type="textarea" :rows="2" maxlength="4000" placeholder="说明（不通过时必填：哪里不符合需求、看到了什么；重试时可写原因）" />
        <div class="verdict-actions">
          <el-button type="success" @click="giveVerdict(true)">通过</el-button>
          <el-button type="danger" plain @click="giveVerdict(false)">不通过</el-button>
          <el-button title="关闭测试模型，用同一版代码重新运行一次测试（不算通过或不通过，不进入修复）" @click="giveVerdict(false, true)">重试</el-button>
        </div>
      </el-card>
      <el-alert v-if="queueText" :title="queueText" :type="task.catia_queue.state === 'running' ? 'success' : 'info'" show-icon :closable="false" class="gap" />
      <el-alert v-if="ctx.test_spec?.manual_checks?.length" type="warning" :closable="false" class="gap">
        <template #title>
          <span class="manual-head" @click="manualOpen = !manualOpen">
            {{ ctx.test_spec.manual_checks.length }} 条验收标准没有自动验证，评审时请人工核对
            <el-link type="primary" :underline="false" style="margin-left: 6px">{{ manualOpen ? "收起" : "展开" }}</el-link>
          </span>
        </template>
        <ul v-if="manualOpen" style="margin: 4px 0 0; padding-left: 18px">
          <li v-for="(m, i) in ctx.test_spec.manual_checks" :key="i">
            <span v-for="n in m.criteria" :key="n">{{ acceptanceText(n) }}；</span>{{ m.how }}<span v-if="m.reason" class="muted">（{{ m.reason }}）</span>
          </li>
        </ul>
      </el-alert>
      <div class="facts">
        <div><span>提交人</span><b>{{ task.requirement.created_by_name || "-" }}</b></div>
        <div><span>负责人</span><b>{{ task.owner_name || "-" }}</b></div>
        <div><span>代码版本</span><b>{{ versions.length ? `v${versions[versions.length - 1].version}` : "-" }}</b></div>
        <div><span>自动修复</span><b>{{ task.repair_round }} 轮</b></div>
        <div>
          <span>最近测试</span>
          <b v-if="lastRun && pendingVerdict">待设计师结论</b>
          <b v-else-if="lastRun" :class="lastRun.ok ? 'ok' : 'bad'">{{ lastRun.ok ? "通过" : "未通过" }}<small>{{ lastRun.node_name ? ` · ${lastRun.node_name}` : "" }}</small></b>
          <b v-else>未运行</b>
        </div>
        <div><span>创建</span><b>{{ fmtTime(task.created_at) }}</b></div>
        <div><span>更新</span><b>{{ fmtTime(task.updated_at) }}</b></div>
      </div>
    </el-card>

    <el-card class="chat-card">
      <TaskChat :key="id" :task-id="id" :history="chatHistory" :stage="task.stage" :guidance="ctx.user_guidance ?? []" :current-spec="editorSpec" :retest="redoTest"
        :journal="ctx.journal ?? []" :can-chat="canDiscuss" @revised="onRevised" @changed="load" />
    </el-card>

    <el-card>
      <el-tabs v-model="tab">
        <el-tab-pane label="需求规格" name="spec">
          <el-row :gutter="24">
            <el-col :xs="24" :lg="8">
              <h4>原始需求</h4>
              <p class="original">{{ task.requirement.description }}</p>
              <template v-if="ctx.rag_terms?.keywords?.length">
                <h4>检索关键词 <span class="muted note">大模型生成</span></h4>
                <el-tag v-for="k in ctx.rag_terms.keywords" :key="k" size="small" style="margin: 0 4px 4px 0">{{ k }}</el-tag>
              </template>
            </el-col>
            <el-col :xs="24" :lg="16">
              <div class="pane-head">
                <h4>结构化规格 <el-tag v-if="canEditSpec" type="warning" size="small">可编辑 JSON 后确认</el-tag></h4>
                <div class="spec-tools">
                  <el-select v-if="specVersions.length" :model-value="specVersion ?? specVersions[specVersions.length - 1].version" size="small" class="spec-version"
                    :disabled="specBefore !== null" @change="(v: number) => (specVersion = v)">
                    <el-option v-for="v in [...specVersions].reverse()" :key="v.version" :value="v.version"
                      :label="specVersionLabel(v) + (v.version === specVersions[specVersions.length - 1].version ? '（当前）' : '')" />
                  </el-select>
                  <el-radio-group v-if="ctx.spec" v-model="specMode" size="small">
                    <el-radio-button value="read">阅读</el-radio-button>
                    <el-radio-button value="json">{{ canEditSpec ? "编辑 JSON" : "JSON" }}</el-radio-button>
                  </el-radio-group>
                </div>
              </div>
              <el-alert v-if="oldSpec" type="info" :closable="false" style="margin-bottom: 8px"
                :title="`正在查看规格 v${oldSpec.version}（不是当前规格）${specMode === 'json' ? '：左为该版本，右为当前规格' : ''}`">
                <el-button size="small" style="margin-top: 6px" @click="specVersion = null">回到当前规格</el-button>
              </el-alert>
              <el-alert v-if="specBefore !== null" type="success" :closable="false" style="margin-bottom: 8px" :title="`已按讨论修订，并保存为规格 v${specVersions.length}（左：修订前，右：修订后）`">
                <div style="display: flex; gap: 8px; flex-wrap: wrap; margin-top: 6px">
                  <el-button size="small" type="primary" @click="specBefore = null">看完了，继续编辑</el-button>
                  <el-button size="small" @click="discardRevision">撤销修订</el-button>
                  <span class="muted" style="font-size: 12px; align-self: center">撤销后编辑器回到修订前的内容，确认规格时另存为新版本</span>
                </div>
              </el-alert>
              <el-empty v-if="!ctx.spec" description="规格生成中" />
              <template v-else-if="oldSpec">
                <SpecView v-if="specMode === 'read'" :spec="oldSpec.spec" :manual="[]" />
                <CodeEditor v-else :model-value="json(ctx.spec)" :original="json(oldSpec.spec)" language="json" :height="460" />
              </template>
              <template v-else-if="specMode === 'read' && specBefore === null">
                <el-alert v-if="specText !== null" type="info" :closable="false" style="margin-bottom: 8px" title="JSON 中有未确认的修改，阅读视图显示的是修改后的内容" />
                <SpecView :spec="specShown" :manual="manualCriteria" />
              </template>
              <CodeEditor v-else-if="specBefore !== null" :model-value="specText ?? ''" :original="specBefore" language="json" :height="460" />
              <CodeEditor v-else :model-value="specText ?? json(ctx.spec)" language="json" :read-only="!canEditSpec" :height="460" @update:model-value="specText = $event" />
            </el-col>
          </el-row>
        </el-tab-pane>

        <el-tab-pane label="选型" name="approach">
          <div v-if="ctx.approach?.options?.length" class="plan">
            <p v-if="chosen"><span class="muted">选定：</span><b>{{ chosen.key }}. {{ chosen.title }}</b><span v-if="chosen.by" class="muted">（{{ chosen.by }}）</span></p>
            <p v-else class="muted">还没有选定，请在上方选型卡片中选择</p>
            <div v-if="chosen?.note" class="approach-body">设计师补充：{{ chosen.note }}</div>
            <h5>候选方案</h5>
            <div v-for="o in ctx.approach.options" :key="o.key" class="approach-option-view" :class="{ picked: chosen?.key === o.key }">
              <div class="approach-title">
                <b>{{ o.key }}. {{ o.title }}</b>
                <el-tag v-if="chosen?.key === o.key" size="small">已选</el-tag>
                <el-tag v-if="o.key === ctx.approach.recommended" size="small" type="success">推荐</el-tag>
              </div>
              <div class="approach-body">{{ o.how }}</div>
              <div v-if="o.modules?.length" class="approach-body">模块：<el-tag v-for="m in o.modules" :key="m" size="small" type="info" class="approach-module">{{ m }}</el-tag></div>
              <div v-if="o.tools?.length" class="approach-body">使用：<code v-for="x in o.tools" :key="x">{{ x }}</code></div>
              <div v-if="o.pros || o.cons" class="approach-body"><span v-if="o.pros" class="ok">优点：{{ o.pros }}</span> <span v-if="o.cons" class="bad">缺点：{{ o.cons }}</span></div>
              <div v-if="o.risks?.length" class="approach-body bad">需要确认：{{ o.risks.join("；") }}</div>
              <div v-if="qFor(o.key, ctx.approach).length" class="approach-body warn-q">提出的问题：{{ qFor(o.key, ctx.approach).map(qText).join("；") }}</div>
            </div>
            <div v-if="ctx.approach.test_how" class="approach-body">测试做法：{{ ctx.approach.test_how }}</div>
            <template v-if="ctx.manual_ops?.text">
              <h5>手动操作参考 <span class="muted manual-ops-by">{{ ctx.manual_ops.by ? `${ctx.manual_ops.by} 修改过` : "模型知识，未验证" }}</span></h5>
              <div class="manual-ops-text">{{ ctx.manual_ops.text.replace(/\*\*/g, "") }}</div>
            </template>
          </div>
          <el-empty v-else :description="chosen ? '跳过了选型' : '还没有选型'" />
        </el-tab-pane>

        <el-tab-pane label="技术方案" name="plan">
          <p v-if="chosen" class="muted plan-basis">按选型 <b>{{ chosen.key }}. {{ chosen.title }}</b> 实现 <el-button link type="primary" size="small" @click="tab = 'approach'">查看选型</el-button></p>
          <div v-if="ctx.plan" class="plan">
            <h5>实现步骤</h5>
            <p>{{ ctx.plan.approach }}</p>
            <ol>
              <li v-for="st in ctx.plan.steps" :key="st.id">
                {{ st.description }}
                <div v-if="st.apis?.length || st.helpers?.length" class="chips">
                  <code v-for="a in st.apis" :key="a">{{ a }}</code><code v-for="h in st.helpers" :key="h" class="helper">{{ h }}</code>
                </div>
              </li>
            </ol>
            <template v-if="ctx.plan.risks?.length">
              <h5>风险</h5>
              <ul><li v-for="(r, i) in ctx.plan.risks" :key="i">{{ r }}</li></ul>
            </template>
          </div>
          <el-empty v-else description="还没有技术方案" />
        </el-tab-pane>

        <el-tab-pane :label="`代码（${versions.length}）`" name="code">
          <template v-if="cv">
            <div class="toolbar" style="justify-content: flex-start; margin-bottom: 8px">
              <el-select :model-value="cv.version" style="width: 240px" @change="(v: number) => { version = v; editCode = null; }">
                <el-option v-for="v in versions" :key="v.version" :value="v.version" :label="`v${v.version}（${sourceName(v.source)}）${v.check ? (v.check.ok ? ' ✓' : ' ✗') : ''}`" />
              </el-select>
              <span class="muted version-time">创建 {{ fmtTime(cv.created_at) }}<template v-if="cv.updated_at && fmtTime(cv.updated_at) !== fmtTime(cv.created_at)"> · 更新 {{ fmtTime(cv.updated_at) }}</template></span>
              <el-button v-if="prev && admin" @click="diff = !diff">{{ diff ? "查看代码" : `与 v${prev.version} 对比` }}</el-button>
              <el-button v-if="editCode === null && admin" :disabled="task.status === 'running'" @click="diff = false; editCode = cv.code">人工修改</el-button>
              <template v-else-if="editCode !== null">
                <el-button type="primary" @click="submitCode">提交为新版本</el-button>
                <el-button @click="editCode = null">放弃</el-button>
              </template>
              <el-button v-if="canRun" type="success" plain :loading="running" :disabled="['running', 'queued'].includes(task.status)" title="在您的 CATIA 中运行这一版程序（显示对话框），用于手动测试" @click="runManually">{{ running ? "运行中…" : "运行" }}</el-button>
              <el-button v-if="admin" link type="primary" @click="showFull">查看完整代码（含运行时）</el-button>
            </div>
            <el-alert v-if="lastManual" :type="lastManual.ok ? 'success' : 'error'" :closable="false" style="margin-bottom: 8px"
              :title="`手动运行 v${lastManual.version}：${lastManual.ok ? '完成' : '出错'}（${fmtTime(lastManual.at)}，${lastManual.by}，${lastManual.duration_s} 秒）`">
              <div v-if="lastManual.error" class="manual-line">{{ lastManual.error }}</div>
              <div v-for="(v, k) in lastManual.results" :key="k" class="manual-line"><code>{{ k }}</code> = {{ v }}</div>
              <details v-if="lastManual.log"><summary>运行日志</summary><pre class="manual-log">{{ lastManual.log }}</pre></details>
            </el-alert>
            <el-alert v-if="!admin" type="info" show-icon :closable="false" title="代码只有管理员可见" description="可以查看检查结果、修复原因和测试记录，或在自己的 CATIA 中运行这一版；人工评审和修改代码由管理员完成。" />
            <CodeEditor v-else-if="diff && prev" :model-value="cv.code" :original="prev.code" :language="editorLanguage(lang)" :height="520" />
            <CodeEditor v-else :model-value="editCode ?? cv.code" :language="editorLanguage(lang)" :read-only="editCode === null" :height="520" @update:model-value="editCode !== null && (editCode = $event)" />
            <template v-if="cv.check">
              <div style="margin: 12px 0 4px">
                <b>{{ cv.check.compiled ? "编译检查" : "静态检查" }}</b>
                <el-tag :type="cv.check.ok ? 'success' : 'danger'" size="small" style="margin-left: 8px">{{ cv.check.ok ? "通过" : "未通过" }}</el-tag>
                <el-tag v-if="cv.check.stats?.compiler" size="small" type="info" style="margin-left: 4px">编译器：{{ cv.check.stats.compiler }}</el-tag>
                <el-tag v-if="!cv.check.api_strict" size="small" type="info" style="margin-left: 4px">API 库为样例，API 问题仅作警告</el-tag>
              </div>
              <el-table :data="cv.check.issues" size="small" empty-text="没有问题">
                <el-table-column label="级别" width="80"><template #default="{ row }"><el-tag :type="row.severity === 'error' ? 'danger' : 'warning'" size="small">{{ row.severity }}</el-tag></template></el-table-column>
                <el-table-column prop="line" label="行" width="60" />
                <el-table-column prop="code" label="规则" width="150" />
                <el-table-column label="说明"><template #default="{ row }">{{ row.message }}<span v-if="row.hint" class="muted">（{{ row.hint }}）</span></template></el-table-column>
              </el-table>
            </template>
            <el-alert v-if="repairNote" type="info" :closable="false" style="margin-top: 12px" :title="`修复原因：${repairNote.failure?.summary ?? ''}`" :description="repairNote.explanation" />
            <el-alert v-if="reviewNote" type="warning" :closable="false" style="margin-top: 12px; white-space: pre-wrap" title="运行前的代码复查发现并修改了：" :description="reviewNote" />
          </template>
          <el-empty v-else description="尚未生成代码" />
        </el-tab-pane>

        <el-tab-pane :label="`测试（${task.test_runs.length}）`" name="test">
          <el-row :gutter="16">
            <el-col :xs="24" :lg="10">
              <div class="pane-head">
                <h4>测试设计</h4>
                <el-radio-group v-if="ctx.test_spec" v-model="testMode" size="small">
                  <el-radio-button value="read">阅读</el-radio-button>
                  <el-radio-button value="json">JSON</el-radio-button>
                </el-radio-group>
              </div>
              <el-empty v-if="!ctx.test_spec" description="还没有测试设计" />
              <TestSpecView v-else-if="testMode === 'read'" :ts="ctx.test_spec" :acceptance="ctx.spec?.acceptance" />
              <CodeEditor v-else :model-value="json(ctx.test_spec)" language="json" :height="420" />
            </el-col>
            <el-col :xs="24" :lg="14">
              <h4>运行记录</h4>
              <el-empty v-if="!task.test_runs.length" description="还没有运行测试" />
              <el-card v-for="r in [...task.test_runs].reverse()" :key="r.id" shadow="never" style="margin-bottom: 12px">
                <template #header>
                  运行 #{{ r.id }} <el-tag :type="r.ok ? 'success' : r.macro?.verdict?.retry ? 'info' : 'danger'" size="small">{{ r.ok ? "通过" : r.macro?.verdict?.retry ? "已重试" : "未通过" }}</el-tag>
                  <span class="muted" style="margin-left: 8px">{{ fmtTime(r.created_at) }} · {{ r.duration_s.toFixed(1) }}s{{ r.node_name ? ` · ${r.node_name}` : "" }}</span>
                </template>
                <div class="muted run-dir">目录：{{ r.run_dir }}</div>
                <el-table :data="r.assertions" size="small" table-layout="fixed">
                  <el-table-column label="检查"><template #default="{ row }"><el-tag v-if="row.scenario" size="small" type="info" style="margin-right: 6px">{{ row.scenario }}</el-tag>{{ assertionText(row.assertion) }}</template></el-table-column>
                  <el-table-column label="结果" width="84"><template #default="{ row }"><el-tag :type="row.ok ? 'success' : row.error ? 'warning' : 'danger'" size="small">{{ row.ok ? "通过" : row.error ? "无法验证" : "失败" }}</el-tag></template></el-table-column>
                  <el-table-column prop="detail" label="说明" />
                </el-table>
                <el-alert
                  v-if="r.macro?.investigation"
                  :type="r.macro.investigation.verdict === 'test' ? 'warning' : 'info'"
                  :title="`查看模型后的判断：${INVESTIGATION[r.macro.investigation.verdict] ?? r.macro.investigation.verdict}`"
                  :description="r.macro.investigation.reason"
                  :closable="false"
                  style="margin-top: 10px"
                />
                <pre v-if="r.log" class="log">{{ r.log }}</pre>
                <el-alert v-if="r.macro?.error" type="error" :title="r.macro.error" :closable="false" />
              </el-card>
            </el-col>
          </el-row>
        </el-tab-pane>

        <el-tab-pane :label="`追踪（${trace.length}）`" name="trace">
          <el-table :data="trace" size="small" :style="admin ? 'cursor: pointer' : ''" @row-click="(r: any) => admin && showTrace(r)">
            <el-table-column label="时间" width="170"><template #default="{ row }">{{ fmtTime(row.created_at) }}</template></el-table-column>
            <el-table-column prop="stage" label="阶段" width="100" />
            <el-table-column label="类型" width="80"><template #default="{ row }"><el-tag size="small">{{ row.kind }}</el-tag></template></el-table-column>
            <el-table-column prop="name" label="名称" />
            <el-table-column label="结果" width="60"><template #default="{ row }"><span v-if="row.ok">✓</span><el-tag v-else type="danger" size="small">✗</el-tag></template></el-table-column>
            <el-table-column prop="duration_ms" label="耗时 ms" width="90" />
            <el-table-column label="Token 入/出" width="110"><template #default="{ row }">{{ row.tokens_in || row.tokens_out ? `${row.tokens_in}/${row.tokens_out}` : "" }}</template></el-table-column>
          </el-table>
        </el-tab-pane>

        <el-tab-pane label="审批记录" name="history">
          <el-table :data="task.approvals" size="small" empty-text="还没有审批记录">
            <el-table-column label="时间" width="170"><template #default="{ row }">{{ fmtTime(row.created_at) }}</template></el-table-column>
            <el-table-column label="环节"><template #default="{ row }">{{ stageTitle(row.stage) }}</template></el-table-column>
            <el-table-column label="决定"><template #default="{ row }">{{ DECISION[row.decision] ?? row.decision }}</template></el-table-column>
            <el-table-column label="操作人"><template #default="{ row }">{{ row.user_name || "-" }}</template></el-table-column>
            <el-table-column prop="comment" label="意见" min-width="200" />
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </el-card>

    <el-dialog v-model="rejecting" title="驳回意见" width="min(560px, 92vw)">
      <template v-if="task.stage === 'review'">
        <div class="reject-label">问题在哪里</div>
        <el-radio-group v-model="rejectTarget" class="reject-targets">
          <el-radio v-for="t in REJECT_TARGETS" :key="t.value" :value="t.value" border>
            <b>{{ t.label }}</b><small>{{ t.hint }}</small>
          </el-radio>
        </el-radio-group>
      </template>
      <el-input v-model="comment" type="textarea" :rows="5" :placeholder="task.stage === 'spec_review' ? '说明规格哪里不对，平台会重新整理' : '具体说明要怎么改；这段意见之后每个阶段都会看到'" />
      <template #footer><el-button @click="rejecting = false">取消</el-button><el-button type="danger" @click="act('reject', { comment, target: rejectTarget })">驳回</el-button></template>
    </el-dialog>
    <el-dialog v-model="respecing" title="修改规格" width="min(560px, 92vw)">
      <p class="muted" style="margin: 0 0 10px; font-size: 13px">按你的意见重新整理需求规格（之后照常确认规格），方案、代码和测试随后重新生成；已有的代码版本和测试记录保留。</p>
      <el-input v-model="comment" type="textarea" :rows="5" placeholder="说明规格要怎么改，例如：第一条验收标准改为“参数值与 catia_check_interference 返回的 value_mm 一致（公差 0.01）”" />
      <template #footer><el-button @click="respecing = false">取消</el-button><el-button type="primary" :disabled="!comment.trim()" @click="act('respec', { comment })">修改规格</el-button></template>
    </el-dialog>
    <el-dialog :model-value="!!traceDetail" :title="traceDetail ? `${traceDetail.kind} · ${traceDetail.name}` : ''" width="min(1000px, 95vw)" @close="traceDetail = null">
      <el-tabs v-if="traceDetail">
        <el-tab-pane label="输入"><CodeEditor :model-value="json(traceDetail.input)" language="json" :height="460" /></el-tab-pane>
        <el-tab-pane label="输出"><CodeEditor :model-value="json(traceDetail.output)" language="json" :height="460" /></el-tab-pane>
      </el-tabs>
    </el-dialog>
    <el-dialog :model-value="fullSource !== null" title="完整代码（含运行时与函数库）" width="min(1000px, 95vw)" @close="fullSource = null">
      <CodeEditor v-if="fullSource !== null" :model-value="fullSource" :language="editorLanguage(lang)" :height="520" />
    </el-dialog>
  </div>
  <el-card v-else v-loading="true" style="min-height: 200px" />
</template>

<style scoped>
.manual-head { cursor: pointer; }
.reject-label { font-size: 13px; color: var(--kbe-text-2); margin-bottom: 8px; }
.reject-targets { display: flex; flex-direction: column; align-items: stretch; gap: 8px; margin-bottom: 12px; }
.reject-targets .el-radio { height: auto; margin: 0; padding: 8px 12px; white-space: normal; align-items: flex-start; }
.reject-targets :deep(.el-radio__label) { display: flex; flex-direction: column; gap: 2px; }
.reject-targets small { color: var(--kbe-text-3); font-size: 12px; font-weight: 400; line-height: 1.5; }
.bar { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; justify-content: space-between; margin-bottom: 18px; }
.now { display: flex; align-items: baseline; gap: 8px; }
.now .muted { font-size: 13px; }
.now b { font-size: 17px; }
.now { flex-wrap: wrap; }
.now .mode { display: inline-flex; align-items: center; gap: 6px; margin-left: 12px; align-self: center; }
.now .mode b { font-size: 13.5px; }
.steps :deep(.el-step__head.is-process) { color: var(--kbe-orange); border-color: var(--kbe-orange); }
.state { font-size: 13px; color: var(--kbe-orange); }
.state.failed, .state.needs_human { color: var(--kbe-red); }
.activity { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; color: var(--el-color-primary); }
.pulse { width: 8px; height: 8px; border-radius: 50%; background: var(--el-color-primary); animation: pulse 1.2s ease-in-out infinite; }
@keyframes pulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.25; } }
.actions { display: flex; flex-wrap: wrap; gap: 8px; }
.actions .el-button + .el-button { margin-left: 0; }
.manual-line { font-size: 13px; overflow-wrap: anywhere; }
.manual-log { max-height: 240px; overflow: auto; font-size: 12px; white-space: pre-wrap; margin: 6px 0 0; }
.steps { overflow-x: auto; padding-bottom: 4px; }
.gap { margin-top: 12px; }
.verdict { border-color: var(--el-color-warning-light-5); }
.approach { border-color: var(--el-color-primary-light-5); }
.approach-module { margin-right: 4px; }
.approach-option-view { border: 1px solid var(--kbe-line, var(--el-border-color)); border-radius: 10px; padding: 10px 12px; margin-bottom: 8px; }
.approach-option-view.picked { border-color: var(--el-color-primary); }
.plan-basis { margin: 0 0 8px; }
.chosen { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; font-size: 13px; }
.chosen code { font-size: 12px; }
.knowledge-used .kgroup-sum { margin-left: 8px; font-size: 13px; }
.knowledge-used .kgroup { display: flex; gap: 8px; align-items: flex-start; margin-top: 6px; }
.knowledge-used .kgroup-label { flex: 0 0 72px; font-size: 13px; color: var(--el-text-color-secondary); line-height: 24px; }
.knowledge-used .kgroup-items { display: flex; flex-wrap: wrap; gap: 6px; min-width: 0; }
.knowledge-used .kgroup-hint { font-size: 12px; }
.knowledge-used .kgroup-items a { max-width: 100%; }
.knowledge-used .kgroup-items .el-tag { max-width: 100%; white-space: normal; word-break: break-all; height: auto; min-height: 24px; }
.manual-ops :deep(.el-collapse-item__header) { gap: 8px; }
.manual-ops-by { font-size: 12px; font-weight: normal; margin-left: 8px; line-height: 1.4; }
.spec-tools { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; justify-content: flex-end; min-width: 0; max-width: 100%; }
.spec-version { width: 300px; max-width: 100%; }
.version-time { font-size: 12px; }
.manual-ops-text { white-space: pre-wrap; word-break: break-word; font-size: 13px; line-height: 1.7; margin-bottom: 8px; }
.approach-options { display: flex; flex-direction: column; align-items: stretch; gap: 8px; width: 100%; }
.approach-option { height: auto !important; margin: 0 !important; padding: 10px 12px !important; white-space: normal; align-items: flex-start; }
.approach-option :deep(.el-radio__label) { white-space: normal; line-height: 1.6; }
.approach-title { display: flex; gap: 8px; align-items: center; }
.approach-body { font-size: 12.5px; color: var(--kbe-text-2); margin-top: 4px; word-break: break-word; }
.approach-body code { margin-right: 6px; }
.approach-body .ok { color: var(--kbe-green); }
.approach-body .bad, .approach-body.bad { color: var(--kbe-red); }
.approach-questions { margin-top: 10px; font-size: 13px; }
.approach-questions ol { margin: 4px 0 0; padding-left: 20px; }
.q-about { margin-right: 6px; }
.warn-q { color: var(--kbe-orange); }
.approach-reply { display: flex; gap: 8px; align-items: flex-end; margin-top: 10px; }
.verdict-head { display: flex; flex-wrap: wrap; gap: 4px 12px; align-items: baseline; margin-bottom: 8px; }
.verdict-facts { display: flex; flex-wrap: wrap; gap: 4px 20px; font-size: 13px; margin-bottom: 6px; }
.verdict-facts .ok { color: var(--kbe-green); }
.verdict-facts .bad { color: var(--kbe-red); }
.verdict-failed { margin: 0 0 8px; padding-left: 18px; font-size: 12.5px; color: var(--kbe-text-2); word-break: break-all; }
.verdict-actions { display: flex; gap: 8px; margin-top: 8px; }
.facts {
  display: grid; grid-template-columns: repeat(9, minmax(0, 1fr)); gap: 12px; margin-top: 16px; padding-top: 14px;
  border-top: 1px solid var(--kbe-sep);
}
.facts div { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.facts span { font-size: 12px; color: var(--kbe-text-3); }
.facts b { font-size: 13.5px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.facts small { font-weight: 400; color: var(--kbe-text-2); }
.facts .ok { color: var(--kbe-green); }
.facts .bad { color: var(--kbe-red); }
.chat-card :deep(.task-chat) { margin: 0; border: none; padding: 0; background: none; }
.pane-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin: 0 0 10px; flex-wrap: wrap; }
.pane-head h4 { margin: 0; }
h4 { margin: 0 0 10px; font-size: 14px; }
.note { font-size: 12px; font-weight: 400; }
.original { white-space: pre-wrap; margin: 0 0 18px; line-height: 1.6; }
.plan { font-size: 13.5px; line-height: 1.6; }
.plan p { margin: 0 0 10px; }
.plan ol, .plan ul { margin: 0; padding-left: 20px; }
.plan li + li { margin-top: 6px; }
.plan h5 { margin: 14px 0 6px; font-size: 13px; color: var(--kbe-text-2); }
.chips { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 3px; }
.chips code { font-size: 12px; background: var(--kbe-accent-soft); color: var(--kbe-accent); border-radius: 6px; padding: 0 6px; }
.chips code.helper { background: var(--kbe-fill-2); color: var(--kbe-text-2); }
.run-dir { font-size: 12px; margin-bottom: 6px; word-break: break-all; }
@media (max-width: 1100px) { .facts { grid-template-columns: repeat(4, minmax(0, 1fr)); } }
@media (max-width: 768px) { .facts { grid-template-columns: repeat(2, minmax(0, 1fr)); } .original { margin-bottom: 12px; } }
.versions { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 13px; margin-bottom: 8px; }
.opt { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
</style>
