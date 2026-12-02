<script setup lang="ts">
import PageHeader from "../components/PageHeader.vue";
import { ref } from "vue";
import { ElMessage } from "element-plus";
import { post } from "../api";

type Msg = { role: "user" | "assistant"; content: string; steps?: any[] };
const msgs = ref<Msg[]>([]);
const input = ref("");
const busy = ref(false);
const mode = ref("");

async function send() {
  const text = input.value.trim();
  if (!text || busy.value) return;
  const history: Msg[] = [...msgs.value, { role: "user", content: text }];
  msgs.value = history;
  input.value = "";
  busy.value = true;
  try {
    const r = await post("/api/assistant/chat", { messages: history.map(({ role, content }) => ({ role, content })) });
    mode.value = r.mode;
    msgs.value = [...history, { role: "assistant", content: r.answer, steps: r.steps }];
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    busy.value = false;
  }
}
function onKey(e: KeyboardEvent) {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
}
</script>

<template>
  <div class="page">
  <PageHeader title="设计助手" subtitle="用对话查询和操作本机 CATIA，查询 KBE 知识库">
    <el-tag v-if="mode" type="info">工具调用：{{ mode === "native" ? "原生" : "平台模拟" }}</el-tag>
    <el-button @click="msgs = []">清空对话</el-button>
  </PageHeader>
  <el-card>
    <el-empty v-if="!msgs.length" description="例如：当前零件有哪些参数？ / 把参数 Length 改成 30mm / HybridShapeFactory 怎么创建偏移平面？" />
    <div v-for="(m, i) in msgs" :key="i" style="margin-bottom: 14px">
      <el-tag :type="m.role === 'user' ? 'primary' : 'success'" size="small">{{ m.role === "user" ? "我" : "助手" }}</el-tag>
      <div style="white-space: pre-wrap; margin: 6px 0 0 2px">{{ m.content }}</div>
      <el-collapse v-if="m.steps?.length" style="margin-top: 6px">
        <el-collapse-item :title="`工具调用 ${m.steps.length} 次`">
          <div v-for="(s, j) in m.steps" :key="j" style="margin-bottom: 8px">
            <el-tag :type="s.ok ? 'info' : 'danger'" size="small">{{ s.tool }}</el-tag> <code>{{ JSON.stringify(s.args) }}</code>
            <pre class="log">{{ s.result }}</pre>
          </div>
        </el-collapse-item>
      </el-collapse>
    </div>
    <div style="display: flex; gap: 8px; margin-top: 12px">
      <el-input v-model="input" type="textarea" :autosize="{ minRows: 2, maxRows: 6 }" placeholder="输入问题，Enter 发送，Shift+Enter 换行" @keydown="onKey" />
      <el-button type="primary" :loading="busy" style="height: auto" @click="send">发送</el-button>
    </div>
  </el-card>
  </div>
</template>
