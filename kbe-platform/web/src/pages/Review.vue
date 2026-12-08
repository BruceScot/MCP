<script setup lang="ts">
import { onMounted, reactive, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import PageHeader from "../components/PageHeader.vue";
import { api, fmtTime, post } from "../api";
import { refreshReviewCount } from "../review";

const LANG: Record<string, string> = { catscript: "CATScript", vba: "VBA", csharp: "C#", vbnet: "VB.NET", tcjava: "Java（TC）", pyauto: "Python" };
const KIND: Record<string, string> = { case: "案例", errorfix: "修复经验", recipe: "操作配方" };

const tab = ref("pending");
const items = ref<any[]>([]);
const flagged = ref<any[]>([]);
const loading = ref(false);
const editing = reactive<Record<number, { title: string; content: string; comment: string; open: boolean }>>({});

async function load() {
  loading.value = true;
  try {
    if (tab.value === "flagged") flagged.value = await api("/api/kb/feedback/flagged");
    else items.value = await api(`/api/kb/review?status=${tab.value}`);
    for (const d of items.value) editing[d.id] ??= { title: d.title, content: d.text, comment: "", open: false };
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    loading.value = false;
  }
}
onMounted(load);
watch(tab, load);

async function decide(d: any, decision: "approve" | "reject") {
  const e = editing[d.id];
  const edited = e.open && (e.title !== d.title || e.content !== d.text);
  try {
    await post(`/api/kb/review/${d.id}`, {
      decision,
      comment: e.comment,
      ...(edited ? { title: e.title, content: e.content } : {}),
    });
    ElMessage.success(decision === "approve" ? "已采纳，开始参与检索" : "已驳回");
    refreshReviewCount();
    load();
  } catch (err: any) {
    ElMessage.error(err.status === 403 ? "只有管理员可以审核" : err.message);
  }
}
</script>

<template>
  <div class="page">
    <PageHeader title="知识审核" subtitle="任务发布后自动沉淀的案例和修复经验，经管理员采纳后才参与检索" />
    <el-tabs v-model="tab">
      <el-tab-pane label="待审核" name="pending" />
      <el-tab-pane label="已驳回" name="rejected" />
      <el-tab-pane label="需复核" name="flagged" />
    </el-tabs>

    <template v-if="tab !== 'flagged'">
      <el-empty v-if="!loading && !items.length" :description="tab === 'pending' ? '没有待审核的知识' : '没有驳回的知识'" />
      <el-card v-for="d in items" :key="d.id" v-loading="loading">
        <template #header>
          <div class="doc-head">
            <b class="doc-title" :title="d.title">{{ d.title }}</b>
            <div class="doc-meta">
              <el-tag size="small">{{ KIND[d.kind] ?? d.kind }}</el-tag>
              <el-tag v-if="d.language" size="small" type="info">{{ LANG[d.language] }}</el-tag>
              <router-link v-if="d.task_id" :to="`/tasks/${d.task_id}`">来自任务 #{{ d.task_id }}</router-link>
              <span class="muted">{{ fmtTime(d.created_at) }}</span>
            </div>
          </div>
        </template>
        <template v-if="editing[d.id]?.open">
          <el-input v-model="editing[d.id].title" style="margin-bottom: 8px" />
          <el-input v-model="editing[d.id].content" type="textarea" :rows="14" class="mono" />
        </template>
        <pre v-else class="log" style="max-height: 320px">{{ d.text }}</pre>
        <div v-if="d.similar.length" class="similar">
          <span class="muted">已在使用的相似知识：</span>
          <span v-for="x in d.similar" :key="x.doc_id" class="sim">{{ x.title }}</span>
        </div>
        <div v-if="d.review" class="muted" style="margin-top: 8px; font-size: 13px">
          {{ d.review.by }} 于 {{ fmtTime(d.review.at) }} {{ d.review.decision === "reject" ? "驳回" : "采纳" }}{{ d.review.comment ? `：${d.review.comment}` : "" }}
        </div>
        <div class="actions">
          <el-input v-model="editing[d.id].comment" placeholder="审核意见（可选）" style="flex: 1; min-width: 200px" />
          <el-button @click="editing[d.id].open = !editing[d.id].open">{{ editing[d.id].open ? "取消修改" : "修改后采纳…" }}</el-button>
          <el-button v-if="tab === 'pending'" type="danger" plain @click="decide(d, 'reject')">驳回</el-button>
          <el-button type="primary" @click="decide(d, 'approve')">采纳</el-button>
        </div>
      </el-card>
    </template>

    <el-card v-else v-loading="loading">
      <template #header><b>多次被失败任务引用的知识</b><div class="muted doc-meta">被引用 4 次以上、任务成功率不超过 35%；建议复核内容，必要时在知识库中停用</div></template>
      <el-empty v-if="!flagged.length" description="暂无" />
      <el-table v-else :data="flagged" size="small">
        <el-table-column prop="title" label="文档" min-width="180" />
        <el-table-column label="片段" min-width="260"><template #default="{ row }"><span class="muted">{{ row.text }}</span></template></el-table-column>
        <el-table-column label="引用 / 成功 / 失败" width="140"><template #default="{ row }">{{ row.stats.used }} / {{ row.stats.ok }} / {{ row.stats.fail }}</template></el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<style scoped>
.doc-head { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.doc-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.doc-meta { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; font-size: 12.5px; font-weight: 400; }
.similar { margin-top: 10px; font-size: 13px; display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.sim { background: var(--kbe-fill-2); border-radius: 980px; padding: 2px 10px; }
.actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; }
.mono :deep(textarea) { font-family: "SF Mono", Menlo, Consolas, monospace; font-size: 12.5px; }
</style>
