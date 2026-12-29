<script setup lang="ts">
import PageHeader from "@shared/components/PageHeader.vue";
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { api, authHeaders, fmtTime, langLabel, STACKS, stackLabel, stackTag, STAGES, STATUS } from "@shared/api";

const rows = ref<any[]>([]);
const loading = ref(true);
const load = () =>
  api<any[]>("/api/requirements")
    .then((r) => (rows.value = r))
    .catch((e) => ElMessage.error(e.message))
    .finally(() => (loading.value = false));
let timer = 0;
onMounted(() => { load(); timer = window.setInterval(load, 5000); });
onBeforeUnmount(() => clearInterval(timer));

const last = (r: any) => r.tasks?.[r.tasks.length - 1];
// what the latest task needs: someone to act, the platform to work, or nothing
const GROUPS: Record<string, string[]> = {
  todo: ["waiting_human", "needs_human", "failed"],
  active: ["queued", "running", "waiting_node"],
  done: ["done"],
};
// "mine": the latest task is the signed-in user's, runs on this computer (the server matches the browser's address
// with the user's Bridge), and is running or needs them
const inGroup = (r: any, g: string) =>
  g === "mine"
    ? !!last(r)?.here && [...GROUPS.todo, ...GROUPS.active].includes(last(r)?.status)
    : (GROUPS[g] ?? []).includes(last(r)?.status);
const TILES = [
  { key: "mine", title: "我的任务", hint: "我负责、在这台电脑上运行或待处理" },
  { key: "todo", title: "需要处理", hint: "待确认、待评审、已停下" },
  { key: "active", title: "进行中", hint: "排队、运行、等待执行节点" },
  { key: "done", title: "已完成", hint: "已发布" },
  { key: "", title: "全部需求", hint: "按下方状态筛选" },
];
const group = ref("mine"); // the workbench opens on "my tasks" (designer 12-23)
const stack = ref("");
const keyword = ref("");
// task status filter: cancelled ones are hidden unless chosen (12-23)
const statuses = ref<string[]>(Object.keys(STATUS).filter((k) => k !== "cancelled"));
const statusOk = (r: any) => (last(r) ? statuses.value.includes(last(r).status) : true);
const filtered = computed(() =>
  rows.value.filter(
    (r) =>
      statusOk(r) &&
      (!stack.value || (r.stack || "catia") === stack.value) &&
      (!keyword.value || `${r.title} ${r.description}`.toLowerCase().includes(keyword.value.toLowerCase())),
  ),
);
const count = (g: string) => (g ? filtered.value.filter((r) => inGroup(r, g)).length : filtered.value.length);
const shown = computed(() => filtered.value.filter((r) => !group.value || inGroup(r, group.value)));
const steps = STAGES.length - 1; // "done" is the end, not a step
const stageIndex = (k: string) => Math.max(0, STAGES.findIndex((s) => s.key === k));
const stageTitle = (k: string) => STAGES.find((s) => s.key === k)?.title ?? k;
const progress = (t: any) => (t.status === "done" ? 100 : Math.round((stageIndex(t.stage) / steps) * 100));
const barColor = (t: any) => (GROUPS.todo.includes(t.status) ? "var(--kbe-orange)" : t.status === "done" ? "var(--kbe-green)" : "var(--kbe-accent)");
// every task that stopped (needs a person, waits for review, failed) as a zip of exports, for analysis
async function exportStuck() {
  const r = await fetch("/api/tasks/export", { headers: authHeaders() });
  if (!r.ok) return ElMessage.error("导出失败");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(await r.blob());
  a.download = "kbe_tasks.zip";
  a.click();
  URL.revokeObjectURL(a.href);
}
</script>

<template>
  <div class="page">
    <PageHeader title="需求工作台" subtitle="提交的 KBE 工具需求，以及每个需求最新一次开发任务的进度">
      <el-button title="停下（需要人工处理、等待评审、失败）的任务的全部记录，每个任务一个 JSON，另附汇总 index.json" @click="exportStuck">导出停下的任务</el-button>
      <el-button type="primary" @click="$router.push('/new')">提交需求</el-button>
    </PageHeader>

    <div class="tiles">
      <button v-for="t in TILES" :key="t.key" class="tile" :class="[t.key, { on: group === t.key }]" @click="group = t.key">
        <span class="tile-title">{{ t.title }}</span>
        <b>{{ count(t.key) }}</b>
        <small v-if="t.hint">{{ t.hint }}</small>
      </button>
    </div>

    <el-card>
      <div class="toolbar">
        <el-radio-group v-model="stack" size="small">
          <el-radio-button value="">全部技术栈</el-radio-button>
          <el-radio-button v-for="s in STACKS" :key="s.value" :value="s.value">{{ s.label }}</el-radio-button>
        </el-radio-group>
        <el-select v-model="statuses" size="small" multiple collapse-tags collapse-tags-tooltip placeholder="任务状态" class="status-filter">
          <el-option v-for="(v, k) in STATUS" :key="k" :value="k" :label="v.text" />
        </el-select>
        <el-input v-model="keyword" size="small" clearable placeholder="搜索标题或描述" class="search" />
      </div>
      <el-table v-loading="loading" :data="shown" style="width: 100%" empty-text="没有符合条件的需求">
        <el-table-column prop="id" label="#" width="56" />
        <el-table-column label="需求" min-width="240">
          <template #default="{ row }">
            <router-link v-if="last(row)" :to="`/tasks/${last(row).id}`" class="title">{{ row.title }}</router-link>
            <b v-else>{{ row.title }}</b>
            <div class="desc" :title="row.description">{{ row.description }}</div>
          </template>
        </el-table-column>
        <el-table-column label="技术栈 / 语言" width="120">
          <template #default="{ row }">
            <el-tag size="small" :type="stackTag(row.stack)" effect="plain">{{ stackLabel(row.stack) }}</el-tag>
            <div class="sub">{{ langLabel(row.language) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="提交人" width="90"><template #default="{ row }">{{ row.created_by_name || "-" }}</template></el-table-column>
        <el-table-column label="负责人" width="100">
          <template #default="{ row }">
            <span title="测试在负责人电脑上的 KBE Bridge 中运行">{{ last(row)?.owner_name || "-" }}</span>
            <div v-if="last(row)?.here" class="sub">这台电脑</div>
            <div v-else-if="last(row)?.node_host" class="sub" :title="'上次测试的电脑'">{{ last(row).node_host }}</div>
          </template>
        </el-table-column>
        <el-table-column label="进度" min-width="180">
          <template #default="{ row }">
            <template v-if="last(row)">
              <div class="stage">
                <span>{{ last(row).status === "done" ? "已发布" : stageTitle(last(row).stage) }}</span>
                <span class="sub">任务 #{{ last(row).id }}{{ row.tasks.length > 1 ? ` · 第 ${row.tasks.length} 次` : "" }}</span>
              </div>
              <el-progress :percentage="progress(last(row))" :show-text="false" :stroke-width="5" :color="barColor(last(row))" />
            </template>
            <span v-else class="sub">没有任务</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="112">
          <template #default="{ row }">
            <el-tag v-if="last(row)" size="small" :type="STATUS[last(row).status]?.type">{{ STATUS[last(row).status]?.text ?? last(row).status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="更新时间" width="168">
          <template #default="{ row }">
            {{ fmtTime(last(row)?.updated_at ?? row.created_at) }}
            <div class="sub">提交于 {{ fmtTime(row.created_at) }}</div>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<style scoped>
.tiles { display: grid; grid-template-columns: repeat(5, 1fr); gap: 12px; }
.status-filter { width: 260px; }
.tile {
  text-align: left; border: 1px solid var(--kbe-sep); background: var(--kbe-surface); border-radius: 14px; padding: 12px 16px;
  cursor: pointer; display: flex; flex-direction: column; gap: 2px; color: var(--kbe-text); font: inherit; transition: border-color 0.15s;
}
.tile:hover { border-color: var(--kbe-accent); }
.tile.on { border-color: var(--kbe-accent); box-shadow: 0 0 0 1px var(--kbe-accent) inset; }
.tile-title { font-size: 13px; color: var(--kbe-text-2); }
.tile b { font-size: 26px; font-weight: 700; letter-spacing: -0.02em; }
.tile.todo b { color: var(--kbe-orange); }
.tile.mine b { color: var(--kbe-accent); }
.tile.active b { color: var(--kbe-accent); }
.tile.done b { color: var(--kbe-green); }
.tile small { font-size: 12px; color: var(--kbe-text-3); }
.toolbar { display: flex; flex-wrap: wrap; gap: 8px; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.search { width: 220px; }
.title { font-weight: 600; color: var(--kbe-text); }
.title:hover { color: var(--kbe-accent); }
.desc { font-size: 12.5px; color: var(--kbe-text-2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.sub { font-size: 12px; color: var(--kbe-text-3); }
.stage { display: flex; justify-content: space-between; gap: 8px; font-size: 13px; margin-bottom: 4px; }
@media (max-width: 768px) {
  .tiles { grid-template-columns: repeat(2, 1fr); }
  .search { width: 100%; }
}
</style>
