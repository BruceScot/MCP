<script setup lang="ts">
// One window for a task: what the pipeline thought, ran into, decided and got (the harness journal) and the discussion
// with the model, in time order. The discussion is open while the task is stopped, the spec awaits confirmation or the
// code is under review. The conclusion
// is edited by the designer and sent with "retry" (every later stage sees it); in code review it is the review
// comment; in spec review it becomes a new spec version at once (compare with older ones from the version list).
import { computed, nextTick, onUnmounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { api, fmtTime, post, STAGES } from "@shared/api";
import { taskChatState } from "../taskChatState";
import FoldText from "./FoldText.vue";
import ThinkingBlock from "./ThinkingBlock.vue";

type Action = { name: string; label: string; note?: string; done?: string };
type Msg = { role: "user" | "assistant"; content: string; thinking?: string; at?: string; stage?: string; steps?: { tool: string; args?: any; ok?: boolean }[]; action?: Action };
type Entry = { at: string; stage: string; kind: "think" | "problem" | "action" | "result" | "designer"; title: string; detail?: string };
type Item = { type: "msg"; at?: string; stage?: string; msg: Msg; index: number } | { type: "entry"; at: string; stage: string; entry: Entry; key: string };

const props = defineProps<{
  taskId: string | number;
  history: Msg[];
  stage: string;
  guidance: { stage: string; text: string; at: string }[];
  currentSpec?: () => any; // spec review: the spec as it is in the editor
  retest?: boolean; // code review after a verification problem: the conclusion goes to a new test design
  journal?: Entry[]; // server: workflow/harness.py
  canChat?: boolean; // the discussion can end in a conclusion handed to the platform (the task stopped or waits)
}>();
const stageName = (key: string) => STAGES.find((s) => s.key === key)?.title ?? key;
const emit = defineEmits<{ (e: "changed"): void; (e: "revised", spec: any): void }>();

const msgs = ref<Msg[]>([...props.history]);
// kept outside the page: leaving and coming back keeps the message being answered, the draft and the conclusion
const st = taskChatState(props.taskId);
const input = computed({ get: () => st.input, set: (v: string) => (st.input = v) });
const busy = computed({ get: () => st.busy, set: (v) => (st.busy = v) });
const conclusion = computed({ get: () => st.conclusion, set: (v: string | null) => (st.conclusion = v) });
// the message being answered shows until the answer (with it) comes back
const shown = computed<Msg[]>(() => (st.busy === "chat" && st.sent ? [...msgs.value, st.sent] : msgs.value));
const list = ref<HTMLDivElement>();
const KIND: Record<string, { label: string; cls: string }> = {
  think: { label: "分析", cls: "think" },
  problem: { label: "问题", cls: "problem" },
  action: { label: "决定", cls: "action" },
  result: { label: "结果", cls: "result" },
  designer: { label: "设计师", cls: "designer" },
};
const view = ref<"all" | "process" | "chat">("all");
const opened = ref<Set<string>>(new Set());
// a long title is the head of the detail (server: harness.record): opened, the whole text replaces it in place
const inPlace = (e: Entry) => !!e.detail && e.title.endsWith("……") && e.detail.startsWith(e.title.slice(0, -2));
const toggle = (k: string) => {
  if (window.getSelection()?.toString()) return; // selecting text to copy it, not opening / closing
  const s = new Set(opened.value); if (s.has(k)) s.delete(k); else s.add(k); opened.value = s;
};
const time = (at?: string) => (at ? Date.parse(at) || 0 : 0);
// journal entries and messages in time order (a message without a time stays where the discussion had it)
const items = computed<Item[]>(() => {
  const out: Item[] = [];
  if (view.value !== "chat") (props.journal ?? []).forEach((e, i) => out.push({ type: "entry", at: e.at, stage: e.stage, entry: e, key: `j${i}` }));
  if (view.value !== "process") shown.value.forEach((m, index) => out.push({ type: "msg", at: m.at, stage: m.stage, msg: m, index }));
  return out.map((x, i) => ({ x, i })).sort((a, b) => time(a.x.at) - time(b.x.at) || a.i - b.i).map(({ x }) => x);
});
const failedResult = (e: Entry) => e.kind === "result" && /未通过|失败|出错/.test(e.title);
const review = computed(() => props.stage === "review" && !props.retest);
const onSpec = computed(() => props.stage === "spec_review");

function editorSpec(): { spec?: any } | undefined {
  if (!onSpec.value || !props.currentSpec) return {};
  try {
    return { spec: props.currentSpec() };
  } catch {
    ElMessage.error("编辑器中的规格 JSON 格式错误，请先修正");
    return undefined;
  }
}
const hasStageMsgs = computed(() => msgs.value.some((m) => m.stage === props.stage));

// while the model answers (discussion, conclusion, spec revision): its thinking so far, polled from the server
const LIVE_LABEL: Record<string, string> = { chat: "思考中", conclude: "正在生成结论", send: "正在修订规格" };
const liveLabel = computed(() => (busy.value === "send" && !onSpec.value ? "" : LIVE_LABEL[busy.value as string] ?? ""));
const live = ref<{ thinking: string; steps: { text: string; ok: boolean | null }[]; since: string } | null>(null);
let livePoll: number | undefined;
watch(liveLabel, (l) => {
  if (l && livePoll === undefined) livePoll = window.setInterval(async () => { try { live.value = await api(`/api/tasks/${props.taskId}/chat-live`); } catch { /* keep the last state */ } }, 1000);
  if (!l && livePoll !== undefined) { window.clearInterval(livePoll); livePoll = undefined; live.value = null; }
}, { immediate: true });
onUnmounted(() => { if (livePoll !== undefined) window.clearInterval(livePoll); livePoll = undefined; });

watch(() => props.history, (h) => { if (!busy.value && h.length >= msgs.value.length) msgs.value = [...h]; });
watch(() => items.value.length, async () => { await nextTick(); list.value?.scrollTo({ top: list.value.scrollHeight }); }, { immediate: true });

async function send() {
  const text = input.value.trim();
  if (!text || busy.value) return;
  const spec = editorSpec();
  if (!spec) return;
  st.sent = { role: "user", content: text, stage: props.stage, at: new Date().toISOString() };
  input.value = "";
  busy.value = "chat";
  try {
    msgs.value = (await post(`/api/tasks/${props.taskId}/chat`, { message: text, ...spec })).history;
    emit("changed");
  } catch (e: any) {
    if (!input.value) input.value = text;
    ElMessage.error(e.message);
  } finally {
    st.sent = null;
    busy.value = "";
  }
}

async function conclude() {
  busy.value = "conclude";
  try {
    conclusion.value = (await post(`/api/tasks/${props.taskId}/chat-conclude`)).text;
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    busy.value = "";
  }
}

async function apply() {
  const text = (conclusion.value ?? "").trim();
  if (!text) return ElMessage.error("请填写说明");
  busy.value = "send";
  try {
    if (review.value) await post(`/api/tasks/${props.taskId}/reject`, { comment: text });
    else await post(`/api/tasks/${props.taskId}/retry`, { guidance: text });
    ElMessage.success(review.value ? "已按意见驳回，平台会修改代码并重新测试" : props.retest ? "已按说明重新设计测试" : "已按说明重试；后面每个阶段都会看到这段说明");
    conclusion.value = null;
    emit("changed");
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    busy.value = "";
  }
}

// spec review: the discussion so far (and what is still in the input box) becomes a new spec version at once
async function submitSpec() {
  const spec = editorSpec();
  if (!spec) return;
  const text = input.value.trim();
  busy.value = "send";
  try {
    emit("revised", (await post(`/api/tasks/${props.taskId}/spec-revise`, { instruction: text, ...spec })).spec);
    input.value = "";
    ElMessage.success("已按讨论生成新版本规格：请在“需求规格”中核对改动，无误后点“确认规格”");
    emit("changed");
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    busy.value = "";
  }
}

// an operation the designer asked for in the discussion (retry, restart, revise the spec ...): runs once confirmed
async function runAction(index: number) {
  busy.value = "action";
  try {
    const r = await post(`/api/tasks/${props.taskId}/chat-action`, { index });
    msgs.value = msgs.value.map((m, i) => (i === index && m.action ? { ...m, action: { ...m.action, done: new Date().toISOString() } } : m));
    ElMessage.success(r?.message || "已执行");
    emit("changed");
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    busy.value = "";
  }
}

function onKey(e: KeyboardEvent) {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
}
const TOOL: Record<string, string> = { kb_search: "检索知识库", kb_api: "查询 API" };
const toolText = (st: any) => `${TOOL[st.tool] ?? st.tool}${st.args?.query || st.args?.name ? `：${st.args.query ?? st.args.name}` : ""}`;
const EXAMPLES = computed(() =>
  onSpec.value
    ? "例如：验收标准能自动验证吗？ / 参数 Count 的默认值合理吗？ / 哪些规则是需求里没有、自动补充的？"
    : props.retest
      ? "例如：这条验收标准能用哪个只读工具自动验证？ / 断言哪里写错了？ / 哪些只能人工核对？"
      : review.value
        ? "例如：这段代码有没有没处理的情况？ / 和规格相比少了什么？ / 帮我写评审意见"
        : "例如：为什么停了？ / 是代码的问题还是测试的问题？ / 我该怎么做才能继续？",
);
const HINT = computed(() =>
  !props.canChat
    ? "平台每一步的分析、遇到的问题、做出的决定和结果都记在这里；可以随时问 AI 进展，或让它安排重试、重新开始、修改规格、取消"
    : onSpec.value
    ? "AI 能看到原始需求和编辑器中的规格，可检索设计规范、案例和 API；讨论完点“提交”，平台按讨论直接生成新版本规格，核对后点“确认规格”"
    : "AI 能看到停下的原因、失败详情、测试结果和最新代码，可检索知识库；可以直接让它重试、选方案、改测试方式、给结论等，点按钮确认后执行",
);
const CONCLUSION = computed(() =>
  review.value ? "评审意见（发给自动修复）" : "交给平台的说明（重试后每个阶段都会遵守）",
);
const APPLY = computed(() =>
  review.value ? "按此意见驳回修改" : props.retest ? "按此说明重新设计测试" : "按此说明重试",
);
</script>

<template>
  <div class="task-chat">
    <div class="head">
      <b>过程与讨论</b>
      <el-segmented v-model="view" size="small" :options="[{ label: '全部', value: 'all' }, { label: '过程', value: 'process' }, { label: '讨论', value: 'chat' }]" />
      <span class="muted hint">{{ HINT }}</span>
    </div>
    <div v-if="guidance.length" class="guidance">
      <div class="muted">已交给平台的说明（之后每个阶段都会看到）：</div>
      <div v-for="(g, i) in guidance" :key="i" class="g">{{ g.text }}</div>
    </div>
    <div ref="list" class="msgs">
      <div v-if="!items.length" class="muted empty">{{ canChat ? EXAMPLES : "还没有记录。可以问：现在进行到哪一步了？ / 重新开始这个任务" }}</div>
      <template v-for="(it, i) in items" :key="it.type === 'entry' ? it.key : `m${i}`">
        <div v-if="it.stage && it.stage !== items[i - 1]?.stage" class="divider">— {{ stageName(it.stage) }} —</div>
        <div v-if="it.type === 'entry'" :class="['entry', KIND[it.entry.kind]?.cls, { bad: failedResult(it.entry) }]">
          <div class="entry-head" :class="{ more: !!it.entry.detail }" @click="it.entry.detail && toggle(it.key)">
            <span class="kind">{{ KIND[it.entry.kind]?.label ?? it.entry.kind }}</span>
            <span v-if="inPlace(it.entry) && opened.has(it.key)" class="title full">{{ it.entry.detail }}</span>
            <span v-else class="title">{{ it.entry.title }}</span>
            <span class="time">{{ fmtTime(it.entry.at) }}</span>
            <span v-if="it.entry.detail" class="chev">{{ opened.has(it.key) ? "收起" : "详情" }}</span>
          </div>
          <pre v-if="it.entry.detail && opened.has(it.key) && !inPlace(it.entry)" class="detail">{{ it.entry.detail }}</pre>
        </div>
        <div v-else :class="['msg', `r-${it.msg.role}`]">
          <ThinkingBlock v-if="it.msg.role === 'assistant' && it.msg.thinking" :thinking="it.msg.thinking" />
          <div class="bubble"><FoldText :text="it.msg.content" :markdown="it.msg.role === 'assistant'" /></div>
          <div v-if="it.msg.steps?.length" class="steps">
            <span v-for="(st, j) in it.msg.steps" :key="j" :class="['step', { bad: st.ok === false }]">{{ toolText(st) }}</span>
          </div>
          <div v-if="it.msg.action && it.msg.stage !== 'spec_review'" class="op">
            <template v-if="it.msg.action.done"><span class="muted">已执行：{{ it.msg.action.label }}</span></template>
            <template v-else>
              <span>{{ it.msg.action.label }}<span v-if="it.msg.action.note" class="muted">：{{ it.msg.action.note }}</span></span>
              <el-button size="small" type="primary" :loading="busy === 'action'" :disabled="!!busy" @click="runAction(it.index)">确认执行</el-button>
            </template>
          </div>
          <div v-if="it.msg.at" class="time">{{ fmtTime(it.msg.at) }}</div>
        </div>
      </template>
      <div v-if="liveLabel" class="msg r-assistant">
        <ThinkingBlock live :label="liveLabel" :thinking="live?.thinking" :steps="live?.steps" :since="live?.since" />
      </div>
    </div>
    <el-input v-model="input" type="textarea" :autosize="{ minRows: 2, maxRows: 6 }" placeholder="向 AI 提问或要求操作（如“重试测试设计”“重新开始”），Enter 发送，Shift+Enter 换行" :disabled="busy === 'chat'" @keydown="onKey" />
    <div class="actions">
      <el-button v-if="onSpec" :loading="busy === 'send'" :disabled="(!hasStageMsgs && !input.trim()) || (!!busy && busy !== 'send')" @click="submitSpec">提交（生成新版本规格）</el-button>
      <template v-else-if="canChat">
        <el-button link @click="conclusion = conclusion ?? ''">直接写说明</el-button>
        <el-button :disabled="!hasStageMsgs || busy === 'chat'" :loading="busy === 'conclude'" @click="conclude">生成结论</el-button>
      </template>
      <el-button type="primary" :loading="busy === 'chat'" :disabled="!!busy && busy !== 'chat'" @click="send">发送</el-button>
    </div>
    <template v-if="canChat && !onSpec">
      <div v-if="conclusion !== null" class="conclusion">
        <div class="muted">{{ CONCLUSION }}，可修改：</div>
        <el-input v-model="conclusion" type="textarea" :autosize="{ minRows: 3, maxRows: 10 }" />
        <div class="actions">
          <el-button @click="conclusion = null">取消</el-button>
          <el-button :type="review ? 'danger' : 'primary'" :loading="busy === 'send'" @click="apply">{{ APPLY }}</el-button>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.task-chat { display: flex; flex-direction: column; }
.head { display: flex; flex-wrap: wrap; gap: 6px 12px; align-items: center; margin-bottom: 10px; }
.head .hint { font-size: 12px; flex: 1 1 260px; }
.guidance { font-size: 12.5px; margin-bottom: 8px; padding: 8px 10px; border-radius: 10px; background: var(--kbe-fill-2); }
.guidance .g { white-space: pre-wrap; margin-top: 4px; }
.msgs { max-height: 520px; overflow-y: auto; display: flex; flex-direction: column; gap: 8px; padding: 4px 2px 10px; }
.entry { align-self: stretch; border-radius: 10px; padding: 6px 10px; background: var(--kbe-fill-2); border-left: 3px solid var(--kbe-text-3); }
.entry.think { border-left-color: #af52de; }
.entry.problem, .entry.bad { border-left-color: var(--kbe-red); }
.entry.action { border-left-color: var(--kbe-orange); }
.entry.result { border-left-color: var(--kbe-green); }
.entry.designer { border-left-color: var(--el-color-primary); background: color-mix(in srgb, var(--el-color-primary) 7%, transparent); }
.entry.designer .kind { color: var(--el-color-primary); }
.entry-head { display: flex; align-items: baseline; gap: 8px; font-size: 13px; line-height: 1.5; }
.entry-head.more { cursor: pointer; }
.entry .kind { flex: none; font-size: 11.5px; font-weight: 600; color: var(--kbe-text-2); }
.entry.think .kind { color: #af52de; }
.entry.problem .kind, .entry.bad .kind { color: var(--kbe-red); }
.entry.action .kind { color: var(--kbe-orange); }
.entry.result:not(.bad) .kind { color: var(--kbe-green); }
.entry .title { flex: 1; min-width: 0; word-break: break-word; }
.entry .title.full { white-space: pre-wrap; }
.entry .time { flex: none; margin: 0; }
.entry .chev { flex: none; font-size: 11.5px; color: var(--kbe-accent); }
.detail { margin: 6px 0 2px; padding: 8px 10px; border-radius: 8px; background: var(--kbe-surface); white-space: pre-wrap; word-break: break-word;
  font-size: 12px; line-height: 1.5; max-height: 280px; overflow: auto; }
.empty { font-size: 13px; line-height: 1.6; }
.divider { align-self: center; font-size: 11.5px; color: var(--kbe-text-3); }
.msg { display: flex; flex-direction: column; max-width: 92%; }
.msg.r-user { align-self: flex-end; align-items: flex-end; }
.msg.r-assistant { align-self: flex-start; }
.bubble { white-space: pre-wrap; word-break: break-word; padding: 8px 12px; border-radius: 14px; font-size: 13.5px; line-height: 1.55; }
.r-user .bubble { background: var(--kbe-accent); color: #fff; border-bottom-right-radius: 4px; }
.r-user .bubble :deep(.fold) { color: #fff; }
.r-assistant .bubble { background: var(--kbe-fill-2); border-bottom-left-radius: 4px; }
.steps { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 4px; }
.step { font-size: 11.5px; color: var(--kbe-text-2); background: var(--kbe-fill-2); border-radius: 980px; padding: 1px 8px; }
.step.bad { color: var(--kbe-red); }
.time { font-size: 11px; color: var(--kbe-text-3); margin-top: 2px; }
@media (max-width: 768px) { .entry .time { display: none; } }
.actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 8px; flex-wrap: wrap; align-items: center; }
.op { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 6px; padding: 6px 10px; border-radius: 10px; font-size: 12.5px;
  border: 1px solid var(--kbe-accent); }
.conclusion { margin-top: 10px; display: flex; flex-direction: column; gap: 6px; font-size: 12.5px; }
</style>
