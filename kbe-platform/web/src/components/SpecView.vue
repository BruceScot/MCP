<script setup lang="ts">
// A requirement spec as a readable document (the JSON is the editable form).
defineProps<{ spec: any; manual?: number[] }>();
const TYPE: Record<string, string> = { length: "长度", angle: "角度", real: "实数", integer: "整数", string: "文本", boolean: "是/否", object: "对象" };
const DOC: Record<string, string> = { part: "零件", product: "装配", drawing: "工程图", any: "任意文档" };
</script>

<template>
  <div class="spec-view">
    <p class="summary">{{ spec.summary }}</p>
    <div class="meta"><span>目标文档：{{ DOC[spec.target_document] ?? spec.target_document ?? "-" }}</span></div>

    <section v-if="spec.inputs?.length">
      <h5>输入参数</h5>
      <el-table :data="spec.inputs" size="small">
        <el-table-column prop="name" label="参数" width="130" />
        <el-table-column label="类型" width="80"><template #default="{ row }">{{ TYPE[row.type] ?? row.type }}</template></el-table-column>
        <el-table-column label="默认值" width="90"><template #default="{ row }">{{ row.default ?? "-" }}</template></el-table-column>
        <el-table-column prop="description" label="说明" />
      </el-table>
    </section>
    <section v-if="spec.preconditions?.length"><h5>运行前提</h5><ul><li v-for="(x, i) in spec.preconditions" :key="i">{{ x }}</li></ul></section>
    <section v-if="spec.behaviour?.length"><h5>功能步骤</h5><ol><li v-for="(x, i) in spec.behaviour" :key="i">{{ x }}</li></ol></section>
    <section v-if="spec.outputs?.length"><h5>输出</h5><ul><li v-for="(x, i) in spec.outputs" :key="i">{{ x }}</li></ul></section>
    <section v-if="spec.rules?.length">
      <h5>设计规则与约定</h5>
      <ul><li v-for="(x, i) in spec.rules" :key="i" :class="{ assumed: x.includes('（假设）') }">{{ x }}</li></ul>
    </section>
    <section v-if="spec.acceptance?.length">
      <h5>验收标准</h5>
      <ol>
        <li v-for="(x, i) in spec.acceptance" :key="i">
          {{ x }}<el-tag v-if="manual?.includes(i + 1)" size="small" type="warning" class="tag">人工核对</el-tag>
        </li>
      </ol>
    </section>
    <section v-if="spec.open_questions?.length">
      <h5>待确认问题</h5>
      <ul class="questions"><li v-for="(x, i) in spec.open_questions" :key="i">{{ x }}</li></ul>
    </section>
  </div>
</template>

<style scoped>
.spec-view { font-size: 13.5px; line-height: 1.6; }
.summary { margin: 0 0 4px; font-size: 14.5px; }
.meta { font-size: 12.5px; color: var(--kbe-text-2); margin-bottom: 4px; }
section { margin-top: 14px; }
h5 { margin: 0 0 6px; font-size: 13px; font-weight: 600; color: var(--kbe-text-2); }
ul, ol { margin: 0; padding-left: 20px; }
li + li { margin-top: 2px; }
.assumed { color: var(--kbe-text-2); }
.questions li { color: var(--kbe-orange); }
.tag { margin-left: 6px; }
</style>
