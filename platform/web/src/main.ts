import { createApp } from "vue";
import { createRouter, createWebHistory } from "vue-router";
import ElementPlus from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import "element-plus/dist/index.css";
import "element-plus/theme-chalk/dark/css-vars.css";
import App from "./App.vue";
import { onUnauthorized } from "@shared/api";
import { allows, home, loadMe, me, type Role } from "@shared/session";
import { routes } from "./plugins";
import "@shared/style.css";

const router = createRouter({
  history: createWebHistory(),
  routes,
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
