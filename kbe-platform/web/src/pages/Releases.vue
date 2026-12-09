<script setup lang="ts">
import PageHeader from "../components/PageHeader.vue";
import { computed, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { api, fmtTime, langLabel, STACKS, stackLabel, stackTag } from "../api";

const rows = ref<any[]>([]);
const loading = ref(true);
const stack = ref("");
onMounted(() =>
  api<any[]>("/api/releases")
    .then((r) => (rows.value = r))
    .catch((e) => ElMessage.error(e.message))
    .finally(() => (loading.value = false)),
);
const shown = computed(() => (stack.value ? rows.value.filter((r) => r.stack === stack.value) : rows.value));
// what each file is for, so the designer knows which one to take
const KIND: Record<string, string> = { CATScript: "宏", bas: "VBA 模块", exe: "程序", dll: "运行库", md: "说明", json: "测试设计", cmd: "脚本", cs: "源码", vb: "源码", java: "源码", py: "源码" };
const kind = (f: string) => KIND[f.split(".").pop() ?? ""] ?? "文件";
</script>

<template>
  <div class="page">
    <PageHeader title="工具库" subtitle="通过自动测试和人工评审后发布的 KBE 工具，可直接下载使用" />
    <el-card>
      <div class="toolbar">
        <el-radio-group v-model="stack" size="small">
          <el-radio-button value="">全部技术栈</el-radio-button>
          <el-radio-button v-for="s in STACKS" :key="s.value" :value="s.value">{{ s.label }}</el-radio-button>
        </el-radio-group>
        <span class="muted count">共 {{ shown.length }} 个版本</span>
      </div>
      <el-table v-loading="loading" :data="shown" empty-text="还没有发布的工具">
        <el-table-column label="工具" min-width="220">
          <template #default="{ row }">
            <b>{{ row.title || row.name }}</b> <span class="ver">v{{ row.version }}</span>
            <div class="sub">{{ row.name }}</div>
          </template>
        </el-table-column>
        <el-table-column label="技术栈 / 语言" width="150">
          <template #default="{ row }">
            <el-tag v-if="row.stack" size="small" :type="stackTag(row.stack)" effect="plain">{{ stackLabel(row.stack) }}</el-tag>
            <div class="sub">{{ langLabel(row.language) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="下载" min-width="300">
          <template #default="{ row }">
            <div class="files">
              <a v-for="f in row.files" :key="f" :href="`/api/releases/${row.id}/files/${encodeURIComponent(f)}`" class="file">
                <span class="kind">{{ kind(f) }}</span>{{ f }}
              </a>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="来源" width="150">
          <template #default="{ row }">
            <router-link :to="`/tasks/${row.task_id}`">需求 #{{ row.requirement_id }} · 任务 #{{ row.task_id }}</router-link>
          </template>
        </el-table-column>
        <el-table-column label="发布" width="170">
          <template #default="{ row }">{{ fmtTime(row.created_at) }}<div class="sub">{{ row.released_by_name || "-" }}<template v-if="row.updated_at && fmtTime(row.updated_at) !== fmtTime(row.created_at)"> · 更新 {{ fmtTime(row.updated_at) }}</template></div></template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<style scoped>
.toolbar { display: flex; flex-wrap: wrap; gap: 8px; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.count { font-size: 13px; }
.ver { font-size: 12px; color: var(--kbe-accent); background: var(--kbe-accent-soft); border-radius: 980px; padding: 0 7px; margin-left: 4px; }
.sub { font-size: 12px; color: var(--kbe-text-3); }
.files { display: flex; flex-wrap: wrap; gap: 6px; }
.file {
  display: inline-flex; align-items: center; gap: 6px; font-size: 12.5px; padding: 2px 10px 2px 3px; border-radius: 980px;
  background: var(--kbe-fill-2); color: var(--kbe-text); text-decoration: none;
}
.file:hover { background: var(--kbe-accent-soft); color: var(--kbe-accent); }
.kind { font-size: 11px; background: var(--kbe-surface); border-radius: 980px; padding: 0 7px; color: var(--kbe-text-2); }
</style>
