<script setup lang="ts">
// Monaco wrapper: v-model text, or a side-by-side diff when `original` is given.
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import { monaco, isDark } from "../monaco";

const props = withDefaults(
  defineProps<{ modelValue: string; language?: string; readOnly?: boolean; height?: number; original?: string | null }>(),
  { language: "vb", readOnly: true, height: 480, original: null },
);
const emit = defineEmits<{ (e: "update:modelValue", v: string): void }>();
const el = ref<HTMLDivElement>();
let editor: monaco.editor.IStandaloneCodeEditor | null = null;
let diff: monaco.editor.IStandaloneDiffEditor | null = null;
const models: monaco.editor.ITextModel[] = [];

function create() {
  dispose();
  const common = { theme: isDark() ? "vs-dark" : "vs", automaticLayout: true, minimap: { enabled: false }, fontSize: 13, wordWrap: "on" as const };
  if (props.original !== null && props.original !== undefined) {
    diff = monaco.editor.createDiffEditor(el.value!, { ...common, readOnly: true, renderSideBySide: window.innerWidth > 900 });
    const a = monaco.editor.createModel(props.original, props.language);
    const b = monaco.editor.createModel(props.modelValue, props.language);
    models.push(a, b);
    diff.setModel({ original: a, modified: b });
  } else {
    editor = monaco.editor.create(el.value!, { ...common, value: props.modelValue, language: props.language, readOnly: props.readOnly });
    editor.onDidChangeModelContent(() => {
      const v = editor!.getValue();
      if (v !== props.modelValue) emit("update:modelValue", v);
    });
  }
}

function dispose() {
  editor?.dispose();
  diff?.dispose();
  models.forEach((m) => m.dispose());
  models.length = 0;
  editor = diff = null;
}

onMounted(create);
onBeforeUnmount(dispose);
watch(() => props.original, create);
watch(() => props.language, create);
watch(() => props.readOnly, (ro) => editor?.updateOptions({ readOnly: ro }));
watch(() => props.modelValue, (v) => {
  if (editor && editor.getValue() !== v) editor.setValue(v);
  if (diff) create();
});
</script>

<template>
  <div ref="el" :style="{ height: height + 'px', width: '100%', border: '1px solid var(--el-border-color)' }" />
</template>
