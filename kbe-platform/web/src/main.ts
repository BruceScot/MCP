import { createApp } from "vue";
import { createRouter, createWebHistory } from "vue-router";
import ElementPlus from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import "element-plus/dist/index.css";
import "element-plus/theme-chalk/dark/css-vars.css";
import App from "./App.vue";
import { onUnauthorized } from "./api";
import { allows, home, loadMe, me, type Role } from "./session";
import "./style.css";

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/login", component: () => import("./pages/Login.vue"), meta: { open: true } },
    { path: "/", component: () => import("./pages/Requirements.vue"), meta: { role: "developer" } },
    { path: "/new", component: () => import("./pages/NewRequirement.vue"), meta: { role: "developer" } },
    { path: "/tasks/:id", component: () => import("./pages/Task.vue"), meta: { role: "developer" } },
    { path: "/assistant", component: () => import("./pages/Assistant.vue"), meta: { role: "developer" } },
    { path: "/releases", component: () => import("./pages/Releases.vue") },
    { path: "/kb", component: () => import("./pages/Knowledge.vue"), meta: { role: "developer" } },
    { path: "/review", component: () => import("./pages/Review.vue"), meta: { role: "admin" } },
    { path: "/capabilities", component: () => import("./pages/Capabilities.vue"), meta: { role: "developer" } },
    { path: "/semantics", component: () => import("./pages/Semantics.vue"), meta: { role: "admin" } },
    { path: "/nodes", component: () => import("./pages/Nodes.vue") },
    { path: "/prompts", component: () => import("./pages/Prompts.vue"), meta: { role: "admin" } },
    { path: "/users", component: () => import("./pages/Users.vue"), meta: { role: "admin" } },
    { path: "/system", component: () => import("./pages/System.vue"), meta: { role: "admin" } },
  ],
});

router.beforeEach(async (to) => {
  if (to.meta.open) return true;
  if (!me.value) {
    try {
      await loadMe();
    } catch {
      return true; // server unreachable: let the page show its own error
    }
  }
  if (!me.value) return { path: "/login", query: { next: to.fullPath } };
  if (!allows(to.meta.role as Role | undefined)) return home();
  return true;
});

onUnauthorized(() => {
  me.value = null;
  if (router.currentRoute.value.path !== "/login") router.push({ path: "/login", query: { next: router.currentRoute.value.fullPath } });
});

const media = window.matchMedia?.("(prefers-color-scheme: dark)");
const applyTheme = () => document.documentElement.classList.toggle("dark", !!media?.matches);
applyTheme();
media?.addEventListener?.("change", applyTheme);

createApp(App).use(router).use(ElementPlus, { locale: zhCn }).mount("#app");
