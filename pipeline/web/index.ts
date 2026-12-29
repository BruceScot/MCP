// The pipeline's part of the web site: routes, menu entries and their counters. platform/web/src/plugins.ts loads it.
import { Bell, ChatDotRound, CirclePlus, DataAnalysis, EditPen, Grid, Reading, Stamp } from "@element-plus/icons-vue";
import type { WebPlugin } from "@shared/plugin";
import { pendingReviews, refreshReviewCount, unreadNotes } from "./review";

const plugin: WebPlugin = {
  routes: [
    { path: "/", component: () => import("./pages/Requirements.vue"), meta: { role: "developer" } },
    { path: "/new", component: () => import("./pages/NewRequirement.vue"), meta: { role: "developer" } },
    { path: "/tasks/:id", component: () => import("./pages/Task.vue"), meta: { role: "developer", menu: "/" } },
    { path: "/assistant", component: () => import("./pages/Assistant.vue"), meta: { role: "developer" } },
    { path: "/kb", component: () => import("./pages/Knowledge.vue"), meta: { role: "admin" } },
    { path: "/review", component: () => import("./pages/Review.vue"), meta: { role: "admin" } },
    { path: "/capabilities", component: () => import("./pages/Capabilities.vue"), meta: { role: "developer" } },
    { path: "/semantics", component: () => import("./pages/Semantics.vue"), meta: { role: "admin" } },
    { path: "/prompts", component: () => import("./pages/Prompts.vue"), meta: { role: "admin" } },
  ],
  menu: [
    { group: "开发", order: 10, path: "/", title: "需求工作台", icon: Grid, role: "developer" },
    { group: "开发", order: 20, path: "/new", title: "提交需求", icon: CirclePlus, role: "developer" },
    { group: "开发", order: 30, path: "/assistant", title: "设计助手", icon: ChatDotRound, role: "developer" },
    { group: "资源", order: 20, path: "/kb", title: "知识库", icon: Reading, role: "admin" },
    { group: "资源", order: 30, path: "/review", title: "知识审核", icon: Stamp, role: "admin", count: pendingReviews },
    { group: "管理", order: 10, path: "/capabilities", title: "能力需求与通知", icon: Bell, role: "developer", count: unreadNotes, bell: true },
    { group: "管理", order: 20, path: "/semantics", title: "语义复盘", icon: DataAnalysis, role: "admin" },
    { group: "管理", order: 40, path: "/prompts", title: "提示词", icon: EditPen, role: "admin" },
  ],
  refresh: refreshReviewCount,
};
export default plugin;
