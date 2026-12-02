<script setup lang="ts">
import { computed, ref } from "vue";
import { useRoute } from "vue-router";
import { Grid, CirclePlus, ChatDotRound, Tools, Reading, Monitor, Setting, Menu as MenuIcon } from "@element-plus/icons-vue";
import { currentUser, setCurrentUser } from "./api";

const route = useRoute();
const user = ref(currentUser());
const drawer = ref(false);
const items = [
  { path: "/", title: "需求工作台", icon: Grid },
  { path: "/new", title: "提交需求", icon: CirclePlus },
  { path: "/assistant", title: "设计助手", icon: ChatDotRound },
  { path: "/releases", title: "工具库", icon: Tools },
  { path: "/kb", title: "知识库", icon: Reading },
  { path: "/nodes", title: "执行节点", icon: Monitor },
  { path: "/system", title: "系统", icon: Setting },
];
const active = computed(() => (route.path.startsWith("/tasks") ? "/" : "/" + (route.path.split("/")[1] ?? "")));
const saveUser = () => setCurrentUser(user.value.trim());
</script>

<template>
  <el-container style="min-height: 100vh">
    <el-aside width="200px" class="aside hidden-sm">
      <div class="brand">KBE 智能开发平台</div>
      <el-menu :default-active="active" router background-color="#001529" text-color="#c9d1d9" active-text-color="#fff">
        <el-menu-item v-for="i in items" :key="i.path" :index="i.path">
          <el-icon><component :is="i.icon" /></el-icon><span>{{ i.title }}</span>
        </el-menu-item>
      </el-menu>
    </el-aside>
    <el-drawer v-model="drawer" direction="ltr" size="220px" :with-header="false">
      <el-menu :default-active="active" router @select="drawer = false">
        <el-menu-item v-for="i in items" :key="i.path" :index="i.path">
          <el-icon><component :is="i.icon" /></el-icon><span>{{ i.title }}</span>
        </el-menu-item>
      </el-menu>
    </el-drawer>
    <el-container>
      <el-header class="header">
        <el-button class="show-sm" :icon="MenuIcon" text @click="drawer = true" />
        <span class="show-sm brand-sm">KBE</span>
        <span style="flex: 1" />
        <span class="muted">当前用户</span>
        <el-input v-model="user" size="small" style="width: 140px" placeholder="默认用户" @change="saveUser" />
      </el-header>
      <el-main class="main">
        <router-view :key="route.fullPath" />
      </el-main>
    </el-container>
  </el-container>
</template>

<style>
.aside { background: var(--kbe-aside-bg); }
.aside .el-menu { border-right: none; }
.brand { color: #fff; font-weight: 600; font-size: 16px; padding: 18px 16px; }
.brand-sm { font-weight: 600; }
.header { display: flex; align-items: center; gap: 8px; height: 56px; background: var(--el-bg-color); border-bottom: 1px solid var(--el-border-color-light); }
.main { padding: 16px; max-width: 1400px; width: 100%; margin: 0 auto; box-sizing: border-box; }
.show-sm { display: none !important; }
@media (max-width: 768px) {
  .hidden-sm { display: none; }
  .show-sm { display: inline-flex !important; }
  .main { padding: 12px 16px; }
}
</style>
