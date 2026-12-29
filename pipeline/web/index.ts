// The pipeline's part of the web site: routes, menu entries and their counters. platform/web/src/plugins.ts loads it.
import { Bell, ChatDotRound, CirclePlus, DataAnalysis, EditPen, Grid, Reading, Stamp } from "@element-plus/icons-vue";
import type { WebPlugin } from "@shared/plugin";
import { pendingReviews, refreshReviewCount, unreadNotes } from "./review";

const plugin: WebPlugin = {
  routes: [
    { path: "/", component: () => import("./pages/Requirements.vue"), meta: { needs: "pipeline.use" } },
    { path: "/new", component: () => import("./pages/NewRequirement.vue"), meta: { needs: "pipeline.use" } },
    { path: "/tasks/:id", component: () => import("./pages/Task.vue"), meta: { needs: "pipeline.use", menu: "/" } },
    { path: "/assistant", component: () => import("./pages/Assistant.vue"), meta: { needs: "pipeline.use" } },
    { path: "/kb", component: () => import("./pages/Knowledge.vue"), meta: { needs: "kb.manage" } },
    { path: "/review", component: () => import("./pages/Review.vue"), meta: { needs: "kb.manage" } },
    { path: "/capabilities", component: () => import("./pages/Capabilities.vue"), meta: { needs: "pipeline.use" } },
    { path: "/semantics", component: () => import("./pages/Semantics.vue"), meta: { needs: "semantics.view" } },
    { path: "/prompts", component: () => import("./pages/Prompts.vue"), meta: { needs: "prompts.manage" } },
  ],
  menu: [
    { group: "开发", order: 10, path: "/", title: "需求工作台", icon: Grid, needs: "pipeline.use" },
    { group: "开发", order: 20, path: "/new", title: "提交需求", icon: CirclePlus, needs: "pipeline.use" },
    { group: "开发", order: 30, path: "/assistant", title: "设计助手", icon: ChatDotRound, needs: "pipeline.use" },
    { group: "资源", order: 20, path: "/kb", title: "知识库", icon: Reading, needs: "kb.manage" },
    { group: "资源", order: 30, path: "/review", title: "知识审核", icon: Stamp, needs: "kb.manage", count: pendingReviews },
    { group: "管理", order: 10, path: "/capabilities", title: "能力需求与通知", icon: Bell, needs: "pipeline.use", count: unreadNotes, bell: true },
    { group: "管理", order: 20, path: "/semantics", title: "语义复盘", icon: DataAnalysis, needs: "semantics.view" },
    { group: "管理", order: 40, path: "/prompts", title: "提示词", icon: EditPen, needs: "prompts.manage" },
  ],
  refresh: refreshReviewCount,
};
export default plugin;
