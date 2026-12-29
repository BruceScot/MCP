<script setup lang="ts">
// Admins: build the KBE Bridge package and the catia-mcp package on the platform server and release them.
// Connected bridges update themselves when their CATIA is idle.
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, fmtTime, post } from "@shared/api";

const view = ref<any>(null);
const form = ref({ bridge: { version: "", with_python: false }, mcp: { version: "", source: false } });
const starting = ref("");
const logOf = ref<{ id: number; title: string; text: string } | null>(null);
let timer = 0;

async function load(first = false) {
  try {
    const v = await api<any>("/api/builds");
    view.value = v;
    if (first || !form.value.bridge.version) form.value.bridge.version = v.bridge.next_version;
    if (first || !form.value.mcp.version) form.value.mcp.version = v.mcp.next_version;
    if (first) form.value.mcp.source = !v.mcp.compiler;
    if (logOf.value && (v.running?.id === logOf.value.id || first)) await showLog(logOf.value.id, logOf.value.title);
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
onMounted(() => {
  load(true);
  timer = window.setInterval(() => (view.value?.running ? load() : undefined), 2000);
});
onBeforeUnmount(() => clearInterval(timer));

const running = computed(() => view.value?.running);

async function build(what: "bridge" | "mcp") {
  const f = form.value[what];
  const label = what === "bridge" ? "KBE Bridge 安装包" : "catia-mcp 包";
  try {
    await ElMessageBox.confirm(
      `在平台服务器上打包 ${label} ${f.version}，完成后立即发布：在线的电脑会在 CATIA 空闲时自动更新。打包需要几分钟。`,
      "打包并发布",
      { confirmButtonText: "开始打包" },
    );
  } catch {
    return;
  }
  starting.value = what;
  try {
    const b = await post<any>("/api/builds", { what, ...f });
    logOf.value = { id: b.id, title: `${b.label} ${b.version}`, text: "" };
    await load();
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    starting.value = "";
  }
}

async function showLog(id: number, title: string) {
  const r = await fetch(`/api/builds/${id}/log`);
  logOf.value = { id, title, text: r.ok ? await r.text() : "读取日志失败" };
}

async function republish(p: any) {
  try {
    await ElMessageBox.confirm(`把 KBE Bridge ${p.version} 设为当前版本？在线的电脑会更新（或退回）到这个版本。`, "重新发布", { type: "warning" });
    await post(`/api/bridge-packages/${p.id}/publish`, {});
    ElMessage.success("已发布");
    load();
  } catch (e: any) {
    if (e !== "cancel" && e !== "close") ElMessage.error(e.message ?? String(e));
  }
}

const STATE: Record<string, [string, string]> = { running: ["正在打包", "warning"], ok: ["已发布", "success"], failed: ["失败", "danger"] };
const mb = (n: number) => `${(n / 1048576).toFixed(1)} MB`;
</script>

<template>
  <el-card v-if="view">
    <template #header><b>程序发布</b><span class="muted sub">在平台服务器上打包并发布；用户电脑上的 Bridge 和 catia-mcp 在 CATIA 空闲时自动更新</span></template>
    <div class="grid">
      <div class="box">
        <div class="head"><b>KBE Bridge 安装包</b><span class="muted small">当前 {{ view.bridge.current ?? "未发布" }}</span></div>
        <div class="muted small">用户电脑上的连接程序（自带 Python 运行环境）。用户在“我的电脑”下载安装程序安装。</div>
        <div v-if="view.bridge.blocked" class="blocked small">{{ view.bridge.blocked }}</div>
        <div class="row">
          <el-input v-model="form.bridge.version" placeholder="版本号" style="width: 130px" />
          <el-checkbox v-model="form.bridge.with_python">含 Python 工具运行环境</el-checkbox>
          <el-button type="primary" :disabled="!!view.bridge.blocked || !!running" :loading="starting === 'bridge' || running?.what === 'bridge'" @click="build('bridge')">打包并发布</el-button>
        </div>
        <div class="muted small">“含 Python 工具运行环境”：再带一个 Python 和 pywin32，用于运行 Python 语言的 KBE 工具（打包时从 python.org 下载，包大约多 30 MB）。</div>
      </div>
      <div class="box">
        <div class="head"><b>catia-mcp 包</b><span class="muted small">当前 {{ view.mcp.current ?? "未发布" }}</span></div>
        <div class="muted small">Bridge 用来操作 CATIA 的服务，用户电脑上没有源码。Bridge 连上平台后自动安装。</div>
        <div v-if="view.mcp.blocked" class="blocked small">{{ view.mcp.blocked }}</div>
        <div class="row">
          <el-input v-model="form.mcp.version" placeholder="版本号" style="width: 130px" />
          <el-switch v-model="form.mcp.source" :disabled="!view.mcp.compiler" active-text="源码包（试用）" inactive-text="编译" />
          <el-button type="primary" :disabled="!!view.mcp.blocked || !!running" :loading="starting === 'mcp' || running?.what === 'mcp'" @click="build('mcp')">打包并发布</el-button>
        </div>
        <div v-if="!view.mcp.compiler" class="muted small">服务器上没有 Nuitka 编译器，只能打源码包（用户电脑上能看到 catia-mcp 源码，适合内部试用）。正式发布：服务器安装 Visual Studio Build Tools（C++）后运行 <code>pip install nuitka</code>。</div>
      </div>
    </div>

    <el-table v-if="view.builds.length" :data="view.builds" size="small" class="hist">
      <el-table-column label="打包" min-width="170"><template #default="{ row }"><b>{{ row.label }}</b> {{ row.version }}<div class="muted small">{{ row.user }} · {{ fmtTime(row.started_at) }}</div></template></el-table-column>
      <el-table-column label="结果" min-width="220">
        <template #default="{ row }"><el-tag size="small" :type="(STATE[row.state]?.[1] as any)">{{ STATE[row.state]?.[0] }}</el-tag><span class="small detail">{{ row.detail }}</span></template>
      </el-table-column>
      <el-table-column width="90"><template #default="{ row }"><el-button size="small" link type="primary" @click="showLog(row.id, `${row.label} ${row.version}`)">日志</el-button></template></el-table-column>
    </el-table>

    <div v-if="logOf" class="logbox">
      <div class="head"><b>打包日志：{{ logOf.title }}</b><el-button size="small" link @click="logOf = null">关闭</el-button></div>
      <pre class="log">{{ logOf.text || "（还没有输出）" }}</pre>
    </div>

    <details v-if="view.bridge.packages.length" class="older">
      <summary class="small">KBE Bridge 历史版本（可重新发布，用于退回）</summary>
      <el-table :data="view.bridge.packages" size="small">
        <el-table-column label="版本" min-width="120"><template #default="{ row }"><b>{{ row.version }}</b><el-tag v-if="row.current" size="small" type="success" style="margin-left: 6px">当前</el-tag></template></el-table-column>
        <el-table-column label="大小" width="90"><template #default="{ row }">{{ mb(row.size) }}</template></el-table-column>
        <el-table-column label="说明" min-width="160"><template #default="{ row }">{{ row.note }}{{ row.python ? ` · 含 Python ${row.python}` : "" }}</template></el-table-column>
        <el-table-column label="发布时间" min-width="150"><template #default="{ row }">{{ fmtTime(row.published_at) }}</template></el-table-column>
        <el-table-column width="100"><template #default="{ row }"><el-button v-if="!row.current" size="small" plain @click="republish(row)">重新发布</el-button></template></el-table-column>
      </el-table>
    </details>
  </el-card>
</template>

<style scoped>
.sub { margin-left: 10px; font-size: 12.5px; font-weight: 400; }
.small { font-size: 12px; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 12px; }
.box { border: 1px solid var(--kbe-sep); border-radius: 12px; padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.head { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.row { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.blocked { color: var(--kbe-orange); }
.hist { margin-top: 14px; }
.detail { margin-left: 8px; }
.logbox { margin-top: 12px; }
.log { max-height: 320px; overflow: auto; white-space: pre-wrap; word-break: break-all; font-size: 12px; background: var(--kbe-surface-2); padding: 10px; border-radius: 8px; }
.older { margin-top: 12px; }
.older summary { cursor: pointer; color: var(--kbe-text-3); margin-bottom: 6px; }
</style>
