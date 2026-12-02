<script setup lang="ts">
import PageHeader from "../components/PageHeader.vue";
import { onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { api, fmtTime, langLabel, STAGES, STATUS } from "../api";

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
const stageTitle = (k: string) => STAGES.find((s) => s.key === k)?.title ?? k;
</script>

<template>
  <div class="page">
  <PageHeader title="需求工作台" subtitle="提交的 KBE 工具需求，以及每个需求最新一次开发任务的进度">
    <el-button type="primary" @click="$router.push('/new')">提交需求</el-button>
  </PageHeader>
  <el-card>
    <el-table v-loading="loading" :data="rows" style="width: 100%">
      <el-table-column prop="id" label="#" width="60" />
      <el-table-column label="需求" min-width="220">
        <template #default="{ row }"><b :title="row.description">{{ row.title }}</b></template>
      </el-table-column>
      <el-table-column label="语言" width="100"><template #default="{ row }">{{ langLabel(row.language) }}</template></el-table-column>
      <el-table-column label="最新任务" min-width="300">
        <template #default="{ row }">
          <template v-if="last(row)">
            <router-link :to="`/tasks/${last(row).id}`">任务 #{{ last(row).id }}</router-link>
            <el-tag size="small" style="margin-left: 8px">{{ stageTitle(last(row).stage) }}</el-tag>
            <el-tag size="small" :type="STATUS[last(row).status]?.type" style="margin-left: 4px">{{ STATUS[last(row).status]?.text ?? last(row).status }}</el-tag>
          </template>
        </template>
      </el-table-column>
      <el-table-column label="提交时间" width="180"><template #default="{ row }">{{ fmtTime(row.created_at) }}</template></el-table-column>
    </el-table>
  </el-card>
  </div>
</template>
