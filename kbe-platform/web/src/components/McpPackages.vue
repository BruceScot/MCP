<script setup lang="ts">
// catia-mcp packages (compiled builds) and their rollout to the connected nodes.
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, fmtTime, post, type TagType } from "../api";

const STATE: Record<string, { type: TagType; text: string }> = {
  ok: { type: "success", text: "已是最新" },
  waiting: { type: "warning", text: "等待 CATIA 空闲" },
  installing: { type: "primary", text: "正在更新" },
  failed: { type: "danger", text: "更新失败" },
  none: { type: "info", text: "无可用版本" },
  skipped: { type: "info", text: "不下发" },
  unknown: { type: "info", text: "-" },
};

const data = ref<any>({ admin: false, server_only: false, packages: [], nodes: [] });
const uploading = ref(false);
const fileInput = ref<HTMLInputElement | null>(null);
const load = () => api("/api/mcp-packages").then((r) => (data.value = r)).catch(() => undefined);
let timer = 0;
onMounted(() => { load(); timer = window.setInterval(load, 3000); });
onBeforeUnmount(() => clearInterval(timer));

const mb = (n: number) => `${(n / 1048576).toFixed(1)} MB`;
const tag = (s: string) => (s === "source" ? "源码（仅测试）" : s.replace(/^\./, "").replace(/\.(pyd|so)$/, ""));
const nodesOf = computed(() => data.value.nodes);

async function upload(e: Event) {
  const f = (e.target as HTMLInputElement).files?.[0];
  if (!f) return;
  uploading.value = true;
  try {
    const form = new FormData();
    form.append("file", f);
    const r = await api("/api/mcp-packages", { method: "POST", body: form });
    ElMessage.success(`已上传 ${r.version}（${r.tools} 个工具），点“发布”下发到执行节点`);
    load();
  } catch (err: any) {
    ElMessage.error(err.message);
  } finally {
    uploading.value = false;
    if (fileInput.value) fileInput.value.value = "";
  }
}

async function publish(p: any) {
  const warn = p.compiled ? "" : "这是源码包，设计师电脑上能看到 catia-mcp 代码，只用于测试。";
  await ElMessageBox.confirm(
    `发布 ${p.version} 后，在线的执行节点会在 CATIA 空闲时自动安装并重启 catia-mcp（平台和 Bridge 不停），失败自动回滚。${warn}`,
    "发布 catia-mcp",
    { type: p.compiled ? "info" : "warning" },
  );
  try {
    await post(`/api/mcp-packages/${p.id}/publish`);
    ElMessage.success("已发布，正在下发");
    load();
  } catch (err: any) {
    ElMessage.error(err.message);
  }
}

async function retry(n: any) {
  await post(`/api/mcp-packages/nodes/${n.node_id}/retry`).catch((err) => ElMessage.error(err.message));
  load();
}
</script>

<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <span><b>catia-mcp 版本</b><span class="muted small">　编译后下发，设计师电脑上没有源码；发布后自动更新，无需停机</span></span>
        <span v-if="data.admin && data.server_only" class="muted small">发布新版本：在平台服务器上运行 <code>kbe-admin release mcp 包文件.zip</code></span>
        <span v-else-if="data.admin">
          <input ref="fileInput" type="file" accept=".zip" hidden @change="upload" />
          <el-button type="primary" :loading="uploading" @click="fileInput?.click()">上传包</el-button>
        </span>
      </div>
    </template>
    <div v-if="nodesOf.length" class="nodes">
      <div v-for="n in nodesOf" :key="n.node_id" class="node">
        <b>{{ n.hostname }}</b>
        <span class="muted small">{{ n.user }} · {{ n.ext_suffix ? tag(n.ext_suffix) : "-" }}</span>
        <el-tag size="small" :type="STATE[n.state]?.type ?? 'info'">{{ STATE[n.state]?.text ?? n.state }}</el-tag>
        <span class="small">已安装：{{ n.installed?.version ?? "无" }}</span>
        <span class="muted small detail">{{ n.detail }}</span>
        <el-button v-if="data.admin && n.state === 'failed'" size="small" @click="retry(n)">重试</el-button>
      </div>
    </div>
    <el-table :data="data.packages" empty-text="还没有上传 catia-mcp 包">
      <el-table-column label="版本" min-width="110">
        <template #default="{ row }">
          <b>{{ row.version }}</b>
          <el-tag v-if="row.current" size="small" type="success" style="margin-left: 6px">当前</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="Python" min-width="200">
        <template #default="{ row }"><el-tag size="small" :type="row.compiled ? 'info' : 'warning'">{{ tag(row.ext_suffix) }}</el-tag></template>
      </el-table-column>
      <el-table-column label="工具" width="80"><template #default="{ row }">{{ row.tools.length }}</template></el-table-column>
      <el-table-column label="大小" width="90"><template #default="{ row }">{{ mb(row.size) }}</template></el-table-column>
      <el-table-column label="上传" min-width="170"><template #default="{ row }">{{ row.uploaded_by }} · {{ fmtTime(row.created_at) }}</template></el-table-column>
      <el-table-column label="发布时间" min-width="150"><template #default="{ row }">{{ fmtTime(row.published_at) }}</template></el-table-column>
      <el-table-column label="更新时间" min-width="150"><template #default="{ row }">{{ fmtTime(row.updated_at) }}</template></el-table-column>
      <el-table-column v-if="data.admin && !data.server_only" width="90">
        <template #default="{ row }"><el-button v-if="!row.current" size="small" type="primary" plain @click="publish(row)">发布</el-button></template>
      </el-table-column>
    </el-table>
  </el-card>
</template>

<style scoped>
.small { font-size: 12px; }
.nodes { display: flex; flex-direction: column; gap: 8px; margin-bottom: 12px; }
.node {
  display: flex; flex-wrap: wrap; align-items: center; gap: 6px 12px; padding: 10px 14px; border-radius: 12px;
  background: var(--kbe-surface-2); border: 1px solid var(--kbe-sep);
}
.detail { flex: 1 1 200px; min-width: 0; overflow-wrap: anywhere; }
</style>
