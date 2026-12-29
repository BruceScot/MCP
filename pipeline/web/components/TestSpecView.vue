<script setup lang="ts">
// A test design as a readable list: how the test model is prepared, the inputs, what is checked.
import { assertionText } from "@shared/api";

defineProps<{ ts: any; acceptance?: string[] }>();
const args = (a: any) => (a && Object.keys(a).length ? Object.entries(a).map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`).join("，") : "");
const inputs = (o: any) => Object.entries(o ?? {}).map(([k, v]) => `${k} = ${v}`);
</script>

<template>
  <div class="ts-view">
    <el-alert v-if="ts.skipped" type="info" :closable="false" title="测试设计已跳过：只检查程序能正常运行" class="gap" />
    <p v-if="ts.description" class="desc">{{ ts.description }}</p>
    <section v-if="ts.setup?.length">
      <h5>准备测试模型</h5>
      <ol><li v-for="(s, i) in ts.setup" :key="i"><code>{{ s.tool }}</code> <span class="muted">{{ args(s.args) }}</span></li></ol>
    </section>
    <section>
      <h5>运行{{ ts.tool ? `工具 ${ts.tool}` : "" }}{{ ts.reopen ? "（运行后保存、关闭并重新打开再检查）" : "" }}</h5>
      <div v-if="inputs(ts.inputs).length" class="chips"><span v-for="x in inputs(ts.inputs)" :key="x" class="chip">{{ x }}</span></div>
      <span v-else class="muted">没有输入参数</span>
    </section>
    <section>
      <h5>检查</h5>
      <ul class="checks">
        <li v-for="(a, i) in ts.assertions" :key="i">
          {{ assertionText(a) }}<span v-for="n in a.criteria ?? []" :key="n" class="crit" :title="acceptance?.[n - 1]">标准 {{ n }}</span>
        </li>
      </ul>
    </section>
    <section v-for="(sc, i) in ts.scenarios ?? []" :key="`s${i}`">
      <h5>场景 {{ i + 1 }}：{{ sc.name }}</h5>
      <div v-if="inputs(sc.inputs).length" class="chips"><span v-for="x in inputs(sc.inputs)" :key="x" class="chip">{{ x }}</span></div>
      <ul class="checks">
        <li v-for="(a, j) in sc.assertions" :key="j">
          {{ assertionText(a) }}<span v-for="n in a.criteria ?? []" :key="n" class="crit" :title="acceptance?.[n - 1]">标准 {{ n }}</span>
        </li>
      </ul>
    </section>
    <section v-if="ts.manual_checks?.length">
      <h5>人工核对</h5>
      <ul><li v-for="(m, i) in ts.manual_checks" :key="i">标准 {{ m.criteria.join("、") }}：{{ m.how }}<span v-if="m.reason" class="muted">（{{ m.reason }}）</span></li></ul>
    </section>
  </div>
</template>

<style scoped>
.ts-view { font-size: 13.5px; line-height: 1.6; }
.gap { margin-bottom: 8px; }
.desc { margin: 0 0 4px; }
section + section, .desc + section { margin-top: 14px; }
h5 { margin: 0 0 6px; font-size: 13px; font-weight: 600; color: var(--kbe-text-2); }
ul, ol { margin: 0; padding-left: 20px; }
code { font-size: 12.5px; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; }
.chip { font-size: 12.5px; background: var(--kbe-fill-2); border-radius: 980px; padding: 1px 10px; }
.crit { margin-left: 6px; font-size: 11.5px; color: var(--kbe-accent); background: var(--kbe-accent-soft); border-radius: 980px; padding: 0 7px; }
</style>
