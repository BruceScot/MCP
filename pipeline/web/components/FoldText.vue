<script setup lang="ts">
// Long chat text: only the beginning is shown, "展开" shows the rest in place (and "收起" folds it again).
// ``markdown``: the text is Markdown (the model's answers) and is shown formatted; raw HTML in it is removed.
import DOMPurify from "dompurify";
import { marked } from "marked";
import { computed, ref } from "vue";

const props = withDefaults(defineProps<{ text: string; chars?: number; lines?: number; markdown?: boolean }>(), {
  chars: 360,
  lines: 8,
  markdown: false,
});
const open = ref(false);
const head = computed(() => {
  const byLines = props.text.split("\n").slice(0, props.lines).join("\n");
  return byLines.length > props.chars ? byLines.slice(0, props.chars) : byLines;
});
const long = computed(() => head.value.length < props.text.trimEnd().length);
const shown = computed(() => (open.value || !long.value ? props.text : head.value + "…"));
const html = computed(() => (props.markdown ? DOMPurify.sanitize(marked.parse(shown.value, { async: false, gfm: true, breaks: true })) : ""));
</script>

<template>
  <!-- opened, a long text can be folded again from its top too, not only after scrolling to its end -->
  <div v-if="long && open" class="fold-top"><a class="fold" @click="open = false">收起</a></div>
  <div v-if="markdown" class="md" v-html="html" />
  <span v-else>{{ shown }}</span>
  <a v-if="long" class="fold" @click="open = !open">{{ open ? "收起" : "展开" }}</a>
</template>

<style scoped>
.fold-top { text-align: right; line-height: 1; }
.fold { margin-left: 6px; font-size: 12px; cursor: pointer; color: var(--kbe-accent); text-decoration: underline; text-underline-offset: 2px; white-space: nowrap; }
.md { white-space: normal; }
.md :deep(> :first-child) { margin-top: 0; }
.md :deep(> :last-child) { margin-bottom: 0; }
.md :deep(p), .md :deep(ul), .md :deep(ol), .md :deep(pre), .md :deep(table), .md :deep(blockquote) { margin: 6px 0; }
.md :deep(h1), .md :deep(h2), .md :deep(h3), .md :deep(h4) { margin: 10px 0 4px; font-size: 15px; font-weight: 600; }
.md :deep(ul), .md :deep(ol) { padding-left: 20px; }
.md :deep(li) { margin: 2px 0; }
.md :deep(code) { font-family: var(--el-font-family-mono, ui-monospace, Consolas, monospace); font-size: 12.5px; padding: 1px 4px; border-radius: 4px; background: var(--kbe-fill-3, rgba(127, 127, 127, 0.15)); }
.md :deep(pre) { padding: 8px 10px; border-radius: 8px; overflow-x: auto; background: var(--kbe-fill-3, rgba(127, 127, 127, 0.15)); }
.md :deep(pre code) { padding: 0; background: none; white-space: pre; }
.md :deep(table) { border-collapse: collapse; display: block; overflow-x: auto; }
.md :deep(th), .md :deep(td) { border: 1px solid var(--kbe-border, rgba(127, 127, 127, 0.35)); padding: 3px 8px; text-align: left; }
.md :deep(blockquote) { padding-left: 10px; border-left: 3px solid var(--kbe-border, rgba(127, 127, 127, 0.35)); color: var(--kbe-text-2); }
.md :deep(a) { color: var(--kbe-accent); }
</style>
