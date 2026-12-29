// The parts of the web site. This is the only file of the platform that imports the pipeline's pages.
import { Monitor, Setting, Tools, User } from "@element-plus/icons-vue";
import pipeline from "@pipeline/index";
import type { MenuItem, WebPlugin } from "@shared/plugin";

const platform: WebPlugin = {
  routes: [
    { path: "/login", component: () => import("./pages/Login.vue"), meta: { open: true } },
    { path: "/releases", component: () => import("./pages/Releases.vue") },
    { path: "/nodes", component: () => import("./pages/Nodes.vue") },
    { path: "/users", component: () => import("./pages/Users.vue"), meta: { needs: "users.manage" } },
    { path: "/system", component: () => import("./pages/System.vue"), meta: { needs: "system.manage" } },
  ],
  menu: [
    { group: "资源", order: 10, path: "/releases", title: "工具库", icon: Tools },
    { group: "管理", order: 30, path: "/nodes", title: "执行节点", icon: Monitor },
    { group: "管理", order: 50, path: "/users", title: "用户管理", icon: User, needs: "users.manage" },
    { group: "管理", order: 60, path: "/system", title: "系统", icon: Setting, needs: "system.manage" },
  ],
};

const plugins = [platform, pipeline];
export const routes = plugins.flatMap((p) => p.routes);
const menu: MenuItem[] = plugins.flatMap((p) => p.menu);
export const menuGroups = ["开发", "资源", "管理"].map((title) => ({
  title,
  items: menu.filter((i) => i.group === title).sort((a, b) => a.order - b.order),
}));
export const bell = menu.find((i) => i.bell);
export const refreshCounts = () => plugins.forEach((p) => p.refresh?.());
