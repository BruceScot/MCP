<script setup lang="ts">
import PageHeader from "@shared/components/PageHeader.vue";
import McpPackages from "../components/McpPackages.vue";
import ProgramBuilds from "../components/ProgramBuilds.vue";
import ActivityLog from "../components/ActivityLog.vue";
import { onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, fmtTime, post, stackLabel, stackTag } from "@shared/api";
import { can, me } from "@shared/session";

const nodes = ref<any[]>([]);
const tokens = ref<any[]>([]);
const name = ref("我的电脑");
const created = ref<string | null>(null);
const bridge = ref<any>(null); // the released KBE Bridge package
const load = () => {
  api<any[]>("/api/nodes").then((r) => (nodes.value = r)).catch((e) => ElMessage.error(e.message));
  api("/api/bridge-package").then((r) => (bridge.value = r.current)).catch(() => undefined);
  api<any[]>("/api/bridge-tokens").then((r) => (tokens.value = r)).catch(() => undefined);
};
let timer = 0;
onMounted(() => { load(); timer = window.setInterval(load, 5000); });
onBeforeUnmount(() => clearInterval(timer));
const wsUrl = () => `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/bridge`;
async function create() {
  const r = await post("/api/bridge-tokens", { name: name.value });
  created.value = `server_url = "${wsUrl()}"\ntoken = "${r.token}"`;
  load();
}
// A file made for this user (it carries a new token): the browser saves what the platform returns.
async function save(path: string, filename: string, done: string) {
  const r = await fetch(path, { method: "POST" });
  if (!r.ok) {
    const detail = await r.json().then((j) => j.detail).catch(() => "");
    return ElMessage.error(detail || "生成文件失败");
  }
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
  ElMessage.success(done);
  load();
}
const downloadInstaller = () =>
  save("/api/bridge-installer", `KBE-Bridge-${bridge.value?.version ?? ""}.zip`, "已下载安装包：解压到要安装的文件夹，双击其中的 install.cmd（内含连接令牌，请勿发给别人）");
const downloadConfig = () => save("/api/bridge-config", "bridge.toml", "已下载 bridge.toml（内含新的连接令牌，请勿发给别人）");
const mb = (n: number) => `${(n / 1048576).toFixed(1)} MB`;
const UPDATE: Record<string, string> = { ok: "", waiting: "warning", installing: "warning", restarting: "warning", manual: "danger", failed: "danger", none: "" };
async function revoke(t: any) {
  await ElMessageBox.confirm("吊销后使用它的 Bridge 将无法再连接。", "吊销令牌", { type: "warning" });
  await api(`/api/bridge-tokens/${t.id}`, { method: "DELETE" });
  load();
}
const copy = () => navigator.clipboard?.writeText(created.value ?? "").then(() => ElMessage.success("已复制"));
const dotnet = (n: any) => n.info?.info?.dotnet;
const java = (n: any) => n.info?.info?.java;
const compiler = (n: any) => {
  if (n.stack === "teamcenter") {
    const j = java(n);
    return j ? (j.tcjava ? `javac · Java ${j.java_version}` : j.javac ? "缺少 SOA 库" : "没有 JDK") : "-";
  }
  const d = dotnet(n);
  return d ? `${d.compiler}${d.csharp ? " · C# " + d.csharp_version : ""}${d.vbnet ? " · VB" : ""}${d.interop ? " · 强类型" : ""}` : "-";
};
</script>

<template>
  <div class="page">
    <PageHeader title="执行节点" subtitle="运行 KBE Bridge 的电脑：CATIA 节点是设计师电脑，Teamcenter 节点连接测试服务器。本地版（kbe-local）会自动连接本机" />
    <ProgramBuilds v-if="can('programs.publish')" />
    <el-card v-if="!me?.local">
      <template #header><b>安装 KBE Bridge</b><span class="muted sub">在自己的电脑上装一次，就能在 CATIA 中测试和运行工具；不用安装 Python，以后自动更新</span></template>
      <div v-if="bridge" class="install">
        <el-button type="primary" size="large" @click="downloadInstaller">下载安装包</el-button>
        <div>
          <div>KBE Bridge {{ bridge.version }}<span class="cell-sub"> · {{ mb(bridge.size) }}{{ bridge.python ? ` · 含 Python ${bridge.python}` : "" }}</span>，已包含您的连接配置。</div>
          <ol class="steps">
            <li>把下载的 zip <b>解压到要安装的文件夹</b>（例如 <code>D:\KBE-Bridge</code>，任何有写权限的文件夹都可以，不需要管理员权限）。</li>
            <li>双击其中的 <code>install.cmd</code>：在桌面创建“KBE Bridge”，可选开机自动启动，并立即启动。</li>
            <li>启动 CATIA，下面的列表出现您的电脑即可使用。</li>
          </ol>
          <div class="cell-sub">安装包内含您的连接令牌，请勿转发给别人；每台电脑各下载一次。重装时先关闭正在运行的 KBE Bridge 窗口再解压覆盖。只需要新的令牌时，可以单独<el-link type="primary" @click="downloadConfig">下载 bridge.toml</el-link>，放到 install.cmd 旁边。</div>
        </div>
      </div>
      <el-tag v-else type="info">管理员还没有发布 KBE Bridge 安装包</el-tag>
    </el-card>
    <el-card>
      <template #header><b>{{ can('nodes.manage') ? "节点" : "我的电脑" }}</b><span class="muted sub">{{ nodes.filter((n) => n.online).length }} 个在线 / 共 {{ nodes.length }} 个</span></template>
      <el-table :data="nodes" empty-text="还没有节点连接过：在下方创建令牌，配置并启动 KBE Bridge">
        <el-table-column label="节点" min-width="150">
          <template #default="{ row }"><b>{{ row.hostname }}</b><div class="cell-sub">{{ row.user }}<template v-if="row.ip"> · {{ row.ip }}</template></div></template>
        </el-table-column>
        <el-table-column label="技术栈" width="110"><template #default="{ row }"><el-tag size="small" effect="plain" :type="stackTag(row.stack)">{{ stackLabel(row.stack) }}</el-tag></template></el-table-column>
        <el-table-column label="状态" width="130">
          <template #default="{ row }">
            <el-tag :type="row.online ? 'success' : 'info'" size="small">{{ row.online ? "在线" : "离线" }}</el-tag>
            <div v-if="row.online" class="cell-sub">{{ row.live?.queue?.holder ? `正在${row.live.queue.holder.label}` : row.live?.updating ? "正在更新 catia-mcp" : row.live?.busy_task ? `执行任务 #${row.live.busy_task}` : "空闲" }}</div>
            <div v-if="row.online && row.live?.queue?.waiting?.length" class="cell-sub" :title="row.live.queue.waiting.map((w: any) => w.label).join('\n')">排队 {{ row.live.queue.waiting.length }} 个：{{ row.live.queue.waiting.map((w: any) => w.label).join("；") }}</div>
          </template>
        </el-table-column>
        <el-table-column label="MCP 服务" min-width="180">
          <template #default="{ row }">
            <template v-if="row.live">
              <span v-if="row.live.updating">正在更新</span>
              <template v-else-if="row.live.mcp_ready">{{ row.live.mcp_package?.version ?? row.live.mcp_server }}<div class="cell-sub">{{ row.live.tools }} 个工具</div></template>
              <span v-else class="warn">启动中</span>
            </template>
            <span v-else>-</span>
          </template>
        </el-table-column>
        <el-table-column label="Bridge 版本" min-width="150">
          <template #default="{ row }">
            {{ row.live?.bridge_version ?? row.info?.bridge_version ?? "-" }}
            <div v-if="row.bridge_update && row.bridge_update.state !== 'ok'" class="cell-sub">
              <el-tag size="small" :type="UPDATE[row.bridge_update.state] || 'info'">{{ row.bridge_update.detail }}</el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="编译" min-width="150"><template #default="{ row }">{{ compiler(row) }}</template></el-table-column>
        <el-table-column label="最后在线" width="168"><template #default="{ row }">{{ fmtTime(row.last_seen_at) }}</template></el-table-column>
      </el-table>
    </el-card>
    <ActivityLog v-if="can('nodes.manage')" />
    <McpPackages v-if="can('programs.publish')" />
    <el-card>
      <template #header>
        <div class="toolbar"><span><b>{{ can('nodes.manage') ? "Bridge 令牌（所有用户）" : "我的 Bridge 令牌" }}</b><span class="muted sub">Bridge 用它连接平台；每次下载安装包或 bridge.toml 都会生成一个新令牌。同一台电脑装了新的 Bridge 并连上后，这台电脑的旧令牌自动作废；下载后 7 天没有连接过的令牌自动过期</span></span><span class="token-new" title="手动配置 Bridge 时用（开发环境、Teamcenter 节点）；一般用上面的“下载安装包”即可"><el-input v-model="name" placeholder="电脑名称" /><el-button @click="create">手动创建令牌</el-button></span></div>
      </template>
      <el-table :data="tokens" empty-text="还没有令牌">
        <el-table-column v-if="can('nodes.manage')" label="用户" width="110"><template #default="{ row }">{{ row.user }}</template></el-table-column>
        <el-table-column label="名称" min-width="150"><template #default="{ row }">{{ row.name === "local" ? "平台自带 Bridge" : row.name }}<div class="cell-sub"><code>{{ row.prefix }}…</code></div></template></el-table-column>
        <el-table-column label="状态" width="90"><template #default="{ row }"><el-tag :type="row.revoked ? 'info' : 'success'" size="small">{{ row.revoked ? "已吊销" : "有效" }}</el-tag></template></el-table-column>
        <el-table-column label="最后连接的电脑" min-width="170">
          <template #default="{ row }">
            <template v-if="row.last_host || row.last_ip"><b>{{ row.last_host || "-" }}</b><div class="cell-sub">{{ row.last_ip || "-" }}</div></template>
            <span v-else class="muted">从未连接</span>
          </template>
        </el-table-column>
        <el-table-column label="最后使用" width="168"><template #default="{ row }">{{ fmtTime(row.last_used_at) }}</template></el-table-column>
        <el-table-column width="90"><template #default="{ row }"><el-button v-if="!row.revoked" size="small" type="danger" plain @click="revoke(row)">吊销</el-button></template></el-table-column>
      </el-table>
    </el-card>
    <el-dialog :model-value="created !== null" title="令牌已创建（只显示这一次）" width="min(700px, 94vw)" @close="created = null">
      <p>把下面两行写入 <code>%APPDATA%\KBE\bridge.toml</code>（可先运行 <code>kbe-bridge init-config</code> 生成模板），启动 CATIA 后运行 <code>kbe-bridge run</code>。
        Teamcenter 节点还要在配置中写 <code>stack = "teamcenter"</code>、<code>tc_mcp_jar</code>、<code>soa_libs</code>，并在环境变量中设置测试账号（见部署文档）：</p>
      <pre class="log">{{ created }}</pre>
      <template #footer><el-button @click="copy">复制</el-button><el-button type="primary" @click="created = null">完成</el-button></template>
    </el-dialog>
  </div>
</template>

<style scoped>
.cell-sub { font-size: 12px; color: var(--kbe-text-3); }
.warn { color: var(--kbe-orange); }
.sub { margin-left: 10px; font-size: 12.5px; font-weight: 400; }
.token-new { display: flex; gap: 8px; }
.install { display: flex; gap: 16px; align-items: flex-start; flex-wrap: wrap; line-height: 1.7; }
.install > div { flex: 1; min-width: 240px; }
.steps { margin: 0; padding-left: 20px; line-height: 2.2; font-size: 14px; }
.steps li .el-button, .steps li .el-tag { margin: 0 8px; }
.cell-sub :deep(.el-tag) { white-space: normal; height: auto; line-height: 1.4; padding: 2px 6px; }
.token-new .el-input { width: 160px; }
</style>
