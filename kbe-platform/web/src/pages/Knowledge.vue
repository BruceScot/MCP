<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { Upload } from "@element-plus/icons-vue";
import PageHeader from "../components/PageHeader.vue";
import { api, authHeaders, fmtTime, post, STACKS } from "../api";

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
const JOB_NAMES: Record<string, string> = {
  embed: "补全向量", reembed: "重建全部向量", sparse: "计算稀疏向量", enrich: "离线增强", backfill: "补全检索词", retokenize: "重新分词", chm: "导入 CHM 帮助",
};
const LANGS = [
  { value: "catscript", label: "CATScript" },
  { value: "vba", label: "VBA" },
  { value: "csharp", label: "C#" },
  { value: "vbnet", label: "VB.NET" },
  { value: "tcjava", label: "Java（TC）" },
];
// knowledge of every stack, or shared by all ("common"); NULL in the database = CATIA
const KB_STACKS = [...STACKS.map((s) => ({ value: s.value, label: s.label })), { value: "common", label: "通用" }];
const langLabel = (l: string | null) => LANGS.find((x) => x.value === l)?.label ?? "";
const AUTHORITY = ["自动沉淀（未审核）", "一般资料", "已审核 / 已发布", "官方规范"];
const STATUS: Record<string, { label: string; type: string }> = {
  approved: { label: "生效", type: "success" },
  pending: { label: "待审核", type: "warning" },
  rejected: { label: "已驳回", type: "info" },
};
const kindLabel = (k: string) => KINDS.find((x) => x.value === k)?.label ?? k;

const stats = ref<any>(null);
const rag = ref<any>(null);
const docs = ref<any[]>([]);
const page = ref(1);
const PAGE_SIZE = 15;
const pagedDocs = computed(() => docs.value.slice((page.value - 1) * PAGE_SIZE, page.value * PAGE_SIZE));
const kindFilter = ref("");
const statusFilter = ref("");
const searchLang = ref("");
const searchStack = ref("catia");
const stackFilter = ref("");
const uploadStack = ref("catia");
const glossary = ref<any>(null);
const term = reactive({ zh: "", en: "" });
const glossaryOpen = ref(false);
const q = ref("");
const kinds = ref<string[]>([]);
const hits = ref<any[] | null>(null);
const searching = ref(false);
const apiName = ref("");
const apiResult = ref<any>(null);
const adding = ref(false);
const enrichOpen = ref(false);
const enrich = reactive({ kinds: ["code", "doc", "rule", "case"] as string[], limit: undefined as number | undefined });
const form = reactive({ kind: "rule", title: "", content: "", stack: "catia" });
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
  const params = new URLSearchParams({ limit: "2000" });
  if (kindFilter.value) params.set("kind", kindFilter.value);
  if (statusFilter.value) params.set("status", statusFilter.value);
  if (stackFilter.value) params.set("stack", stackFilter.value);
  api<any[]>(`/api/kb/docs?${params}`).then((r) => (docs.value = r));
  loadRag().catch(() => undefined);
  api("/api/kb/glossary").then((r) => (glossary.value = r)).catch(() => undefined);
}
let timer = 0;
onMounted(() => {
  load();
  timer = window.setInterval(() => { if (running.value) { loadRag(); } }, 2000);
});
onBeforeUnmount(() => clearInterval(timer));
watch([kindFilter, statusFilter, stackFilter], () => { page.value = 1; load(); });
watch(running, (now, before) => { if (before && !now) load(); });

async function search() {
  if (!q.value.trim()) return;
  searching.value = true;
  try {
    const params = new URLSearchParams({ q: q.value, k: "10" });
    if (kinds.value.length) params.set("kinds", kinds.value.join(","));
    if (searchLang.value) params.set("language", searchLang.value);
    if (searchStack.value) params.set("stack", searchStack.value);
    hits.value = await api(`/api/kb/search?${params}`);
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
async function patchDoc(d: any, body: any) {
  try {
    await api(`/api/kb/docs/${d.id}`, { method: "PATCH", body: JSON.stringify(body) });
  } catch (e: any) {
    ElMessage.error(e.message);
  }
  load();
}
const toggle = (d: any) => patchDoc(d, { enabled: !d.enabled });
async function saveTerm(zh: string, en: string[]) {
  try {
    glossary.value = await api("/api/kb/glossary/terms", { method: "PUT", body: JSON.stringify({ zh, en }) });
    ElMessage.success(`已加入术语：${zh} → ${en.join(", ")}（新入库的资料立即生效；已有资料请“重新分词”）`);
  } catch (e: any) {
    ElMessage.error(e.status === 403 ? "只有管理员可以修改术语表" : e.message);
  }
}
async function addTerm() {
  const en = term.en.split(/[,，\s]+/).filter(Boolean);
  if (!term.zh.trim() || !en.length) return;
  await saveTerm(term.zh.trim(), en);
  Object.assign(term, { zh: "", en: "" });
}
async function glossaryCall(path: string, method = "POST") {
  try {
    glossary.value = await api(path, { method });
  } catch (e: any) {
    ElMessage.error(e.status === 403 ? "只有管理员可以修改术语表" : e.message);
  }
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
            <el-button v-if="rag.sparse.provider !== 'none'" :disabled="running" @click="startJob('sparse')">补全稀疏向量</el-button>
            <el-button :disabled="running" @click="enrichOpen = true">离线增强…</el-button>
            <el-button @click="glossaryOpen = true">术语表…</el-button>
            <el-upload action="/api/kb/import-chm" name="file" :headers="headers" :show-file-list="false" accept=".chm"
              :on-success="uploaded('CHM 已上传，正在后台导入')" :on-error="failed">
              <el-button type="primary" :disabled="running">导入 CHM 帮助</el-button>
            </el-upload>
          </span>
        </div>
      </template>
      <div class="grid-tiles rag-tiles">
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
          <div class="label">稀疏向量</div>
          <div class="value">{{ rag.sparse.provider === "none" ? "未启用" : "BGE-M3" }}</div>
          <div class="hint">{{ rag.sparse.provider === "none" ? "[rag] sparse = true" : `${rag.sparse.indexed_chunks} 片段` }}</div>
        </div>
        <div class="tile">
          <div class="label">知识审核</div>
          <div class="value">{{ rag.docs_by_status.pending ?? 0 }} 待审核</div>
          <div class="hint"><router-link to="/review">去审核</router-link> · 已驳回 {{ rag.docs_by_status.rejected ?? 0 }}</div>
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
          <div style="display: flex; flex-wrap: wrap; gap: 8px 16px; align-items: center; margin-top: 10px">
            <el-checkbox-group v-model="kinds">
              <el-checkbox v-for="k in KINDS" :key="k.value" :value="k.value">{{ k.label }}</el-checkbox>
            </el-checkbox-group>
            <el-select v-model="searchStack" clearable placeholder="全部技术栈" style="width: 130px">
              <el-option v-for="s in STACKS" :key="s.value" :value="s.value" :label="s.label" />
            </el-select>
            <el-select v-model="searchLang" clearable placeholder="任务语言（可选）" style="width: 150px">
              <el-option v-for="l in LANGS" :key="l.value" :value="l.value" :label="l.label" />
            </el-select>
          </div>
          <template v-if="hits">
            <el-empty v-if="!hits.length" description="没有结果" />
            <div v-for="(h, i) in hits" :key="i" class="hit">
              <div>
                <el-tag size="small">{{ kindLabel(h.kind) }}</el-tag>
                <el-tag v-if="h.language" size="small" type="info" style="margin-left: 4px">{{ langLabel(h.language) }}</el-tag>
                <el-tag v-if="h.source !== 'kb'" size="small" type="warning" style="margin-left: 4px">企业知识库</el-tag>
                <b style="margin-left: 6px">{{ h.title }}</b>
                <span class="muted"> {{ h.score.toFixed(4) }} · {{ AUTHORITY[h.authority] }}<template v-if="h.merged.length"> · 合并 {{ h.merged.length + 1 }} 条</template></span>
              </div>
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
          <span class="group">
            <el-select v-model="kindFilter" clearable placeholder="全部类型" style="width: 120px"><el-option v-for="k in KINDS" :key="k.value" :value="k.value" :label="k.label" /></el-select>
            <el-select v-model="stackFilter" clearable placeholder="全部技术栈" style="width: 120px"><el-option v-for="s in KB_STACKS" :key="s.value" :value="s.value" :label="s.label" /></el-select>
            <el-select v-model="statusFilter" clearable placeholder="全部状态" style="width: 110px"><el-option v-for="(v, k) in STATUS" :key="k" :value="k" :label="v.label" /></el-select>
          </span>
        </div>
      </template>
      <div class="add-bar">
        <span class="add-label">添加到知识库</span>
        <el-button @click="adding = true">新增文本</el-button>
        <span class="upload-group" title="上传的文件归入这里选择的技术栈和类型">
          <el-select v-model="uploadStack" style="width: 120px"><el-option v-for="s in KB_STACKS" :key="s.value" :value="s.value" :label="s.label" /></el-select>
          <el-select v-model="uploadKind" style="width: 100px"><el-option v-for="k in KINDS.filter((x) => x.value !== 'api')" :key="k.value" :value="k.value" :label="k.label" /></el-select>
          <el-upload :action="`/api/kb/upload?kind=${uploadKind}&stack=${uploadStack}`" name="file" :headers="headers" :show-file-list="false" multiple
            accept=".md,.txt,.html,.htm,.docx,.pdf,.bas,.catscript,.catvbs,.cs,.vb,.java" :on-success="uploaded('已入库')" :on-error="failed">
            <el-button :icon="Upload">上传文件</el-button>
          </el-upload>
        </span>
        <el-upload action="/api/kb/import-api" name="file" :headers="headers" :show-file-list="false" accept=".json"
          :on-success="uploaded('API 已导入')" :on-error="failed">
          <el-button>导入 API 库</el-button>
        </el-upload>
      </div>
      <el-table :data="pagedDocs" size="small">
        <el-table-column label="类型" width="100"><template #default="{ row }"><el-tag size="small">{{ kindLabel(row.kind) }}</el-tag></template></el-table-column>
        <el-table-column prop="title" label="标题" min-width="200" />
        <el-table-column label="来源" width="90"><template #default="{ row }">{{ ({ auto: "自动沉淀", import: "导入", manual: "手工" } as any)[row.origin] ?? row.origin }}</template></el-table-column>
        <el-table-column label="状态" width="86"><template #default="{ row }"><el-tag size="small" :type="STATUS[row.status]?.type">{{ STATUS[row.status]?.label ?? row.status }}</el-tag></template></el-table-column>
        <el-table-column label="技术栈" width="120">
          <template #default="{ row }">
            <el-select :model-value="row.stack" size="small" @change="(v: string) => patchDoc(row, { stack: v })">
              <el-option v-for="s in KB_STACKS" :key="s.value" :value="s.value" :label="s.label" />
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="语言" width="120">
          <template #default="{ row }">
            <el-select :model-value="row.language ?? '-'" size="small" @change="(v: string) => patchDoc(row, { language: v === '-' ? '' : v })">
              <el-option value="-" label="不区分" /><el-option v-for="l in LANGS" :key="l.value" :value="l.value" :label="l.label" />
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="权威度" width="150">
          <template #default="{ row }">
            <el-select :model-value="row.authority" size="small" @change="(v: number) => patchDoc(row, { authority: v })">
              <el-option v-for="(a, i) in AUTHORITY" :key="i" :value="i" :label="a" />
            </el-select>
          </template>
        </el-table-column>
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
    <el-dialog v-model="glossaryOpen" title="中英文术语表" width="min(820px, 94vw)">
      <p class="muted" style="margin-top: 0">
        查询中出现左边的中文词时，自动加上右边的英文词参与关键词检索；CATIA API 名也会反向标注这些中文词。
        内置 {{ Object.keys(glossary?.builtin ?? {}).length }} 条，自定义 {{ Object.keys(glossary?.custom ?? {}).length }} 条。
        修改后，新入库的资料立即生效；已有资料需要“重新分词”。
      </p>
      <div style="display: flex; gap: 8px; flex-wrap: wrap">
        <el-input v-model="term.zh" placeholder="中文术语，如 焊点" style="width: 160px" />
        <el-input v-model="term.en" placeholder="英文检索词，逗号分隔，如 spotweld, weld" style="flex: 1; min-width: 220px" @keyup.enter="addTerm" />
        <el-button type="primary" @click="addTerm">添加</el-button>
        <el-button :disabled="running" @click="startJob('retokenize')">重新分词</el-button>
      </div>
      <h4>候选术语 <span class="muted" style="font-weight: 400">从离线增强结果和 API 说明中统计得到，采纳后生效</span>
        <el-button size="small" style="margin-left: 8px" @click="glossaryCall('/api/kb/glossary/mine')">重新挖掘</el-button></h4>
      <el-empty v-if="!glossary?.candidates?.length" description="暂无候选（先做离线增强或导入 CHM 帮助）" :image-size="60" />
      <el-table v-else :data="glossary.candidates" size="small" max-height="240">
        <el-table-column prop="zh" label="中文" width="120" />
        <el-table-column label="英文" min-width="180"><template #default="{ row }">{{ row.en.join(", ") }}<span v-if="row.existing.length" class="muted">（已有 {{ row.existing.join(", ") }}）</span></template></el-table-column>
        <el-table-column label="关联度 / 共现" width="120"><template #default="{ row }">{{ row.score }} / {{ row.support }}</template></el-table-column>
        <el-table-column width="150"><template #default="{ row }">
          <el-button size="small" type="primary" plain @click="saveTerm(row.zh, [...row.existing, ...row.en])">采纳</el-button>
          <el-button size="small" @click="glossaryCall(`/api/kb/glossary/candidates/${encodeURIComponent(row.zh)}/dismiss`)">忽略</el-button>
        </template></el-table-column>
      </el-table>
      <h4>自定义术语</h4>
      <div class="terms">
        <span v-for="(en, zh) in glossary?.custom ?? {}" :key="zh" class="term">{{ zh }} → {{ en.join(", ") }}
          <el-button link size="small" @click="glossaryCall(`/api/kb/glossary/terms/${encodeURIComponent(zh)}`, 'DELETE')">✕</el-button></span>
        <span v-if="!Object.keys(glossary?.custom ?? {}).length" class="muted">暂无</span>
      </div>
      <h4>内置术语 <span class="muted" style="font-weight: 400">assets/glossary.json；点 ✕ 可停用</span></h4>
      <div class="terms">
        <span v-for="(en, zh) in glossary?.builtin ?? {}" :key="zh" class="term">{{ zh }} → {{ en.join(", ") }}
          <el-button link size="small" @click="glossaryCall(`/api/kb/glossary/terms/${encodeURIComponent(zh)}`, 'DELETE')">✕</el-button></span>
      </div>
    </el-dialog>
    <el-dialog v-model="adding" title="新增知识" width="min(760px, 94vw)">
      <el-form label-position="top">
        <el-form-item label="技术栈"><el-select v-model="form.stack"><el-option v-for="s in KB_STACKS" :key="s.value" :value="s.value" :label="s.label" /></el-select></el-form-item>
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
.terms { display: flex; flex-wrap: wrap; gap: 6px; max-height: 200px; overflow: auto; }
.term { background: var(--kbe-fill-2); border-radius: 980px; padding: 2px 4px 2px 10px; font-size: 12.5px; }
.rag-tiles { grid-template-columns: repeat(3, 1fr); }
.group { display: flex; gap: 8px; flex-wrap: wrap; }
.add-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 10px 12px; margin-bottom: 12px; border-radius: 12px; background: var(--kbe-fill-2); }
.add-label { font-size: 13px; color: var(--kbe-text-2); margin-right: 4px; }
.upload-group { display: inline-flex; gap: 6px; align-items: center; padding-left: 8px; border-left: 1px solid var(--kbe-sep); }
@media (max-width: 768px) { .job { flex-wrap: wrap; } .job-info { width: 100%; } .rag-tiles { grid-template-columns: repeat(2, 1fr); } .upload-group { flex-wrap: wrap; border-left: 0; padding-left: 0; } }
</style>
