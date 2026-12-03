<script setup lang="ts">
import PageHeader from "../components/PageHeader.vue";
import McpPackages from "../components/McpPackages.vue";
import { onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, fmtTime, post } from "../api";

const nodes = ref<any[]>([]);
const tokens = ref<any[]>([]);
const name = ref("我的电脑");
const created = ref<string | null>(null);
const load = () => {
  api<any[]>("/api/nodes").then((r) => (nodes.value = r)).catch((e) => ElMessage.error(e.message));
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
async function revoke(t: any) {
  await ElMessageBox.confirm("吊销后使用它的 Bridge 将无法再连接。", "吊销令牌", { type: "warning" });
  await api(`/api/bridge-tokens/${t.id}`, { method: "DELETE" });
  load();
}
const copy = () => navigator.clipboard?.writeText(created.value ?? "").then(() => ElMessage.success("已复制"));
const dotnet = (n: any) => n.info?.info?.dotnet;
</script>

<template>
  <div class="page">
    <PageHeader title="执行节点" subtitle="运行 CATIA 和 KBE Bridge 的电脑。本地版（kbe-local）会自动连接本机，无需创建令牌" />
    <el-card>
      <el-table :data="nodes">
        <el-table-column prop="hostname" label="节点" min-width="120" />
        <el-table-column prop="user" label="用户" width="110" />
        <el-table-column label="状态" width="80"><template #default="{ row }"><el-tag :type="row.online ? 'success' : 'info'" size="small">{{ row.online ? "在线" : "离线" }}</el-tag></template></el-table-column>
        <el-table-column label="catia-mcp" min-width="190">
          <template #default="{ row }">
            <template v-if="row.live"><el-tag v-if="row.live.updating" type="warning" size="small">正在更新</el-tag><el-tag v-else-if="row.live.mcp_ready" size="small">{{ row.live.mcp_package?.version ?? row.live.mcp_server }} · {{ row.live.tools }} 个工具</el-tag><el-tag v-else type="warning" size="small">启动中</el-tag></template>
            <span v-else>-</span>
          </template>
        </el-table-column>
        <el-table-column label=".NET 编译" min-width="170">
          <template #default="{ row }">
            <span v-if="dotnet(row)">{{ dotnet(row).compiler }}{{ dotnet(row).csharp ? " · C# " + dotnet(row).csharp_version : "" }}{{ dotnet(row).vbnet ? " · VB" : "" }}{{ dotnet(row).interop ? " · 强类型" : "" }}</span>
            <span v-else>-</span>
          </template>
        </el-table-column>
        <el-table-column label="正在执行" width="110"><template #default="{ row }">{{ row.live?.updating ? "更新 catia-mcp" : row.live?.busy_task ? `任务 #${row.live.busy_task}` : "-" }}</template></el-table-column>
        <el-table-column label="最后在线" width="170"><template #default="{ row }">{{ fmtTime(row.last_seen_at) }}</template></el-table-column>
      </el-table>
    </el-card>
    <McpPackages />
    <el-card>
      <template #header>
        <div class="toolbar"><b>我的 Bridge 令牌</b><span><el-input v-model="name" style="width: 160px; margin-right: 8px" /><el-button type="primary" @click="create">创建令牌</el-button></span></div>
      </template>
      <el-table :data="tokens">
        <el-table-column prop="name" label="名称" />
        <el-table-column label="前缀"><template #default="{ row }"><code>{{ row.prefix }}…</code></template></el-table-column>
        <el-table-column label="状态"><template #default="{ row }"><el-tag :type="row.revoked ? 'info' : 'success'" size="small">{{ row.revoked ? "已吊销" : "有效" }}</el-tag></template></el-table-column>
        <el-table-column label="最后使用"><template #default="{ row }">{{ fmtTime(row.last_used_at) }}</template></el-table-column>
        <el-table-column width="90"><template #default="{ row }"><el-button v-if="!row.revoked" size="small" type="danger" plain @click="revoke(row)">吊销</el-button></template></el-table-column>
      </el-table>
    </el-card>
    <el-dialog :model-value="created !== null" title="令牌已创建（只显示这一次）" width="min(700px, 94vw)" @close="created = null">
      <p>把下面两行写入 <code>%APPDATA%\KBE\bridge.toml</code>（可先运行 <code>kbe-bridge init-config</code> 生成模板），启动 CATIA 后运行 <code>kbe-bridge run</code>：</p>
      <pre class="log">{{ created }}</pre>
      <template #footer><el-button @click="copy">复制</el-button><el-button type="primary" @click="created = null">完成</el-button></template>
    </el-dialog>
  </div>
</template>
