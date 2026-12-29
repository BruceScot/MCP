<script setup lang="ts">
// Start-up settings of the local edition (kbe-local.toml); hidden when the platform was not started by kbe-local
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { api } from "@shared/api";

const cfg = ref<any>(null);
const form = reactive<Record<string, any>>({});
const saving = ref(false);
const restart = ref(false);

function fill(c: any) {
  cfg.value = c;
  for (const i of c?.items ?? []) form[i.name] = i.value;
}
const groups = computed(() => {
  const out: Record<string, any[]> = {};
  for (const i of cfg.value?.items ?? []) (out[i.group] ??= []).push(i);
  return out;
});
const changes = computed(() =>
  Object.fromEntries((cfg.value?.items ?? []).filter((i: any) => form[i.name] !== i.value).map((i: any) => [i.name, form[i.name]])),
);

onMounted(async () => {
  try {
    fill(await api("/api/system/local-config"));
  } catch (e: any) {
    ElMessage.error(e.message);
  }
});

async function save() {
  saving.value = true;
  try {
    const r = await api("/api/system/local-config", { method: "PUT", body: JSON.stringify(changes.value) });
    fill(r);
    if (r.changed.length) {
      restart.value = true;
      ElMessage.success(`已保存：${r.changed.join("、")}`);
    } else ElMessage.info("没有改动");
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <el-card v-if="cfg" style="margin-bottom: 16px">
    <template #header>
      <b>启动配置</b>
      <span class="muted" style="margin-left: 8px">重启平台后生效；保存在 {{ cfg.path }}</span>
    </template>
    <el-alert
      v-if="restart"
      type="warning"
      :closable="false"
      show-icon
      title="已保存，重启后生效：关闭启动窗口，再运行 start-local.bat"
      style="margin-bottom: 12px"
    />
    <el-form label-width="170px">
      <template v-for="(items, group) in groups" :key="group">
        <el-divider content-position="left">{{ group }}</el-divider>
        <el-form-item v-for="i in items" :key="i.name" :label="i.label">
          <el-switch v-if="i.type === 'bool'" v-model="form[i.name]" />
          <el-input-number
            v-else-if="i.type === 'int'"
            v-model="form[i.name]"
            :min="i.low"
            :max="i.high"
            :precision="0"
            :value-on-clear="i.value"
            style="width: 200px"
          />
          <el-select v-else-if="i.options.length" v-model="form[i.name]" style="width: 200px">
            <el-option v-for="o in i.options" :key="o" :value="o" :label="o" />
          </el-select>
          <el-input
            v-else
            v-model="form[i.name]"
            :type="i.secret ? 'password' : 'text'"
            :show-password="i.secret"
            :autocomplete="i.secret ? 'new-password' : 'off'"
            :placeholder="i.secret ? (i.set ? '已设置，留空不修改' : '未设置，使用自带的 SQLite') : ''"
            style="max-width: 460px"
          />
          <div v-if="i.help" class="help">{{ i.help }}</div>
        </el-form-item>
      </template>
      <el-form-item>
        <el-button type="primary" :loading="saving" :disabled="!Object.keys(changes).length" @click="save">保存启动配置</el-button>
      </el-form-item>
    </el-form>
  </el-card>
</template>

<style scoped>
.help { width: 100%; font-size: 12px; line-height: 1.5; color: var(--kbe-text-3); }
</style>
