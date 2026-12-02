<script setup lang="ts">
import PageHeader from "../components/PageHeader.vue";
import { onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { api, fmtTime } from "../api";

const rows = ref<any[]>([]);
onMounted(() => api<any[]>("/api/releases").then((r) => (rows.value = r)).catch((e) => ElMessage.error(e.message)));
</script>

<template>
  <div class="page">
  <PageHeader title="工具库" subtitle="已通过 CATIA 自动测试和人工评审的 KBE 工具，可直接下载使用" />
  <el-card>
    <el-table :data="rows">
      <el-table-column prop="name" label="工具" min-width="140" />
      <el-table-column label="版本" width="80"><template #default="{ row }">v{{ row.version }}</template></el-table-column>
      <el-table-column label="来源" width="110"><template #default="{ row }"><router-link :to="`/tasks/${row.task_id}`">任务 #{{ row.task_id }}</router-link></template></el-table-column>
      <el-table-column label="下载" min-width="320">
        <template #default="{ row }">
          <el-link v-for="f in row.files" :key="f" :href="`/api/releases/${row.id}/files/${encodeURIComponent(f)}`" type="primary" style="margin-right: 12px">{{ f }}</el-link>
        </template>
      </el-table-column>
      <el-table-column label="发布时间" width="180"><template #default="{ row }">{{ fmtTime(row.created_at) }}</template></el-table-column>
    </el-table>
  </el-card>
  </div>
</template>
