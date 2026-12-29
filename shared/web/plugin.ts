// What a part of the web site (platform, pipeline) hands to the page frame (platform/web/src/App.vue).
import type { Component, Ref } from "vue";
import type { RouteRecordRaw } from "vue-router";

export interface MenuItem {
  group: string; // 开发 / 资源 / 管理
  order: number; // position inside the group
  path: string;
  title: string;
  icon: Component;
  needs?: string; // permission to see it (kbe_platform/permissions.py)
  count?: Ref<number>; // number shown behind the title
  bell?: boolean; // also shown as the bell in the top bar
}

export interface WebPlugin {
  routes: RouteRecordRaw[]; // meta.needs: permission; meta.menu: menu entry to highlight
  menu: MenuItem[];
  refresh?: () => unknown; // updates the counts, called for users with pipeline.use
}
