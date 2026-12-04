<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { Grid, CirclePlus, ChatDotRound, Tools, Reading, Monitor, Setting, Stamp, Bell, DataAnalysis, Menu as MenuIcon } from "@element-plus/icons-vue";
import { api, currentUser, setCurrentUser } from "./api";
import { pendingReviews, refreshReviewCount, unreadNotes } from "./review";

const route = useRoute();
const user = ref(currentUser());
const local = ref(false);
const drawer = ref(false);
const groups = [
  { title: "开发", items: [
    { path: "/", title: "需求工作台", icon: Grid },
    { path: "/new", title: "提交需求", icon: CirclePlus },
    { path: "/assistant", title: "设计助手", icon: ChatDotRound },
  ] },
  { title: "资源", items: [
    { path: "/releases", title: "工具库", icon: Tools },
    { path: "/kb", title: "知识库", icon: Reading },
    { path: "/review", title: "知识审核", icon: Stamp },
  ] },
  { title: "管理", items: [
    { path: "/capabilities", title: "能力需求与通知", icon: Bell },
    { path: "/semantics", title: "语义复盘", icon: DataAnalysis },
    { path: "/nodes", title: "执行节点", icon: Monitor },
    { path: "/system", title: "系统", icon: Setting },
  ] },
];
const active = computed(() => (route.path.startsWith("/tasks") ? "/" : "/" + (route.path.split("/")[1] ?? "")));
const saveUser = () => setCurrentUser(user.value.trim());
let timer = 0;
onMounted(async () => {
  refreshReviewCount();
  timer = window.setInterval(refreshReviewCount, 30000);
  try {
    const me = await api("/api/me");
    if (me.local) {
      // local edition: the identity is the OS user (the bridge's user); a stored name would own no node
      local.value = true;
      user.value = me.username;
      setCurrentUser("");
    }
  } catch {
    /* server unreachable: keep what we have */
  }
});
onBeforeUnmount(() => clearInterval(timer));
watch(() => route.path, refreshReviewCount);
</script>

<template>
  <div class="shell">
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
        <span class="avatar">{{ (user || "我").slice(0, 1).toUpperCase() }}</span>
        <el-input v-if="!local" v-model="user" size="small" placeholder="默认用户" @change="saveUser" />
        <span v-else class="user-name">{{ user }}</span>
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
        <router-link to="/capabilities" class="bell"><el-badge :value="unreadNotes" :hidden="!unreadNotes"><el-icon><Bell /></el-icon></el-badge></router-link>
        <el-input v-if="!local" v-model="user" size="small" style="width: 120px" placeholder="默认用户" @change="saveUser" />
        <span v-else class="user-name">{{ user }}</span>
      </header>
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
