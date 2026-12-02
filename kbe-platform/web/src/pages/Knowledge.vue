<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { Upload } from "@element-plus/icons-vue";
import PageHeader from "../components/PageHeader.vue";
import { api, authHeaders, fmtTime, post } from "../api";

const KINDS = [
  { value: "api", label: "CATIA API" },
  { value: "funclib", label: "函数库" },
  { value: "rule", label: "规范" },
  { value: "doc", label: "文档" },
  { value: "code", label: "代码" },
  { value: "case", label: "案例" },
  { value: "errorfix", label: "修复经验" },
];
const ENRICH_KINDS = ["code", "doc", "rule", "case", "api"];
const JOB_NAMES: Record<string, string> = { embed: "补全向量", reembed: "重建全部向量", enrich: "离线增强", backfill: "补全检索词", chm: "导入 CHM 帮助" };
const kindLabel = (k: string) => KINDS.find((x) => x.value === k)?.label ?? k;

const stats = ref<any>(null);
const rag = ref<any>(null);
const docs = ref<any[]>([]);
const page = ref(1);
const PAGE_SIZE = 15;
const pagedDocs = computed(() => docs.value.slice((page.value - 1) * PAGE_SIZE, page.value * PAGE_SIZE));
const kindFilter = ref("");
const q = ref("");
const kinds = ref<string[]>([]);
const hits = ref<any[] | null>(null);
const searching = ref(false);
const apiName = ref("");
const apiResult = ref<any>(null);
const adding = ref(false);
const enrichOpen = ref(false);
const enrich = reactive({ kinds: ["code", "doc", "rule", "case"] as string[], limit: undefined as number | undefined });
const form = reactive({ kind: "rule", title: "", content: "" });
const uploadKind = ref("doc");
const headers = authHeaders();

const totalChunks = computed(() => (rag.value ? Object.values(rag.value.chunks as Record<string, number>).reduce((a, b) => a + b, 0) : 0));
const totalEnriched = computed(() => (rag.value ? Object.values(rag.value.enriched as Record<string, number>).reduce((a, b) => a + b, 0) : 0));
const running = computed(() => (rag.value?.jobs ?? []).some((j: any) => j.state === "running"));
const docCount = computed(() => (stats.value ? Object.values(stats.value.docs as Record<string, number>).reduce((a, b) => a + b, 0) : 0));

async function loadRag() {
  rag.value = await api("/api/kb/rag");
}
function load() {
  api("/api/kb/stats").then((r) => (stats.value = r)).catch((e) => ElMessage.error(e.message));
  api<any[]>(`/api/kb/docs${kindFilter.value ? `?kind=${kindFilter.value}` : ""}`).then((r) => (docs.value = r));
  loadRag().catch(() => undefined);
}
let timer = 0;
onMounted(() => {
  load();
  timer = window.setInterval(() => { if (running.value) { loadRag(); } }, 2000);
});
onBeforeUnmount(() => clearInterval(timer));
watch(kindFilter, () => { page.value = 1; load(); });
watch(running, (now, before) => { if (before && !now) load(); });

async function search() {
  if (!q.value.trim()) return;
  searching.value = true;
  try {
    hits.value = await api(`/api/kb/search?q=${encodeURIComponent(q.value)}&k=10${kinds.value.length ? `&kinds=${kinds.value.join(",")}` : ""}`);
  } finally {
    searching.value = false;
  }
}
async function lookup() {
  if (apiName.value.trim()) apiResult.value = await api(`/api/kb/api/${encodeURIComponent(apiName.value.trim())}`);
}
async function startJob(type: string, extra: any = {}) {
  try {
    await post("/api/kb/jobs", { type, ...extra });
    ElMessage.success(`已开始：${JOB_NAMES[type]}`);
    enrichOpen.value = false;
    loadRag();
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
async function reembed() {
  await ElMessageBox.confirm("将用当前向量模型重新计算全部片段的向量，期间检索照常可用。", "重建全部向量", { type: "warning" });
  startJob("reembed");
}
async function toggle(d: any) {
  await api(`/api/kb/docs/${d.id}`, { method: "PATCH", body: JSON.stringify({ enabled: !d.enabled }) });
  load();
}
async function del(d: any) {
  await ElMessageBox.confirm(`删除「${d.title}」？`, "删除知识", { type: "warning" });
  await api(`/api/kb/docs/${d.id}`, { method: "DELETE" });
  load();
}
async function addDoc() {
  try {
    await post("/api/kb/docs", form);
    adding.value = false;
    Object.assign(form, { title: "", content: "" });
    load();
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
const uploaded = (msg: string) => () => { ElMessage.success(msg); load(); };
const failed = (err: any) => {
  let msg = "上传失败";
  try { msg = JSON.parse(err.message).detail ?? msg; } catch { /* keep generic */ }
  ElMessage.error(msg);
};
const pct = (j: any) => (j.total ? Math.round((100 * j.done) / j.total) : j.state === "done" ? 100 : 0);
const jobResult = (j: any) => (j.state === "failed" ? j.message.split("\n")[0] : j.result ? Object.entries(j.result).map(([k, v]) => `${k} ${Array.isArray(v) ? v.length : v}`).join(" · ") : "");
</script>

<template>
  <div class="page">
    <PageHeader title="知识库" subtitle="CATIA API、函数库、规范、历史代码和自动沉淀的经验；平台生成代码时从这里检索资料" />

    <el-card v-if="rag">
      <template #header>
        <div class="toolbar">
          <span>检索管道</span>
          <span style="display: flex; gap: 8px; flex-wrap: wrap">
            <el-button v-if="rag.embedding.provider !== 'none'" :disabled="running" @click="startJob('embed')">补全向量</el-button>
            <el-button v-if="rag.embedding.provider !== 'none'" :disabled="running" @click="reembed">重建全部向量</el-button>
            <el-button :disabled="running" @click="enrichOpen = true">离线增强…</el-button>
            <el-upload action="/api/kb/import-chm" name="file" :headers="headers" :show-file-list="false" accept=".chm"
              :on-success="uploaded('CHM 已上传，正在后台导入')" :on-error="failed">
              <el-button type="primary" :disabled="running">导入 CHM 帮助</el-button>
            </el-upload>
          </span>
        </div>
      </template>
      <div class="grid-tiles">
        <div class="tile">
          <div class="label">关键词检索</div>
          <div class="value">BM25</div>
          <div class="hint">{{ rag.keyword.engine === "jieba" ? "jieba 中文分词" : "字符二元组" }} · {{ rag.keyword.indexed_chunks }} 片段 · {{ rag.keyword.terms }} 词</div>
        </div>
        <div class="tile">
          <div class="label">向量检索</div>
          <div class="value">{{ rag.embedding.provider === "none" ? "未启用" : rag.embedding.model }}</div>
          <div class="hint">
            <template v-if="rag.embedding.provider === 'none'">在 kbe-local.toml 的 [rag] 中启用</template>
            <template v-else>{{ rag.embedding.dim }} 维 · 缺少向量 {{ rag.embedding.missing }}<span v-if="rag.embedding.model_changed" style="color: var(--kbe-orange)"> · 模型已变更，需重建</span></template>
          </div>
        </div>
        <div class="tile">
          <div class="label">重排</div>
          <div class="value">{{ ({ none: "未启用", openai: "重排模型", llm: "大模型" } as any)[rag.rerank.provider] }}</div>
          <div class="hint">{{ rag.rerank.provider === "openai" ? rag.rerank.model : "查询扩展：" + rag.query_expansion }}</div>
        </div>
        <div class="tile">
          <div class="label">离线增强</div>
          <div class="value">{{ totalEnriched }} / {{ totalChunks }}</div>
          <div class="hint">{{ Object.entries(rag.enriched).map(([k, v]) => `${kindLabel(k)} ${v}`).join(" · ") || "尚未增强" }}</div>
        </div>
      </div>
      <div v-if="rag.jobs.length" style="margin-top: 16px">
        <div v-for="j in rag.jobs.slice(0, 5)" :key="j.id" class="job">
          <span class="job-name">{{ JOB_NAMES[j.type] ?? j.type }}</span>
          <el-progress :percentage="pct(j)" :status="j.state === 'failed' ? 'exception' : j.state === 'done' ? 'success' : undefined" :stroke-width="8" style="flex: 1" />
          <span class="muted job-info">{{ j.total ? `${j.done}/${j.total}` : "" }} {{ jobResult(j) }}</span>
        </div>
      </div>
    </el-card>

    <el-row :gutter="20">
      <el-col :xs="24" :lg="14" style="margin-bottom: 20px">
        <el-card>
          <template #header>检索测试</template>
          <div style="display: flex; gap: 8px">
            <el-input v-model="q" placeholder="例如：在几何集中创建点 / AddNewPointCoord" @keyup.enter="search" />
            <el-button type="primary" :loading="searching" @click="search">检索</el-button>
          </div>
          <el-checkbox-group v-model="kinds" style="margin-top: 10px">
            <el-checkbox v-for="k in KINDS" :key="k.value" :value="k.value">{{ k.label }}</el-checkbox>
          </el-checkbox-group>
          <template v-if="hits">
            <el-empty v-if="!hits.length" description="没有结果" />
            <div v-for="(h, i) in hits" :key="i" class="hit">
              <div><el-tag size="small">{{ kindLabel(h.kind) }}</el-tag> <b>{{ h.title }}</b> <span class="muted">{{ h.score.toFixed(4) }}</span></div>
              <pre class="log" style="max-height: 120px">{{ h.text.slice(0, 600) }}</pre>
            </div>
          </template>
        </el-card>
      </el-col>
      <el-col :xs="24" :lg="10" style="margin-bottom: 20px">
        <el-card>
          <template #header>API 查询</template>
          <div style="display: flex; gap: 8px">
            <el-input v-model="apiName" placeholder="HybridShapeFactory 或 Part.Update" @keyup.enter="lookup" />
            <el-button @click="lookup">查询</el-button>
          </div>
          <div class="muted" style="margin-top: 10px; font-size: 13px">
            API 库：{{ stats?.api ? `${stats.api.interfaces} 个接口 / ${stats.api.members} 个成员` : "-" }} ·
            <span :style="{ color: stats?.api?.complete ? 'var(--kbe-green)' : 'var(--kbe-orange)' }">{{ stats?.api?.complete ? "R34 类型库（完整）" : "内置样例（不完整）" }}</span>
          </div>
          <div v-if="apiResult" style="margin-top: 8px; max-height: 360px; overflow: auto">
            <p v-if="apiResult.interface">接口 <b>{{ apiResult.interface }}</b><span v-if="apiResult.bases?.length">，继承自 {{ apiResult.bases.join(" → ") }}</span></p>
            <div v-for="m in apiResult.members ?? []" :key="m.signature" style="margin-bottom: 4px">
              <code>{{ m.signature }}</code><div v-if="m.doc" class="muted" style="font-size: 12px">{{ m.doc }}</div>
            </div>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <el-card>
      <template #header>
        <div class="toolbar">
          <span>文档 <span class="muted" style="font-weight: 400">{{ docCount }}</span></span>
          <span style="display: flex; gap: 8px; flex-wrap: wrap">
            <el-select v-model="kindFilter" clearable placeholder="全部类型" style="width: 120px"><el-option v-for="k in KINDS" :key="k.value" :value="k.value" :label="k.label" /></el-select>
            <el-button @click="adding = true">新增文本</el-button>
            <el-select v-model="uploadKind" style="width: 100px"><el-option v-for="k in KINDS.filter((x) => x.value !== 'api')" :key="k.value" :value="k.value" :label="k.label" /></el-select>
            <el-upload :action="`/api/kb/upload?kind=${uploadKind}`" name="file" :headers="headers" :show-file-list="false" multiple
              accept=".md,.txt,.html,.htm,.docx,.pdf,.bas,.catscript,.catvbs,.cs,.vb" :on-success="uploaded('已入库')" :on-error="failed">
              <el-button :icon="Upload">上传文件</el-button>
            </el-upload>
            <el-upload action="/api/kb/import-api" name="file" :headers="headers" :show-file-list="false" accept=".json"
              :on-success="uploaded('API 已导入')" :on-error="failed">
              <el-button>导入 API 库</el-button>
            </el-upload>
          </span>
        </div>
      </template>
      <el-table :data="pagedDocs" size="small">
        <el-table-column label="类型" width="100"><template #default="{ row }"><el-tag size="small">{{ kindLabel(row.kind) }}</el-tag></template></el-table-column>
        <el-table-column prop="title" label="标题" min-width="200" />
        <el-table-column label="来源" width="90"><template #default="{ row }">{{ ({ auto: "自动沉淀", import: "导入", manual: "手工" } as any)[row.origin] ?? row.origin }}</template></el-table-column>
        <el-table-column prop="chunks" label="片段" width="70" />
        <el-table-column label="启用" width="70"><template #default="{ row }"><el-switch :model-value="row.enabled" size="small" @change="toggle(row)" /></template></el-table-column>
        <el-table-column label="时间" width="170"><template #default="{ row }">{{ fmtTime(row.created_at) }}</template></el-table-column>
        <el-table-column width="80"><template #default="{ row }"><el-button v-if="row.kind !== 'api'" size="small" type="danger" plain @click="del(row)">删除</el-button></template></el-table-column>
      </el-table>
      <el-pagination v-if="docs.length > PAGE_SIZE" v-model:current-page="page" :page-size="PAGE_SIZE" :total="docs.length"
        layout="prev, pager, next" small background style="margin-top: 14px; justify-content: flex-end" />
    </el-card>

    <el-dialog v-model="enrichOpen" title="离线增强" width="min(560px, 94vw)">
      <p class="muted" style="margin-top: 0">
        用当前配置的大模型为每个片段生成中文摘要、可能的提问、关键词和用到的 API，并写入索引和向量，让中文提问能检索到英文资料和代码。
        每个片段调用一次大模型，只处理尚未增强的片段，可以随时中断后继续。
      </p>
      <el-form label-position="top">
        <el-form-item label="资料类型">
          <el-checkbox-group v-model="enrich.kinds"><el-checkbox v-for="k in ENRICH_KINDS" :key="k" :value="k">{{ kindLabel(k) }}</el-checkbox></el-checkbox-group>
        </el-form-item>
        <el-form-item label="本次最多处理（留空 = 全部）"><el-input-number v-model="enrich.limit" :min="1" :step="100" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="enrichOpen = false">取消</el-button>
        <el-button type="primary" :disabled="!enrich.kinds.length" @click="startJob('enrich', { kinds: enrich.kinds, limit: enrich.limit })">开始</el-button>
      </template>
    </el-dialog>
    <el-dialog v-model="adding" title="新增知识" width="min(760px, 94vw)">
      <el-form label-position="top">
        <el-form-item label="类型"><el-select v-model="form.kind"><el-option v-for="k in KINDS.filter((x) => x.value !== 'api')" :key="k.value" :value="k.value" :label="k.label" /></el-select></el-form-item>
        <el-form-item label="标题" required><el-input v-model="form.title" /></el-form-item>
        <el-form-item label="内容（Markdown；代码请选择“代码”类型）" required><el-input v-model="form.content" type="textarea" :rows="10" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="adding = false">取消</el-button><el-button type="primary" @click="addDoc">保存</el-button></template>
    </el-dialog>
  </div>
</template>

<style scoped>
.job { display: flex; align-items: center; gap: 12px; padding: 6px 0; }
.job-name { width: 110px; flex: none; font-weight: 500; font-size: 13px; }
.job-info { width: 260px; flex: none; font-size: 12px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.hit { border-top: 1px solid var(--kbe-sep); padding: 10px 0; }
@media (max-width: 768px) { .job { flex-wrap: wrap; } .job-info { width: 100%; } }
</style>
