<script setup lang="ts">
// Long chat text: only the beginning is shown, "展开" shows the rest in place (and "收起" folds it again).
import { computed, ref } from "vue";

const props = withDefaults(defineProps<{ text: string; chars?: number; lines?: number }>(), { chars: 360, lines: 8 });
const open = ref(false);
const head = computed(() => {
  const byLines = props.text.split("\n").slice(0, props.lines).join("\n");
  return byLines.length > props.chars ? byLines.slice(0, props.chars) : byLines;
});
const long = computed(() => head.value.length < props.text.trimEnd().length);
</script>

<template>
  <span>{{ open || !long ? text : head + "…" }}</span>
  <a v-if="long" class="fold" @click="open = !open">{{ open ? "收起" : "展开" }}</a>
</template>

<style scoped>
.fold { margin-left: 6px; font-size: 12px; cursor: pointer; color: var(--kbe-accent); text-decoration: underline; text-underline-offset: 2px; white-space: nowrap; }
</style>
