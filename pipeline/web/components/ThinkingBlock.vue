<script setup lang="ts">
// The model's thinking in an AI discussion, as agent tools show it: open and growing while the turn runs
// ("思考中"), folded into "思考过程" afterwards. Steps are the tools it called.
import { computed, nextTick, onUnmounted, ref, watch } from "vue";

type Step = { text: string; ok?: boolean | null };
const props = withDefaults(defineProps<{ thinking?: string; steps?: Step[]; live?: boolean; since?: string; label?: string }>(), {
  thinking: "",
  steps: () => [],
  live: false,
  since: "",
  label: "",
});
const open = ref(props.live);
watch(() => props.live, (v) => (open.value = v));
const now = ref(Date.now());
const timer = window.setInterval(() => (now.value = Date.now()), 1000);
onUnmounted(() => window.clearInterval(timer));
const seconds = computed(() => (props.since ? Math.max(0, Math.round((now.value - Date.parse(props.since)) / 1000)) : 0));
const title = computed(() => {
  if (props.live) return `${props.label || "思考中"}…${seconds.value ? `（${seconds.value} 秒）` : ""}`;
  return `思考过程${props.steps.length ? `（${props.steps.length} 步操作）` : ""}`;
});
const box = ref<HTMLElement>();
watch(
  () => props.thinking,
  async () => {
    if (!props.live) return;
    await nextTick();
    if (box.value) box.value.scrollTop = box.value.scrollHeight; // follow the newest text
  },
);
</script>

<template>
  <div v-if="live || thinking || steps.length" :class="['thinking', { live }]">
    <button type="button" class="head" @click="open = !open">
      <span v-if="live" class="dot" />
      <span>{{ title }}</span>
      <span class="arrow">{{ open ? "▾" : "▸" }}</span>
    </button>
    <div v-if="open" ref="box" class="body">
      <div v-if="thinking" class="text">{{ thinking }}</div>
      <div v-else-if="live" class="text muted">模型没有输出思考内容，等待回复…</div>
      <ul v-if="steps.length" class="steps">
        <li v-for="(s, i) in steps" :key="i" :class="{ bad: s.ok === false }">{{ s.ok === false ? "✗" : "✓" }} {{ s.text }}</li>
      </ul>
    </div>
  </div>
</template>

<style scoped>
.thinking { margin: 2px 0 6px; font-size: 12.5px; color: var(--el-text-color-secondary); }
.head { display: inline-flex; align-items: center; gap: 6px; padding: 2px 0; border: 0; background: none; color: inherit; font: inherit; cursor: pointer; }
.head:hover { color: var(--el-text-color-primary); }
.arrow { font-size: 11px; }
.dot { width: 7px; height: 7px; border-radius: 50%; background: var(--el-color-warning); animation: pulse 1.2s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: 0.3; } }
.body { max-height: 260px; overflow-y: auto; margin-top: 4px; padding: 6px 10px; border-left: 2px solid var(--el-border-color); }
.text { white-space: pre-wrap; word-break: break-word; line-height: 1.55; }
.steps { margin: 6px 0 0; padding: 0; list-style: none; display: grid; gap: 2px; }
.steps .bad { color: var(--el-color-danger); }
</style>
