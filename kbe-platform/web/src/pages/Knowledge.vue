<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { Upload } from "@element-plus/icons-vue";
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
const kindLabel = (k: string) => KINDS.find((x) => x.value === k)?.label ?? k;
const stats = ref<any>(null);
const docs = ref<any[]>([]);
const kindFilter = ref("");
const q = ref("");
const kinds = ref<string[]>([]);
const hits = ref<any[] | null>(null);
const apiName = ref("");
const apiResult = ref<any>(null);
const adding = ref(false);
const form = reactive({ kind: "rule", title: "", content: "" });
const headers = authHeaders();
const docCount = computed(() => (stats.value ? Object.values(stats.value.docs as Record<string, number>).reduce((a, b) => a + b, 0) : 0));

const load = () => {
  api("/api/kb/stats").then((r) => (stats.value = r)).catch((e) => ElMessage.error(e.message));
  api<any[]>(`/api/kb/docs${kindFilter.value ? `?kind=${kindFilter.value}` : ""}`).then((r) => (docs.value = r));
};
onMounted(load);
watch(kindFilter, load);

async function search() {
  if (!q.value.trim()) return;
  hits.value = await api(`/api/kb/search?q=${encodeURIComponent(q.value)}&k=10${kinds.value.length ? `&kinds=${kinds.value.join(",")}` : ""}`);
}
async function lookup() {
  if (apiName.value.trim()) apiResult.value = await api(`/api/kb/api/${encodeURIComponent(apiName.value.trim())}`);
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
const failed = () => ElMessage.error("上传失败");
</script>

<template>
  <div class="page">
    <el-card>
      <el-row :gutter="16">
        <el-col :xs="12" :md="6"><el-statistic title="文档" :value="docCount" /></el-col>
        <el-col :xs="12" :md="6"><el-statistic title="检索片段" :value="stats?.chunks ?? 0" /></el-col>
        <el-col :xs="12" :md="6"><div class="muted" style="font-size: 12px">API 接口 / 成员</div><div style="font-size: 22px">{{ stats?.api ? `${stats.api.interfaces} / ${stats.api.members}` : "-" }}</div></el-col>
        <el-col :xs="12" :md="6"><div class="muted" style="font-size: 12px">API 来源</div><div style="font-size: 16px; margin-top: 4px">{{ stats?.api?.complete ? "R34 类型库（完整）" : "样例（不完整）" }}</div></el-col>
      </el-row>
      <el-alert v-if="stats?.api && !stats.api.complete" type="warning" :closable="false" style="margin-top: 12px"
        title="当前使用内置的 API 样例。请在装有 CATIA 的电脑上运行 kbe-admin export-typelib，再在下方导入，以启用严格的 API 校验。" />
    </el-card>

    <el-row :gutter="16">
      <el-col :xs="24" :lg="14">
        <el-card>
          <template #header><b>检索测试</b></template>
          <div style="display: flex; gap: 8px">
            <el-input v-model="q" placeholder="例如：在几何集中创建点 / AddNewPointCoord" @keyup.enter="search" />
            <el-button type="primary" @click="search">检索</el-button>
          </div>
          <el-checkbox-group v-model="kinds" style="margin-top: 8px">
            <el-checkbox v-for="k in KINDS" :key="k.value" :value="k.value">{{ k.label }}</el-checkbox>
          </el-checkbox-group>
          <template v-if="hits">
            <el-empty v-if="!hits.length" description="没有结果" />
            <div v-for="h in hits" :key="h.chunk_id + h.title" style="border-top: 1px solid var(--el-border-color-lighter); padding: 8px 0">
              <el-tag size="small">{{ kindLabel(h.kind) }}</el-tag> <b>{{ h.title }}</b> <span class="muted">{{ h.score.toFixed(4) }}</span>
              <pre class="log" style="max-height: 120px">{{ h.text.slice(0, 600) }}</pre>
            </div>
          </template>
        </el-card>
      </el-col>
      <el-col :xs="24" :lg="10">
        <el-card>
          <template #header><b>API 查询</b></template>
          <div style="display: flex; gap: 8px">
            <el-input v-model="apiName" placeholder="HybridShapeFactory 或 Part.Update" @keyup.enter="lookup" />
            <el-button @click="lookup">查询</el-button>
          </div>
          <div v-if="apiResult" style="margin-top: 8px; max-height: 380px; overflow: auto">
            <p v-if="apiResult.interface">接口 <b>{{ apiResult.interface }}</b><span v-if="apiResult.bases?.length">，继承自 {{ apiResult.bases.join(" → ") }}</span><span v-if="apiResult.derived?.length">，派生：{{ apiResult.derived.join("、") }}</span></p>
            <div v-for="m in apiResult.members ?? []" :key="m.signature"><code>{{ m.signature }}</code></div>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <el-card>
      <template #header>
        <div class="toolbar">
          <b>文档</b>
          <span style="display: flex; gap: 8px; flex-wrap: wrap">
            <el-select v-model="kindFilter" clearable placeholder="类型" style="width: 120px"><el-option v-for="k in KINDS" :key="k.value" :value="k.value" :label="k.label" /></el-select>
            <el-button @click="adding = true">新增文本</el-button>
            <el-upload action="/api/kb/upload" name="file" :headers="headers" :show-file-list="false" multiple :on-success="uploaded('已入库')" :on-error="failed">
              <el-button :icon="Upload">上传文件（.md .txt .html .bas .cs .vb .CATScript）</el-button>
            </el-upload>
            <el-upload action="/api/kb/import-api" name="file" :headers="headers" :show-file-list="false" accept=".json" :on-success="uploaded('API 已导入')" :on-error="failed">
              <el-button>导入 API（类型库 JSON）</el-button>
            </el-upload>
          </span>
        </div>
      </template>
      <el-table :data="docs" size="small">
        <el-table-column label="类型" width="100"><template #default="{ row }"><el-tag size="small">{{ kindLabel(row.kind) }}</el-tag></template></el-table-column>
        <el-table-column prop="title" label="标题" min-width="200" />
        <el-table-column label="来源" width="90"><template #default="{ row }">{{ { auto: "自动沉淀", import: "导入", manual: "手工" }[row.origin as string] ?? row.origin }}</template></el-table-column>
        <el-table-column prop="chunks" label="片段" width="70" />
        <el-table-column label="启用" width="70"><template #default="{ row }"><el-switch :model-value="row.enabled" size="small" @change="toggle(row)" /></template></el-table-column>
        <el-table-column label="时间" width="170"><template #default="{ row }">{{ fmtTime(row.created_at) }}</template></el-table-column>
        <el-table-column width="80"><template #default="{ row }"><el-button v-if="row.kind !== 'api'" size="small" type="danger" plain @click="del(row)">删除</el-button></template></el-table-column>
      </el-table>
    </el-card>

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
