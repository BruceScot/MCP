<script setup lang="ts">
// Discussion of a stopped task (or the code under review) with the model. The conclusion is edited by the
// designer and sent with "retry" (every later stage sees it) or, in code review, as the review comment.
import { computed, nextTick, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { fmtTime, post, STAGES } from "../api";

type Msg = { role: "user" | "assistant"; content: string; at?: string; stage?: string; steps?: { tool: string; args?: any; ok?: boolean }[] };

const props = defineProps<{ taskId: string | number; history: Msg[]; stage: string; guidance: { stage: string; text: string; at: string }[] }>();
const stageName = (key: string) => STAGES.find((s) => s.key === key)?.title ?? key;
const emit = defineEmits<{ (e: "changed"): void }>();

const msgs = ref<Msg[]>([...props.history]);
const input = ref("");
const busy = ref<"" | "chat" | "conclude" | "send">("");
const conclusion = ref<string | null>(null);
const list = ref<HTMLDivElement>();
const review = computed(() => props.stage === "review");
const hasStageMsgs = computed(() => msgs.value.some((m) => m.stage === props.stage));

watch(() => props.history, (h) => { if (!busy.value && h.length >= msgs.value.length) msgs.value = [...h]; });
watch(() => msgs.value.length, async () => { await nextTick(); list.value?.scrollTo({ top: list.value.scrollHeight }); });

async function send() {
  const text = input.value.trim();
  if (!text || busy.value) return;
  msgs.value = [...msgs.value, { role: "user", content: text, stage: props.stage }];
  input.value = "";
  busy.value = "chat";
  try {
    msgs.value = (await post(`/api/tasks/${props.taskId}/chat`, { message: text })).history;
    emit("changed");
  } catch (e: any) {
    msgs.value = msgs.value.slice(0, -1);
    input.value = text;
    ElMessage.error(e.message);
  } finally {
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
    ElMessage.success(review.value ? "已按意见驳回，平台会修改代码并重新测试" : "已按说明重试；后面每个阶段都会看到这段说明");
    conclusion.value = null;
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
  review.value
    ? "例如：这段代码有没有没处理的情况？ / 和规格相比少了什么？ / 帮我写评审意见"
    : "例如：为什么停了？ / 是代码的问题还是测试的问题？ / 我该怎么做才能继续？",
);
</script>

<template>
  <div class="task-chat">
    <div class="head">
      <b>与 AI 讨论这一步</b>
      <span class="muted">AI 能看到停下的原因、失败详情、测试结果和最新代码，可检索知识库；讨论后生成结论交给平台继续</span>
    </div>
    <div v-if="guidance.length" class="guidance">
      <div class="muted">已交给平台的说明（之后每个阶段都会看到）：</div>
      <div v-for="(g, i) in guidance" :key="i" class="g">{{ g.text }}</div>
    </div>
    <div ref="list" class="msgs">
      <div v-if="!msgs.length" class="muted empty">{{ EXAMPLES }}</div>
      <template v-for="(m, i) in msgs" :key="i">
        <div v-if="m.stage && m.stage !== msgs[i - 1]?.stage" class="divider">— {{ m.stage === stage ? `当前：${stageName(m.stage)}` : stageName(m.stage) }} —</div>
        <div :class="['msg', `r-${m.role}`]">
          <div class="bubble">{{ m.content }}</div>
          <div v-if="m.steps?.length" class="steps">
            <span v-for="(st, j) in m.steps" :key="j" :class="['step', { bad: st.ok === false }]">{{ toolText(st) }}</span>
          </div>
          <div v-if="m.at" class="time">{{ fmtTime(m.at) }}</div>
        </div>
      </template>
      <div v-if="busy === 'chat'" class="msg r-assistant"><div class="bubble muted">正在思考…</div></div>
    </div>
    <el-input v-model="input" type="textarea" :autosize="{ minRows: 2, maxRows: 6 }" placeholder="输入问题，Enter 发送，Shift+Enter 换行" :disabled="!!busy" @keydown="onKey" />
    <div class="actions">
      <el-button link @click="conclusion = conclusion ?? ''">直接写说明</el-button>
      <el-button :disabled="!hasStageMsgs || busy === 'chat'" :loading="busy === 'conclude'" @click="conclude">生成结论</el-button>
      <el-button type="primary" :loading="busy === 'chat'" :disabled="busy === 'conclude'" @click="send">发送</el-button>
    </div>
    <div v-if="conclusion !== null" class="conclusion">
      <div class="muted">{{ review ? "评审意见（发给自动修复）" : "交给平台的说明（重试后每个阶段都会遵守）" }}，可修改：</div>
      <el-input v-model="conclusion" type="textarea" :autosize="{ minRows: 3, maxRows: 10 }" />
      <div class="actions">
        <el-button @click="conclusion = null">取消</el-button>
        <el-button :type="review ? 'danger' : 'primary'" :loading="busy === 'send'" @click="apply">{{ review ? "按此意见驳回修改" : "按此说明重试" }}</el-button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.task-chat { margin-top: 12px; border: 1px solid var(--kbe-sep); border-radius: 14px; padding: 12px; background: var(--kbe-surface-2); }
.head { display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: baseline; margin-bottom: 8px; }
.head .muted { font-size: 12px; }
.guidance { font-size: 12.5px; margin-bottom: 8px; padding: 8px 10px; border-radius: 10px; background: var(--kbe-fill-2); }
.guidance .g { white-space: pre-wrap; margin-top: 4px; }
.msgs { max-height: 360px; overflow-y: auto; display: flex; flex-direction: column; gap: 10px; padding: 4px 2px 8px; }
.empty { font-size: 13px; line-height: 1.6; }
.divider { align-self: center; font-size: 11.5px; color: var(--kbe-text-3); }
.msg { display: flex; flex-direction: column; max-width: 92%; }
.msg.r-user { align-self: flex-end; align-items: flex-end; }
.msg.r-assistant { align-self: flex-start; }
.bubble { white-space: pre-wrap; word-break: break-word; padding: 8px 12px; border-radius: 14px; font-size: 13.5px; line-height: 1.55; }
.r-user .bubble { background: var(--kbe-accent); color: #fff; border-bottom-right-radius: 4px; }
.r-assistant .bubble { background: var(--kbe-fill-2); border-bottom-left-radius: 4px; }
.steps { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 4px; }
.step { font-size: 11.5px; color: var(--kbe-text-2); background: var(--kbe-fill-2); border-radius: 980px; padding: 1px 8px; }
.step.bad { color: var(--kbe-red); }
.time { font-size: 11px; color: var(--kbe-text-3); margin-top: 2px; }
.actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 8px; flex-wrap: wrap; align-items: center; }
.conclusion { margin-top: 10px; display: flex; flex-direction: column; gap: 6px; font-size: 12.5px; }
</style>
