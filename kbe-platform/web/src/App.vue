<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  Grid, CirclePlus, ChatDotRound, Tools, Reading, Monitor, Setting, Stamp, Bell, DataAnalysis, Menu as MenuIcon, EditPen, User as UserIcon,
} from "@element-plus/icons-vue";
import { currentUser, post, setCurrentUser } from "./api";
import { pendingReviews, refreshReviewCount, unreadNotes } from "./review";
import { allows, loadMe, me, updateReady, type Role } from "./session";

const route = useRoute();
const router = useRouter();
const devUser = ref(currentUser()); // development mode (X-KBE-User) only
const drawer = ref(false);
const allGroups: { title: string; items: { path: string; title: string; icon: any; role?: Role }[] }[] = [
  { title: "开发", items: [
    { path: "/", title: "需求工作台", icon: Grid, role: "developer" },
    { path: "/new", title: "提交需求", icon: CirclePlus, role: "developer" },
    { path: "/assistant", title: "设计助手", icon: ChatDotRound, role: "developer" },
  ] },
  { title: "资源", items: [
    { path: "/releases", title: "工具库", icon: Tools },
    { path: "/kb", title: "知识库", icon: Reading, role: "developer" },
    { path: "/review", title: "知识审核", icon: Stamp, role: "admin" },
  ] },
  { title: "管理", items: [
    { path: "/capabilities", title: "能力需求与通知", icon: Bell, role: "developer" },
    { path: "/semantics", title: "语义复盘", icon: DataAnalysis, role: "admin" },
    { path: "/nodes", title: "执行节点", icon: Monitor },
    { path: "/prompts", title: "提示词", icon: EditPen, role: "admin" },
    { path: "/users", title: "用户管理", icon: UserIcon, role: "admin" },
    { path: "/system", title: "系统", icon: Setting, role: "admin" },
  ] },
];
const groups = computed(() =>
  allGroups.map((g) => ({ ...g, items: g.items.filter((i) => allows(i.role)) })).filter((g) => g.items.length),
);
const bare = computed(() => route.path === "/login");
const developer = computed(() => allows("developer"));
const active = computed(() => (route.path.startsWith("/tasks") ? "/" : "/" + (route.path.split("/")[1] ?? "")));
const saveUser = async () => {
  setCurrentUser(devUser.value.trim());
  await loadMe();
};
const counters = () => developer.value && refreshReviewCount();
let timer = 0;
onMounted(() => {
  counters();
  timer = window.setInterval(() => {
    counters();
    if (me.value) loadMe().catch(() => {}); // notices a platform update
  }, 60000);
});
onBeforeUnmount(() => clearInterval(timer));
watch(() => route.path, () => counters());

const reload = () => window.location.reload();

async function logout() {
  await post("/api/auth/logout");
  me.value = null;
  router.replace("/login");
}

async function changePassword() {
  try {
    const { value: old } = await ElMessageBox.prompt("原密码", "修改密码", { inputType: "password", confirmButtonText: "下一步" });
    const { value: pw } = await ElMessageBox.prompt("新密码（至少 8 位，包含字母和数字）", "修改密码", { inputType: "password" });
    await post("/api/auth/password", { old, new: pw });
    ElMessage.success("密码已修改，其他设备上的登录已退出");
  } catch (e: any) {
    if (e !== "cancel" && e !== "close") ElMessage.error(e.message ?? String(e));
  }
}
</script>

<template>
  <router-view v-if="bare" />
  <div v-else class="shell">
    <aside class="sidebar hidden-sm">
      <div class="brand"><span class="logo">K</span><div><b>KBE</b><small>智能开发平台</small></div></div>
      <nav>
        <template v-for="g in groups" :key="g.title">
          <div class="group">{{ g.title }}</div>
          <router-link v-for="i in g.items" :key="i.path" :to="i.path" class="item" :class="{ active: active === i.path }">
            <el-icon><component :is="i.icon" /></el-icon><span>{{ i.title }}</span>
            <span v-if="i.path === '/review' && pendingReviews" class="badge">{{ pendingReviews }}</span>
            <span v-if="i.path === '/capabilities' && unreadNotes" class="badge">{{ unreadNotes }}</span>
          </router-link>
        </template>
      </nav>
      <div class="user">
        <span class="avatar">{{ (me?.display_name || me?.username || "我").slice(0, 1).toUpperCase() }}</span>
        <template v-if="me?.login">
          <div class="who">
            <span class="user-name">{{ me.display_name || me.username }}</span>
            <small>{{ me.role_name }}</small>
          </div>
          <el-dropdown trigger="click">
            <el-button text size="small">账号</el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item @click="changePassword">修改密码</el-dropdown-item>
                <el-dropdown-item divided @click="logout">退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </template>
        <el-input v-else-if="me && !me.local" v-model="devUser" size="small" placeholder="默认用户" @change="saveUser" />
        <span v-else class="user-name">{{ me?.username }}</span>
      </div>
    </aside>
    <el-drawer v-model="drawer" direction="ltr" size="240px" :with-header="false" class="sidebar-drawer">
      <nav>
        <template v-for="g in groups" :key="g.title">
          <div class="group">{{ g.title }}</div>
          <router-link v-for="i in g.items" :key="i.path" :to="i.path" class="item" :class="{ active: active === i.path }" @click="drawer = false">
            <el-icon><component :is="i.icon" /></el-icon><span>{{ i.title }}</span>
            <span v-if="i.path === '/review' && pendingReviews" class="badge">{{ pendingReviews }}</span>
            <span v-if="i.path === '/capabilities' && unreadNotes" class="badge">{{ unreadNotes }}</span>
          </router-link>
        </template>
      </nav>
    </el-drawer>
    <div class="content">
      <header class="topbar show-sm">
        <el-button :icon="MenuIcon" circle @click="drawer = true" />
        <b>KBE</b>
        <span style="flex: 1" />
        <router-link v-if="developer" to="/capabilities" class="bell"><el-badge :value="unreadNotes" :hidden="!unreadNotes"><el-icon><Bell /></el-icon></el-badge></router-link>
        <el-dropdown v-if="me?.login" trigger="click">
          <el-button text size="small">{{ me.display_name || me.username }}</el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item disabled>{{ me.role_name }}</el-dropdown-item>
              <el-dropdown-item @click="changePassword">修改密码</el-dropdown-item>
              <el-dropdown-item divided @click="logout">退出登录</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
        <el-input v-else-if="me && !me.local" v-model="devUser" size="small" style="width: 120px" placeholder="默认用户" @change="saveUser" />
        <span v-else class="user-name">{{ me?.username }}</span>
      </header>
      <el-alert v-if="updateReady" type="info" show-icon :closable="false" class="update-bar">
        <template #title>平台已更新，<el-button link type="primary" @click="reload">刷新页面</el-button>后使用新版本。</template>
      </el-alert>
      <main class="main"><router-view :key="route.fullPath" /></main>
    </div>
  </div>
</template>

<style>
.shell { display: flex; min-height: 100vh; }
.sidebar {
  position: sticky; top: 0; height: 100vh; width: 232px; flex: none; box-sizing: border-box; padding: 18px 12px;
  display: flex; flex-direction: column; background: var(--kbe-sidebar); backdrop-filter: saturate(180%) blur(20px);
  -webkit-backdrop-filter: saturate(180%) blur(20px); border-right: 1px solid var(--kbe-sep);
}
.brand { display: flex; align-items: center; gap: 10px; padding: 4px 10px 18px; }
.brand b { display: block; font-size: 15px; letter-spacing: -0.01em; }
.brand small { display: block; font-size: 12px; color: var(--kbe-text-2); }
.logo {
  width: 34px; height: 34px; border-radius: 9px; display: grid; place-items: center; color: #fff; font-weight: 700; font-size: 17px;
  background: linear-gradient(145deg, #5ac8fa, #0071e3 55%, #5e5ce6); box-shadow: 0 2px 6px rgba(0, 113, 227, 0.35);
}
nav { flex: 1; overflow-y: auto; }
.group { font-size: 11px; font-weight: 600; color: var(--kbe-text-3); padding: 14px 12px 6px; letter-spacing: 0.02em; }
.item {
  display: flex; align-items: center; gap: 10px; padding: 8px 12px; margin: 1px 0; border-radius: 9px; color: var(--kbe-text);
  font-size: 14px; text-decoration: none !important; transition: background 0.15s;
}
.item:hover { background: var(--kbe-fill-2); }
.item.active { background: var(--kbe-accent); color: #fff; }
.item .el-icon { font-size: 16px; }
.badge {
  margin-left: auto; min-width: 18px; height: 18px; padding: 0 6px; box-sizing: border-box; border-radius: 9px;
  background: var(--kbe-red); color: #fff; font-size: 11px; font-weight: 600; display: grid; place-items: center;
}
.user { display: flex; align-items: center; gap: 8px; padding: 12px 6px 0; border-top: 1px solid var(--kbe-sep); }
.who { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.who small { font-size: 11px; color: var(--kbe-text-3); }
.update-bar { border-radius: 0; }
.avatar {
  width: 28px; height: 28px; flex: none; border-radius: 50%; display: grid; place-items: center; font-size: 13px; font-weight: 600;
  background: var(--kbe-fill); color: var(--kbe-text);
}
.user-name { font-size: 13px; color: var(--kbe-text-2); }
.content { flex: 1; min-width: 0; }
.bell { color: var(--kbe-text); font-size: 18px; display: flex; padding: 4px; }
.topbar {
  position: sticky; top: 0; z-index: 10; height: 52px; display: flex; align-items: center; gap: 10px; padding: 0 16px;
  background: var(--kbe-bar); backdrop-filter: saturate(180%) blur(20px); -webkit-backdrop-filter: saturate(180%) blur(20px);
  border-bottom: 1px solid var(--kbe-sep);
}
.main { padding: 28px 36px 40px; max-width: 1320px; margin: 0 auto; box-sizing: border-box; }
.sidebar-drawer .el-drawer__body { padding: 12px; background: var(--kbe-surface); }
.show-sm { display: none !important; }
@media (max-width: 768px) {
  .hidden-sm { display: none !important; }
  .show-sm { display: flex !important; }
  .main { padding: 16px 16px 32px; }
}
</style>
