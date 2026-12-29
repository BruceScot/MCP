<script setup lang="ts">
import PageHeader from "@shared/components/PageHeader.vue";
import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, fmtTime, langLabel, post, STACKS, stackLabel, stackTag } from "@shared/api";
import { can, me } from "@shared/session";

const rows = ref<any[]>([]);
const loading = ref(true);
const stack = ref("");
const load = () =>
  api<any[]>("/api/releases")
    .then((r) => (rows.value = r))
    .catch((e) => ElMessage.error(e.message))
    .finally(() => (loading.value = false));
onMounted(load);
const shown = computed(() => (stack.value ? rows.value.filter((r) => r.stack === stack.value) : rows.value));
// one row per tool (requirement): the current version, with every published version underneath
const tools = computed(() => {
  const by = new Map<number, any[]>();
  for (const r of shown.value) by.set(r.requirement_id, [...(by.get(r.requirement_id) ?? []), r]);
  return [...by.values()].map((versions) => {
    versions.sort((a, b) => b.version - a.version);
    return { ...(versions.find((v) => v.current) ?? versions[0]), versions };
  });
});
async function makeCurrent(row: any) {
  try {
    await ElMessageBox.confirm(`把 v${row.version} 设为当前版本？用户点“运行”时将使用这个版本。`, "设为当前版本", { type: "warning", confirmButtonText: "设为当前" });
  } catch {
    return;
  }
  try {
    await post(`/api/releases/${row.id}/current`);
    ElMessage.success(`当前版本：v${row.version}`);
    load();
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
// what each file is for, so the designer knows which one to take
const KIND: Record<string, string> = { CATScript: "宏", bas: "VBA 模块", exe: "程序", dll: "运行库", md: "说明", json: "测试设计", cmd: "脚本", cs: "源码", vb: "源码", java: "源码", py: "源码" };
const kind = (f: string) => KIND[f.split(".").pop() ?? ""] ?? "文件";
const admin = computed(() => can("releases.manage"));
const developer = computed(() => can("pipeline.use"));

// run on the user's own CATIA through their KBE Bridge; the dialog opens in front of CATIA
const running = ref<number | null>(null);
const result = ref<any>(null);
async function run(row: any) {
  running.value = row.id;
  ElMessage.info("已发送到您的电脑：请切换到 CATIA，在弹出的对话框中操作");
  try {
    result.value = { row, ...(await post(`/api/releases/${row.id}/run`)) };
  } catch (e: any) {
    ElMessage.error(e.message);
    result.value = { row, ok: false, error: e.message, at: new Date().toISOString() }; // kept for the exported log
  } finally {
    running.value = null;
  }
}
// everything about this run (tool, version, results, complete log, program output) for analysing a problem
function exportRun() {
  const { row, ...run } = result.value;
  const log = { format: "kbe-tool-run/1", exported_at: new Date().toISOString(), user: me.value?.username, tool: row, run };
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([JSON.stringify(log, null, 1)], { type: "application/json" }));
  a.download = `kbe_tool_run_${row.id}_${new Date().toISOString().slice(0, 19).replace(/[-:T]/g, "")}.json`;
  a.click();
  URL.revokeObjectURL(a.href);
}
</script>

<template>
  <div class="page">
    <PageHeader
      title="工具库"
      :subtitle="admin ? '通过自动测试和人工评审后发布的 KBE 工具：点“运行”在您的 CATIA 中使用，管理员可下载文件' : '通过自动测试和人工评审后发布的 KBE 工具：启动 CATIA 和 KBE Bridge 后，点“运行”在您的 CATIA 中使用'"
    />
    <el-card>
      <div class="toolbar">
        <el-radio-group v-model="stack" size="small">
          <el-radio-button value="">全部技术栈</el-radio-button>
          <el-radio-button v-for="s in STACKS" :key="s.value" :value="s.value">{{ s.label }}</el-radio-button>
        </el-radio-group>
        <span class="muted count">共 {{ tools.length }} 个工具、{{ shown.length }} 个版本</span>
      </div>
      <el-table v-loading="loading" :data="tools" row-key="requirement_id" empty-text="还没有发布的工具">
        <el-table-column type="expand">
          <template #default="{ row: tool }">
            <div class="history">
              <div class="muted">版本记录（共 {{ tool.versions.length }} 个；用户运行的是当前版本{{ admin ? "，管理员可回退到任一版本" : "" }}）</div>
              <el-table :data="tool.versions" size="small">
                <el-table-column label="版本" width="110">
                  <template #default="{ row }">
                    <span class="ver">v{{ row.version }}</span>
                    <el-tag v-if="row.current" size="small" type="success" class="cur">当前</el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="说明" min-width="220">
                  <template #default="{ row }">{{ row.notes || "—" }}</template>
                </el-table-column>
                <el-table-column label="发布" width="170">
                  <template #default="{ row }">{{ fmtTime(row.created_at) }}<div class="sub">{{ row.released_by_name || "-" }}</div></template>
                </el-table-column>
                <el-table-column v-if="developer" label="来源" width="90">
                  <template #default="{ row }"><router-link :to="`/tasks/${row.task_id}`">任务 #{{ row.task_id }}</router-link></template>
                </el-table-column>
                <el-table-column v-if="admin" label="操作（管理员）" min-width="200">
                  <template #default="{ row }">
                    <el-button v-if="!row.current" size="small" @click="makeCurrent(row)">设为当前</el-button>
                    <el-button v-if="row.runnable && !row.current" size="small" :loading="running === row.id" :disabled="running !== null && running !== row.id" @click="run(row)">运行此版本</el-button>
                    <div class="files">
                      <a v-for="f in row.files" :key="f" :href="`/api/releases/${row.id}/files/${encodeURIComponent(f)}`" class="file">
                        <span class="kind">{{ kind(f) }}</span>{{ f }}
                      </a>
                    </div>
                  </template>
                </el-table-column>
              </el-table>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="工具" min-width="220">
          <template #default="{ row }">
            <b>{{ row.title || row.name }}</b> <span class="ver">v{{ row.version }}</span>
            <span v-if="row.versions.length > 1" class="sub"> 共 {{ row.versions.length }} 个版本</span>
            <div class="sub">{{ row.notes || row.name }}</div>
          </template>
        </el-table-column>
        <el-table-column label="技术栈 / 语言" width="150">
          <template #default="{ row }">
            <el-tag v-if="row.stack" size="small" :type="stackTag(row.stack)" effect="plain">{{ stackLabel(row.stack) }}</el-tag>
            <div class="sub">{{ langLabel(row.language) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="使用" width="130">
          <template #default="{ row }">
            <el-button v-if="row.runnable" type="primary" size="small" :loading="running === row.id" :disabled="running !== null && running !== row.id" @click="run(row)">运行</el-button>
            <el-tooltip v-else content="这类工具暂时不能在网页上运行（目前只支持 C# / VB.NET 程序）" placement="top">
              <span class="sub">暂不支持网页运行</span>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column v-if="admin" label="下载（管理员）" min-width="280">
          <template #default="{ row }">
            <div class="files">
              <a v-for="f in row.files" :key="f" :href="`/api/releases/${row.id}/files/${encodeURIComponent(f)}`" class="file">
                <span class="kind">{{ kind(f) }}</span>{{ f }}
              </a>
            </div>
          </template>
        </el-table-column>
        <el-table-column v-if="developer" label="来源" width="150">
          <template #default="{ row }">
            <router-link :to="`/tasks/${row.task_id}`">需求 #{{ row.requirement_id }} · 任务 #{{ row.task_id }}</router-link>
          </template>
        </el-table-column>
        <el-table-column label="发布" width="170">
          <template #default="{ row }">{{ fmtTime(row.created_at) }}<div class="sub">{{ row.released_by_name || "-" }}<template v-if="row.updated_at && fmtTime(row.updated_at) !== fmtTime(row.created_at)"> · 更新 {{ fmtTime(row.updated_at) }}</template></div></template>
        </el-table-column>
      </el-table>
    </el-card>
    <el-dialog :model-value="!!result" :title="result ? `运行结果：${result.row.title || result.row.name}` : ''" width="min(640px, 94vw)" @close="result = null">
      <template v-if="result">
        <el-alert :type="result.ok ? 'success' : 'error'" :closable="false" show-icon :title="result.ok ? `运行完成（${result.duration_s} 秒）` : `运行出错：${result.error || '退出码 ' + result.exit_code}`" />
        <el-descriptions v-if="Object.keys(result.results || {}).length" :column="1" border size="small" class="res">
          <el-descriptions-item v-for="(v, k) in result.results" :key="k" :label="String(k)">{{ v }}</el-descriptions-item>
        </el-descriptions>
        <el-collapse class="res">
          <el-collapse-item title="运行日志"><pre class="log">{{ result.log || "（无）" }}</pre></el-collapse-item>
        </el-collapse>
      </template>
      <template #footer>
        <el-button title="下载这次运行的完整记录（结果、日志、程序输出），发给管理员分析问题" @click="exportRun">导出日志</el-button>
        <el-button type="primary" @click="result = null">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.toolbar { display: flex; flex-wrap: wrap; gap: 8px; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.count { font-size: 13px; }
.history { padding: 4px 12px 8px 48px; display: flex; flex-direction: column; gap: 6px; }
.cur { margin-left: 4px; }
.ver { font-size: 12px; color: var(--kbe-accent); background: var(--kbe-accent-soft); border-radius: 980px; padding: 0 7px; margin-left: 4px; }
.sub { font-size: 12px; color: var(--kbe-text-3); }
.files { display: flex; flex-wrap: wrap; gap: 6px; }
.file {
  display: inline-flex; align-items: center; gap: 6px; font-size: 12.5px; padding: 2px 10px 2px 3px; border-radius: 980px;
  background: var(--kbe-fill-2); color: var(--kbe-text); text-decoration: none;
}
.file:hover { background: var(--kbe-accent-soft); color: var(--kbe-accent); }
.res { margin-top: 12px; }
.log { white-space: pre-wrap; font-size: 12px; max-height: 320px; overflow: auto; margin: 0; }
.kind { font-size: 11px; background: var(--kbe-surface); border-radius: 980px; padding: 0 7px; color: var(--kbe-text-2); }
</style>
