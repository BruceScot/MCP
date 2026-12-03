import { createApp } from "vue";
import { createRouter, createWebHistory } from "vue-router";
import ElementPlus from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import "element-plus/dist/index.css";
import "element-plus/theme-chalk/dark/css-vars.css";
import App from "./App.vue";
import "./style.css";

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/", component: () => import("./pages/Requirements.vue") },
    { path: "/new", component: () => import("./pages/NewRequirement.vue") },
    { path: "/tasks/:id", component: () => import("./pages/Task.vue") },
    { path: "/assistant", component: () => import("./pages/Assistant.vue") },
    { path: "/releases", component: () => import("./pages/Releases.vue") },
    { path: "/kb", component: () => import("./pages/Knowledge.vue") },
    { path: "/review", component: () => import("./pages/Review.vue") },
    { path: "/capabilities", component: () => import("./pages/Capabilities.vue") },
    { path: "/semantics", component: () => import("./pages/Semantics.vue") },
    { path: "/nodes", component: () => import("./pages/Nodes.vue") },
    { path: "/system", component: () => import("./pages/System.vue") },
  ],
});

const media = window.matchMedia?.("(prefers-color-scheme: dark)");
const applyTheme = () => document.documentElement.classList.toggle("dark", !!media?.matches);
applyTheme();
media?.addEventListener?.("change", applyTheme);

createApp(App).use(router).use(ElementPlus, { locale: zhCn }).mount("#app");
