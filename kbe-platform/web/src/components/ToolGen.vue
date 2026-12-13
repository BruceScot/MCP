<script setup lang="ts">
// Administrators: catia-mcp tool modules released by "Python（catia-mcp 工具）" requirements (generated, checked,
// tested in CATIA and reviewed in the requirement pipeline). Build a package with every adopted module and publish it.
import { computed, onMounted, onUnmounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import CodeEditor from "./CodeEditor.vue";
import { api, fmtTime, post, type TagType } from "../api";
import { me } from "../session";

const emit = defineEmits<{ (e: "changed"): void }>();

const STATUS: Record<string, { type: TagType; text: string }> = {
  approved: { type: "success", text: "已采用" },
  retired: { type: "info", text: "已停用" },
};
const view = ref<any>(null);
const busy = ref<string>("");
const build = reactive({ version: "", compiled: true, publish: false });
let timer: number | undefined;

const approved = computed(() => (view.value?.tools ?? []).filter((t: any) => t.status === "approved"));
const running = computed(() => view.value?.build?.state === "running");

async function load() {
  try {
    const v = await api("/api/toolgen");
    view.value = v;
    build.version ||= v.default_version;
    if (!v.compiler) build.compiled = false;
    clearTimeout(timer);
    if (v.build.state === "running") timer = window.setTimeout(load, 1500);
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
onMounted(load);
onUnmounted(() => clearTimeout(timer));

async function act(key: string, fn: () => Promise<any>, ok?: string) {
  busy.value = key;
  try {
    const r = await fn();
    if (ok) ElMessage.success(ok);
    await load();
    emit("changed");
    return r;
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    busy.value = "";
  }
}

const retire = (t: any) => act(`retire-${t.id}`, () => post(`/api/toolgen/${t.id}/retire`), "已停用，之后的构建不再包含它");
const startBuild = () => act("build", () => post("/api/toolgen/build", build), "已开始构建");

function download(t: any) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([t.code], { type: "text/x-python" }));
  a.download = `${t.module}.py`;
  a.click();
  URL.revokeObjectURL(a.href);
}
</script>

<template>
  <div v-if="view" class="toolgen">
    <el-alert v-if="!view.source" type="warning" :closable="false" show-icon title="找不到 catia-mcp 源码，不能构建" description="在服务器 .env 中设置 KBE_CATIA_MCP_SRC（含 src/catia_mcp 和 scripts/build_package.py 的目录；本地版在 kbe-local.toml 的 [platform] catia_mcp_src）" />
    <p v-else class="muted intro">
      catia-mcp 的新工具和 C# / Java 工具一样走需求流水线：新建需求时语言选 <b>Python（catia-mcp 工具）</b>，或在“能力需求”中点 <b>转为 MCP 开发需求</b>。
      模型生成工具模块，平台做安全检查并用真实的 catia-mcp 注册表导入，在执行节点上临时加载并在 CATIA 中测试，管理员评审通过后模块在这里“已采用”。
      在下面构建 catia-mcp 包并发布到执行节点后，对应的能力需求自动标为已发布，等待它的任务自动继续。
    </p>

    <el-empty v-if="!view.tools.length" description="还没有采用的工具模块" />
    <el-card v-for="t in view.tools" :key="t.id">
      <template #header>
        <div class="head">
          <el-tag size="small" :type="STATUS[t.status]?.type">{{ STATUS[t.status]?.text }}</el-tag>
          <b>{{ t.module }}.py</b>
          <el-tag v-for="n in t.tool_names" :key="n" size="small" type="info">{{ n }}</el-tag>
          <span class="muted small">
            <template v-if="t.request_id">能力需求 #{{ t.request_id }} · </template>{{ fmtTime(t.created_at) }}<template v-if="t.package_id"> · 已打入包 #{{ t.package_id }}</template>
          </span>
        </div>
      </template>
      <p v-if="t.summary" class="summary">{{ t.summary }}</p>
      <CodeEditor :model-value="t.code" language="python" read-only :height="300" />
      <div class="actions">
        <template v-if="t.status !== 'retired'">
          <el-button type="danger" plain :loading="busy === `retire-${t.id}`" @click="retire(t)">停用</el-button>
        </template>
        <el-button link @click="download(t)">下载代码</el-button>
      </div>
    </el-card>

    <el-card v-if="view.source">
      <template #header><b>构建 catia-mcp 包</b></template>
      <p class="muted small">包含所有“已采用”的模块（{{ approved.length }} 个）和 catia-mcp 现有功能。构建结果登记在“执行节点 → catia-mcp 版本”中，在那里发布或回退。</p>
      <div class="row">
        <el-input v-model="build.version" placeholder="版本号" style="max-width: 260px" />
        <el-switch v-model="build.compiled" :disabled="!view.compiler" active-text="编译（Nuitka）" inactive-text="源码包（仅演示）" />
        <el-checkbox v-if="!me?.login" v-model="build.publish">构建后立即发布</el-checkbox>
        <el-button type="primary" :disabled="!approved.length || running" :loading="busy === 'build' || running" @click="startBuild">构建</el-button>
      </div>
      <div v-if="me?.login" class="muted small">构建后在平台服务器上运行 <code>kbe-admin release mcp --id 包编号</code> 发布到设计师电脑。</div>
      <div v-if="!view.compiler" class="muted small">本机没有 Nuitka，只能构建源码包（设计师电脑上能看到源码，仅用于演示）。正式发布：下载代码放入 catia-mcp/src/catia_mcp/tools/，在 tools/__init__.py 中导入，按“部署文档”编译后上传。</div>
      <div v-if="view.build.state !== 'idle'" class="build">
        <div>
          <el-tag size="small" :type="{ running: 'primary', done: 'success', failed: 'danger' }[view.build.state as string] as TagType">{{ { running: "构建中", done: "完成", failed: "失败" }[view.build.state as string] }}</el-tag>
          <span class="muted small"> {{ view.build.version }} · {{ fmtTime(view.build.started_at) }}</span>
          <router-link v-if="view.build.package_id" to="/nodes" class="small"> 查看包 #{{ view.build.package_id }}</router-link>
        </div>
        <pre class="log">{{ view.build.log.join("\n") }}</pre>
      </div>
    </el-card>
  </div>
  <el-skeleton v-else :rows="4" />
</template>

<style scoped>
.toolgen { display: flex; flex-direction: column; gap: 12px; }
.intro { margin: 0; font-size: 13px; line-height: 1.6; }
.small { font-size: 12px; }
.row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.row .el-input { flex: 1 1 260px; }
.head { display: flex; flex-wrap: wrap; gap: 6px 8px; align-items: center; overflow-wrap: anywhere; }
.summary { margin: 0 0 8px; white-space: pre-wrap; font-size: 13px; }
.actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; align-items: center; }
.actions .el-button + .el-button { margin-left: 0; }
.build { margin-top: 10px; }
.log { max-height: 260px; overflow: auto; font-size: 12px; background: var(--kbe-fill-2); border-radius: 10px; padding: 8px 10px; margin: 6px 0 0; white-space: pre-wrap; word-break: break-all; }
</style>
