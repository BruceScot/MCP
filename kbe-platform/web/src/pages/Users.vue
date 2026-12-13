<script setup lang="ts">
// User administration (admin): roles, disable an account, set a new password.
import PageHeader from "../components/PageHeader.vue";
import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, fmtTime, post } from "../api";
import { me } from "../session";

const rows = ref<any[]>([]);
const loading = ref(true);
const q = ref("");
const ROLES = [
  { value: "admin", label: "管理员", desc: "全部权限，包括下载源代码和程序、编辑提示词、管理用户" },
  { value: "developer", label: "开发人员", desc: "提交需求、开发和测试工具、知识库、设计助手；不能下载源代码和程序" },
  { value: "user", label: "普通用户", desc: "在工具库中运行已发布的工具" },
];
const load = () =>
  api<any[]>("/api/users")
    .then((r) => (rows.value = r))
    .catch((e) => ElMessage.error(e.message))
    .finally(() => (loading.value = false));
onMounted(load);
const shown = computed(() => {
  const k = q.value.trim().toLowerCase();
  return k ? rows.value.filter((u) => `${u.username} ${u.display_name}`.toLowerCase().includes(k)) : rows.value;
});
const counts = computed(() => Object.fromEntries(ROLES.map((r) => [r.value, rows.value.filter((u) => u.role === r.value).length])));

async function patch(u: any, body: Record<string, unknown>) {
  try {
    Object.assign(u, await api(`/api/users/${u.id}`, { method: "PATCH", body: JSON.stringify(body) }));
    ElMessage.success("已保存");
  } catch (e: any) {
    ElMessage.error(e.message);
    load();
  }
}

async function resetPassword(u: any) {
  try {
    const { value } = await ElMessageBox.prompt(`给 ${u.display_name}（${u.username}）设置新密码，告诉对方后让其登录后自己修改`, "重设密码", {
      inputType: "password",
      inputPlaceholder: "至少 8 位，包含字母和数字",
    });
    await post(`/api/users/${u.id}/password`, { password: value });
    ElMessage.success("已重设，该用户的登录已全部退出");
  } catch (e: any) {
    if (e !== "cancel" && e !== "close") ElMessage.error(e.message ?? String(e));
  }
}
</script>

<template>
  <div class="page">
    <PageHeader title="用户" subtitle="注册的用户默认是普通用户；在这里开通开发人员或管理员权限、停用账号、重设密码" />
    <div class="roles">
      <div v-for="r in ROLES" :key="r.value" class="role">
        <b>{{ r.label }}</b><span class="num">{{ counts[r.value] ?? 0 }}</span>
        <div class="muted small">{{ r.desc }}</div>
      </div>
    </div>
    <el-card>
      <div class="toolbar">
        <el-input v-model="q" placeholder="搜索用户名或名称" clearable style="max-width: 260px" />
        <span class="muted small">共 {{ shown.length }} 人</span>
      </div>
      <el-table v-loading="loading" :data="shown" empty-text="没有用户">
        <el-table-column label="用户" min-width="170">
          <template #default="{ row }"><b>{{ row.display_name }}</b><div class="sub">{{ row.username }}<template v-if="row.id === me?.id">（我）</template></div></template>
        </el-table-column>
        <el-table-column label="角色" width="150">
          <template #default="{ row }">
            <el-select :model-value="row.role" size="small" @change="(v: string) => patch(row, { role: v })">
              <el-option v-for="r in ROLES" :key="r.value" :value="r.value" :label="r.label" />
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-switch :model-value="!row.disabled" :disabled="row.id === me?.id" inline-prompt active-text="可用" inactive-text="停用" @change="(v: boolean) => patch(row, { disabled: !v })" />
          </template>
        </el-table-column>
        <el-table-column label="电脑" width="70"><template #default="{ row }">{{ row.nodes }}</template></el-table-column>
        <el-table-column label="最近登录" width="150">
          <template #default="{ row }">{{ row.last_login_at ? fmtTime(row.last_login_at) : row.has_password ? "从未登录" : "未设置密码" }}</template>
        </el-table-column>
        <el-table-column label="注册" width="150"><template #default="{ row }">{{ fmtTime(row.created_at) }}</template></el-table-column>
        <el-table-column width="100"><template #default="{ row }"><el-button size="small" @click="resetPassword(row)">重设密码</el-button></template></el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<style scoped>
.roles { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin-bottom: 16px; }
.role { background: var(--kbe-surface); border: 1px solid var(--kbe-sep); border-radius: 12px; padding: 12px 14px; }
.num { float: right; font-size: 20px; font-weight: 600; color: var(--kbe-accent); }
.small { font-size: 12.5px; margin-top: 4px; }
.toolbar { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 12px; flex-wrap: wrap; }
.sub { font-size: 12px; color: var(--kbe-text-3); }
</style>
