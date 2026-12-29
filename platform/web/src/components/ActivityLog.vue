<script setup lang="ts">
// Admin: what every user did recently, from which address / computer (kept in the platform's memory).
import { onBeforeUnmount, onMounted, ref } from "vue";
import { api, fmtTime } from "@shared/api";

const rows = ref<any[]>([]);
const keep = ref(0);
const q = ref("");
const kind = ref("");
const KIND: Record<string, string> = { web: "网页操作", bridge: "Bridge", catia: "CATIA" };
const load = () =>
  api<any>(`/api/activity?limit=300&q=${encodeURIComponent(q.value)}`)
    .then((r) => { rows.value = r.entries; keep.value = r.keep; })
    .catch(() => undefined);
const shown = () => (kind.value ? rows.value.filter((r) => r.kind === kind.value) : rows.value);
let timer = 0;
onMounted(() => { load(); timer = window.setInterval(load, 5000); });
onBeforeUnmount(() => clearInterval(timer));
</script>

<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <span><b>操作记录</b><span class="muted sub">所有用户最近的操作（最多 {{ keep }} 条，平台重启后清空）</span></span>
        <span class="filters">
          <el-select v-model="kind" placeholder="全部类型" clearable style="width: 120px">
            <el-option v-for="(v, k) in KIND" :key="k" :label="v" :value="k" />
          </el-select>
          <el-input v-model="q" placeholder="搜索用户、IP、内容" clearable style="width: 200px" @change="load" @clear="load" />
        </span>
      </div>
    </template>
    <el-table :data="shown()" max-height="420" empty-text="还没有记录" size="small">
      <el-table-column label="时间" width="160"><template #default="{ row }">{{ fmtTime(row.at) }}</template></el-table-column>
      <el-table-column label="用户" width="110"><template #default="{ row }">{{ row.user || "-" }}</template></el-table-column>
      <el-table-column label="IP / 计算机" width="170">
        <template #default="{ row }">{{ row.ip || "-" }}<div v-if="row.host" class="cell-sub">{{ row.host }}</div></template>
      </el-table-column>
      <el-table-column label="类型" width="100"><template #default="{ row }"><el-tag size="small" effect="plain">{{ KIND[row.kind] || row.kind }}</el-tag></template></el-table-column>
      <el-table-column label="内容" min-width="260">
        <template #default="{ row }"><span :class="{ warn: !row.ok }">{{ row.text }}</span></template>
      </el-table-column>
    </el-table>
  </el-card>
</template>

<style scoped>
.toolbar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; justify-content: space-between; }
.filters { display: flex; gap: 8px; flex-wrap: wrap; }
.sub { margin-left: 8px; }
.cell-sub { font-size: 12px; color: var(--kbe-text-3); }
.warn { color: var(--kbe-orange); }
</style>
