<script setup lang="ts">
// Sign in / register (server edition). Self-registration creates a 普通用户; an admin grants other roles.
import { onMounted, reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api, post } from "@shared/api";
import { home, loadMe } from "@shared/session";

const route = useRoute();
const router = useRouter();
const tab = ref<"login" | "register">("login");
const busy = ref(false);
const minLen = ref(8);
const form = reactive({ username: "", display_name: "", password: "", password2: "" });

onMounted(async () => {
  try {
    const cfg = await api("/api/auth/config");
    minLen.value = cfg.min_password;
    if (!cfg.login) {
      // local edition / development: nobody signs in
      await loadMe();
      router.replace(home());
    }
  } catch {
    /* server unreachable: the form shows the error on submit */
  }
});

async function submit() {
  if (!form.username.trim() || !form.password) return ElMessage.warning("请填写用户名和密码");
  if (tab.value === "register" && form.password !== form.password2) return ElMessage.warning("两次输入的密码不一样");
  busy.value = true;
  try {
    if (tab.value === "login") await post("/api/auth/login", { username: form.username, password: form.password });
    else await post("/api/auth/register", { username: form.username, display_name: form.display_name, password: form.password });
    await loadMe();
    const next = typeof route.query.next === "string" && route.query.next.startsWith("/") ? route.query.next : home();
    router.replace(next);
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="login-page">
    <div class="login-card">
      <div class="login-brand"><span class="logo">K</span><div><b>KBE 智能开发平台</b><small>CATIA 知识工程工具的开发与使用</small></div></div>
      <el-segmented v-model="tab" :options="[{ label: '登录', value: 'login' }, { label: '注册', value: 'register' }]" block />
      <el-form label-position="top" class="login-form" @submit.prevent="submit">
        <el-form-item label="用户名">
          <el-input v-model="form.username" autocomplete="username" placeholder="字母、数字和 _ . @ -" />
        </el-form-item>
        <el-form-item v-if="tab === 'register'" label="显示名称">
          <el-input v-model="form.display_name" placeholder="如：张三（可不填）" />
        </el-form-item>
        <el-form-item label="密码">
          <el-input v-model="form.password" type="password" show-password :autocomplete="tab === 'login' ? 'current-password' : 'new-password'" />
        </el-form-item>
        <el-form-item v-if="tab === 'register'" label="再输入一次密码">
          <el-input v-model="form.password2" type="password" show-password autocomplete="new-password" />
        </el-form-item>
        <p v-if="tab === 'register'" class="hint">密码至少 {{ minLen }} 位，同时包含字母和数字。注册后是普通用户，可以运行工具库中的工具；需要开发工具时请联系管理员开通。</p>
        <el-button type="primary" native-type="submit" :loading="busy" class="login-btn">{{ tab === "login" ? "登录" : "注册并登录" }}</el-button>
      </el-form>
    </div>
  </div>
</template>

<style scoped>
.login-page { min-height: 100vh; display: grid; place-items: center; padding: 24px 16px; box-sizing: border-box; background: var(--kbe-bg, var(--el-bg-color-page)); }
.login-card {
  width: 100%; max-width: 380px; box-sizing: border-box; padding: 28px 24px; border-radius: 16px;
  background: var(--el-bg-color); border: 1px solid var(--kbe-sep, var(--el-border-color-lighter)); box-shadow: 0 8px 30px rgba(0, 0, 0, 0.08);
}
.login-brand { display: flex; align-items: center; gap: 12px; margin-bottom: 20px; }
.login-brand b { display: block; font-size: 17px; }
.login-brand small { display: block; font-size: 12px; color: var(--kbe-text-2, var(--el-text-color-secondary)); }
.logo {
  width: 40px; height: 40px; border-radius: 10px; display: grid; place-items: center; color: #fff; font-weight: 700; font-size: 19px; flex: none;
  background: linear-gradient(145deg, #5ac8fa, #0071e3 55%, #5e5ce6);
}
.login-form { margin-top: 18px; }
.hint { font-size: 12px; color: var(--kbe-text-2, var(--el-text-color-secondary)); margin: 0 0 14px; line-height: 1.6; }
.login-btn { width: 100%; }
</style>
