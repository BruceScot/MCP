// Who is signed in, and what they may do. Pages ask for a permission, never for a role.
import { ref } from "vue";
import { api, ApiError } from "./api";

export interface Me {
  id: number;
  username: string;
  display_name: string;
  role: string;
  role_name: string;
  permissions: string[];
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

// Permissions are named in platform/server/src/kbe_platform/permissions.py, which also says which role has them.
export const can = (permission: string | undefined) => !permission || !!me.value?.permissions.includes(permission);
export const home = () => (can("pipeline.use") ? "/" : "/releases");
