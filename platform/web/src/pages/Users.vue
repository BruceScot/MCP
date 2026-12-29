<script setup lang="ts">
// User administration (admin): create, edit, delete users; roles, disable an account, set a new password.
import PageHeader from "@shared/components/PageHeader.vue";
import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, fmtTime, post } from "@shared/api";
import { me } from "@shared/session";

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

// Create / edit dialog
const dlg = ref({ open: false, id: 0, username: "", display_name: "", role: "user", enabled: true, password: "", password2: "", saving: false });
function openCreate() {
  dlg.value = { open: true, id: 0, username: "", display_name: "", role: "user", enabled: true, password: "", password2: "", saving: false };
}
function openEdit(u: any) {
  dlg.value = { open: true, id: u.id, username: u.username, display_name: u.display_name, role: u.role, enabled: !u.disabled, password: "", password2: "", saving: false };
}
async function save() {
  const d = dlg.value;
  if (!d.username.trim()) return ElMessage.warning("请填写用户名");
  if ((!d.id || d.password) && d.password !== d.password2) return ElMessage.warning("两次输入的密码不一致");
  if (!d.id && !d.password) return ElMessage.warning("请设置初始密码");
  d.saving = true;
  try {
    if (!d.id) {
      await post("/api/users", { username: d.username, display_name: d.display_name, role: d.role, password: d.password });
      ElMessage.success("已创建");
    } else {
      const body: Record<string, unknown> = { username: d.username, display_name: d.display_name, role: d.role };
      if (d.id !== me.value?.id) body.disabled = !d.enabled;
      await api(`/api/users/${d.id}`, { method: "PATCH", body: JSON.stringify(body) });
      if (d.password) await post(`/api/users/${d.id}/password`, { password: d.password });
      ElMessage.success(d.password ? "已保存，新密码生效，该用户需要重新登录" : "已保存");
    }
    d.open = false;
    load();
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    d.saving = false;
  }
}

async function remove(u: any) {
  try {
    await ElMessageBox.confirm(`删除 ${u.display_name}（${u.username}）？该用户的登录、电脑（Bridge 令牌）和通知会一起删除，不能恢复。有需求、任务等记录的用户不能删除，请改为停用。`, "删除用户", {
      type: "warning",
      confirmButtonText: "删除",
      confirmButtonClass: "el-button--danger",
    });
    await api(`/api/users/${u.id}`, { method: "DELETE" });
    ElMessage.success("已删除");
    load();
  } catch (e: any) {
    if (e !== "cancel" && e !== "close") ElMessage.error(e.message ?? String(e));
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
    <PageHeader title="用户管理" subtitle="新建、编辑、删除用户，分配角色，停用账号，修改密码。自行注册的用户默认是普通用户" />
    <div class="roles">
      <div v-for="r in ROLES" :key="r.value" class="role">
        <b>{{ r.label }}</b><span class="num">{{ counts[r.value] ?? 0 }}</span>
        <div class="muted small">{{ r.desc }}</div>
      </div>
    </div>
    <el-card>
      <div class="toolbar">
        <el-input v-model="q" placeholder="搜索用户名或名称" clearable style="max-width: 260px" />
        <span class="right"><span class="muted small">共 {{ shown.length }} 人</span><el-button type="primary" @click="openCreate">新建用户</el-button></span>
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
        <el-table-column label="创建" width="150"><template #default="{ row }">{{ fmtTime(row.created_at) }}</template></el-table-column>
        <el-table-column label="操作" width="200" fixed="right">
          <template #default="{ row }">
            <el-button size="small" link type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button size="small" link type="primary" @click="resetPassword(row)">修改密码</el-button>
            <el-button size="small" link type="danger" :disabled="row.id === me?.id" @click="remove(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="dlg.open" :title="dlg.id ? '编辑用户' : '新建用户'" width="min(440px, calc(100vw - 32px))">
      <el-form label-position="top" @submit.prevent="save">
        <el-form-item label="用户名（登录用）"><el-input v-model="dlg.username" placeholder="字母、数字和 _ . @ -" autocomplete="off" /></el-form-item>
        <el-form-item label="显示名称"><el-input v-model="dlg.display_name" placeholder="例如：张三（留空则用用户名）" /></el-form-item>
        <el-form-item label="角色">
          <el-radio-group v-model="dlg.role">
            <el-radio-button v-for="r in ROLES" :key="r.value" :value="r.value">{{ r.label }}</el-radio-button>
          </el-radio-group>
          <div class="muted small" style="width: 100%">{{ ROLES.find((r) => r.value === dlg.role)?.desc }}</div>
        </el-form-item>
        <el-form-item v-if="dlg.id" label="状态">
          <el-switch v-model="dlg.enabled" :disabled="dlg.id === me?.id" active-text="可用" inactive-text="停用" />
        </el-form-item>
        <el-form-item :label="dlg.id ? '新密码（不改就留空）' : '初始密码'">
          <el-input v-model="dlg.password" type="password" show-password placeholder="至少 8 位，包含字母和数字" autocomplete="new-password" />
        </el-form-item>
        <el-form-item v-if="dlg.password || !dlg.id" label="再输入一次">
          <el-input v-model="dlg.password2" type="password" show-password autocomplete="new-password" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dlg.open = false">取消</el-button>
        <el-button type="primary" :loading="dlg.saving" @click="save">{{ dlg.id ? "保存" : "创建" }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.roles { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin-bottom: 16px; }
.role { background: var(--kbe-surface); border: 1px solid var(--kbe-sep); border-radius: 12px; padding: 12px 14px; }
.num { float: right; font-size: 20px; font-weight: 600; color: var(--kbe-accent); }
.small { font-size: 12.5px; margin-top: 4px; }
.toolbar { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 12px; flex-wrap: wrap; }
.right { display: flex; align-items: center; gap: 12px; }
.sub { font-size: 12px; color: var(--kbe-text-3); }
</style>
