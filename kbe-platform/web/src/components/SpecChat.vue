<script setup lang="ts">
// Spec review discussion: chat with the model (it can search the knowledge base), then ask for a revised spec.
// The revision is only loaded into the spec editor; it takes effect when the designer confirms the spec.
import { nextTick, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { fmtTime, post } from "../api";

type Msg = { role: "user" | "assistant"; content: string; at?: string; steps?: { tool: string; args?: any; ok?: boolean }[] };

const props = defineProps<{ taskId: string | number; history: Msg[]; active: boolean; currentSpec: () => any }>();
const emit = defineEmits<{ (e: "revised", spec: any): void; (e: "changed"): void }>();

const msgs = ref<Msg[]>([...props.history]);
const input = ref("");
const busy = ref<"" | "chat" | "revise">("");
const list = ref<HTMLDivElement>();

watch(() => props.history, (h) => { if (!busy.value && h.length >= msgs.value.length) msgs.value = [...h]; });
watch(() => msgs.value.length, async () => { await nextTick(); list.value?.scrollTo({ top: list.value.scrollHeight }); });

function spec(): any | undefined {
  try {
    return props.currentSpec();
  } catch {
    ElMessage.error("编辑器中的规格 JSON 格式错误，请先修正");
    return undefined;
  }
}

async function send() {
  const text = input.value.trim();
  if (!text || busy.value) return;
  const s = spec();
  if (s === undefined) return;
  msgs.value = [...msgs.value, { role: "user", content: text }];
  input.value = "";
  busy.value = "chat";
  try {
    const r = await post(`/api/tasks/${props.taskId}/spec-chat`, { message: text, spec: s });
    msgs.value = r.history;
    emit("changed");
  } catch (e: any) {
    msgs.value = msgs.value.slice(0, -1);
    input.value = text;
    ElMessage.error(e.message);
  } finally {
    busy.value = "";
  }
}

async function revise() {
  const s = spec();
  if (s === undefined || busy.value) return;
  busy.value = "revise";
  try {
    const r = await post(`/api/tasks/${props.taskId}/spec-revise`, { spec: s });
    emit("revised", r.spec);
    ElMessage.success("已生成修订版规格：请在右侧核对改动，确认无误后点“确认规格”");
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
</script>

<template>
  <div class="spec-chat">
    <div class="head">
      <b>与 AI 讨论规格</b>
      <span class="muted">AI 可检索设计规范、案例和 API；讨论后可生成修订版规格</span>
    </div>
    <div ref="list" class="msgs">
      <div v-if="!msgs.length" class="muted empty">
        例如：验收标准能自动验证吗？ / 参数 Count 的默认值合理吗？ / 按企业规范几何集该怎么命名？
      </div>
      <div v-for="(m, i) in msgs" :key="i" :class="['msg', `r-${m.role}`]">
        <div class="bubble">{{ m.content }}</div>
        <div v-if="m.steps?.length" class="steps">
          <span v-for="(st, j) in m.steps" :key="j" :class="['step', { bad: st.ok === false }]">{{ toolText(st) }}</span>
        </div>
        <div v-if="m.at" class="time">{{ fmtTime(m.at) }}</div>
      </div>
      <div v-if="busy === 'chat'" class="msg r-assistant"><div class="bubble muted">正在思考…</div></div>
    </div>
    <template v-if="active">
      <el-input v-model="input" type="textarea" :autosize="{ minRows: 2, maxRows: 6 }" placeholder="输入问题或修改意见，Enter 发送，Shift+Enter 换行" :disabled="!!busy" @keydown="onKey" />
      <div class="actions">
        <el-button :disabled="!msgs.length || busy === 'chat'" :loading="busy === 'revise'" @click="revise">根据对话更新规格</el-button>
        <el-button type="primary" :loading="busy === 'chat'" :disabled="busy === 'revise'" @click="send">发送</el-button>
      </div>
    </template>
    <div v-else-if="msgs.length" class="muted" style="font-size: 12px">规格已确认，讨论记录只读</div>
  </div>
</template>

<style scoped>
.spec-chat { margin-top: 16px; border: 1px solid var(--kbe-sep); border-radius: 14px; padding: 12px; background: var(--kbe-surface-2); }
.head { display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: baseline; margin-bottom: 8px; }
.head .muted { font-size: 12px; }
.msgs { max-height: 380px; overflow-y: auto; display: flex; flex-direction: column; gap: 10px; padding: 4px 2px 8px; }
.empty { font-size: 13px; line-height: 1.6; }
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
.actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 8px; flex-wrap: wrap; }
</style>
