// Who is signed in, and what their role may open. Roles: admin (管理员), developer (开发人员), user (普通用户).
import { ref } from "vue";
import { api, ApiError } from "./api";

export type Role = "admin" | "developer" | "user";
export interface Me {
  id: number;
  username: string;
  display_name: string;
  role: Role;
  role_name: string;
  is_admin: boolean;
  local: boolean;
  login: boolean; // password login (server edition); false = local edition or header dev mode
  version: string;
  web_build: string;
}

export const me = ref<Me | null>(null);
// set when the server runs a newer version than the page was loaded with
export const updateReady = ref(false);
let loadedWith = "";

export async function loadMe(): Promise<Me | null> {
  try {
    me.value = await api<Me>("/api/me");
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) me.value = null;
    else throw e;
  }
  if (me.value) {
    const stamp = `${me.value.version}|${me.value.web_build}`;
    if (!loadedWith) loadedWith = stamp;
    else if (stamp !== loadedWith) updateReady.value = true;
  }
  return me.value;
}

const RANK: Record<Role, number> = { user: 0, developer: 1, admin: 2 };
export const allows = (need: Role | undefined) => !need || (!!me.value && RANK[me.value.role] >= RANK[need]);
export const home = () => (me.value && me.value.role === "user" ? "/releases" : "/");
