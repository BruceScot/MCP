<script setup lang="ts">
// What the model read from the run log after a semi-automatic test (server: workflow/designer_test.py review_log)
defineProps<{ review: { status: string; summary: string; findings?: { item: string; ok: boolean | null; evidence?: string }[]; problems?: string[] } }>();
const MARK = (ok: boolean | null) => (ok === true ? "✓" : ok === false ? "✗" : "?");
</script>

<template>
  <div class="log-review">
    <div class="sum">{{ review.summary }}</div>
    <ul v-if="review.findings?.length" class="findings">
      <li v-for="(f, i) in review.findings" :key="i" :class="f.ok === true ? 'ok' : f.ok === false ? 'bad' : 'unk'">
        <b>{{ MARK(f.ok) }}</b> {{ f.item }}<span v-if="f.evidence" class="muted">（{{ f.evidence }}）</span>
      </li>
    </ul>
    <div v-if="review.problems?.length" class="problems">
      <div class="muted">问题分析：</div>
      <ul><li v-for="(p, i) in review.problems" :key="i">{{ p }}</li></ul>
    </div>
  </div>
</template>

<style scoped>
.log-review { margin: 6px 0 10px; font-size: 13px; line-height: 1.6; }
.sum { margin-bottom: 4px; }
ul { margin: 2px 0; padding-left: 18px; }
.findings { list-style: none; padding-left: 0; }
.ok b { color: var(--el-color-success); }
.bad b { color: var(--el-color-danger); }
.unk b { color: var(--el-text-color-secondary); }
.muted { color: var(--el-text-color-secondary); }
</style>
