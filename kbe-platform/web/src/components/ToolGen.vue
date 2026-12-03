<script setup lang="ts">
// Administrators: catia-mcp tools written by the model for capability requests. Review / edit the code (checked
// statically and by importing it with the real catia-mcp registry), approve, then build a package with every
// approved module and publish it to the nodes.
import { computed, onMounted, onUnmounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import CodeEditor from "./CodeEditor.vue";
import { api, fmtTime, post, type TagType } from "../api";

defineProps<{ generating: number | null }>();
const emit = defineEmits<{ (e: "changed"): void }>();

const STATUS: Record<string, { type: TagType; text: string }> = {
  draft: { type: "warning", text: "待审核" },
  approved: { type: "success", text: "已采用" },
  retired: { type: "info", text: "已停用" },
};
const view = ref<any>(null);
const edits = reactive<Record<number, string>>({});
const busy = ref<string>("");
const free = reactive({ title: "", description: "" });
const build = reactive({ version: "", compiled: true, publish: false });
let timer: number | undefined;

const approved = computed(() => (view.value?.tools ?? []).filter((t: any) => t.status === "approved"));
const running = computed(() => view.value?.build?.state === "running");

async function load() {
  try {
    const v = await api("/api/toolgen");
    view.value = v;
    for (const t of v.tools) edits[t.id] ??= t.code;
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
    if (r?.id) edits[r.id] = r.code;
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

const generate = (requestId: number | null) =>
  act(`gen-${requestId ?? "free"}`, () => post("/api/toolgen/generate", requestId ? { request_id: requestId } : free), "已生成，请审核代码和检查结果");
defineExpose({ generate });

const save = (t: any) => act(`save-${t.id}`, () => api(`/api/toolgen/${t.id}`, { method: "PUT", body: JSON.stringify({ code: edits[t.id] }) }), "已保存并重新检查");
const approve = (t: any) => act(`approve-${t.id}`, () => post(`/api/toolgen/${t.id}/approve`), t.request_id ? "已采用；能力需求已采纳，新工具上线后自动通知需求人" : "已采用");
const retire = (t: any) => act(`retire-${t.id}`, () => post(`/api/toolgen/${t.id}/retire`), "已停用，之后的构建不再包含它");
const startBuild = () => act("build", () => post("/api/toolgen/build", build), "已开始构建");

function download(t: any) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([edits[t.id] ?? t.code], { type: "text/x-python" }));
  a.download = `${t.module}.py`;
  a.click();
  URL.revokeObjectURL(a.href);
}
const params = (tool: any) =>
  Object.entries(tool.parameters ?? {}).map(([k, p]: [string, any]) => `${k}${tool.required?.includes(k) ? "" : "?"}${p.description ? `（${p.description}）` : ""}`).join("，") || "无参数";
</script>

<template>
  <div v-if="view" class="toolgen">
    <el-alert v-if="!view.source" type="warning" :closable="false" show-icon title="找不到 catia-mcp 源码，不能生成和构建" description="在服务器 .env 中设置 KBE_CATIA_MCP_SRC（含 src/catia_mcp 和 scripts/build_package.py 的目录；本地版在 kbe-local.toml 的 [platform] catia_mcp_src）" />
    <p v-else class="muted intro">
      在“能力需求”中点 <b>AI 生成工具</b>，或在下面直接描述。模型按 catia-mcp 的约定写一个工具模块；平台做安全检查（只允许 catia-mcp 内部模块和少量标准库，不能读写文件、启动进程）并用真实的 catia-mcp 注册表导入一次。
      你审核、修改代码后点“采用”；采用的模块在下一次构建时打进 catia-mcp 包，发布到执行节点后，对应的能力需求自动标为已发布并通知需求人。生成的代码没有在真实 CATIA 中运行过，请在发布前用一台执行节点试用。
    </p>

    <el-card v-if="view.source" class="free">
      <div class="row">
        <el-input v-model="free.title" placeholder="不针对能力需求：直接描述要新增的 catia-mcp 能力（例如：读取几何集中所有点的坐标）" />
        <el-button :loading="busy === 'gen-free'" :disabled="!free.title.trim()" @click="generate(null)">AI 生成</el-button>
      </div>
      <el-input v-if="free.title" v-model="free.description" type="textarea" :rows="2" placeholder="补充说明（输入、输出、单位）" style="margin-top: 8px" />
    </el-card>
    <div v-if="generating" class="muted">正在为能力需求 #{{ generating }} 生成工具，模型写代码并检查，可能需要一两分钟…</div>

    <el-empty v-if="!view.tools.length" description="还没有生成的工具" />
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
      <div class="check">
        <el-alert v-if="t.check.ok" type="success" :closable="false" show-icon title="检查通过：代码安全检查和 catia-mcp 导入都没有问题" />
        <el-alert v-else type="error" :closable="false" show-icon title="检查没有通过（修改代码后点“保存并检查”，或重新生成）">
          <div v-for="(e, i) in t.check.errors" :key="i" class="pre">{{ e }}</div>
        </el-alert>
        <div v-for="(w, i) in t.check.warnings" :key="'w' + i" class="warn small">⚠ {{ w }}</div>
        <div v-for="tool in t.check.imported" :key="tool.name" class="tool small">
          <b>{{ tool.name }}</b> <span class="muted">（{{ tool.group }} / {{ tool.tier === "read" ? "只读" : "修改模型，执行前请设计师确认" }}）</span>
          <div>{{ tool.description.split("\n")[0] }}</div>
          <div class="muted">参数：{{ params(tool) }}</div>
        </div>
      </div>
      <CodeEditor v-model="edits[t.id]" language="python" :read-only="t.status === 'retired'" :height="360" />
      <div class="actions">
        <template v-if="t.status !== 'retired'">
          <el-button :loading="busy === `save-${t.id}`" :disabled="edits[t.id] === t.code" @click="save(t)">保存并检查</el-button>
          <el-button v-if="t.status === 'draft' && t.request_id" :loading="busy === `gen-${t.request_id}`" @click="generate(t.request_id)">重新生成</el-button>
          <el-button v-if="t.status === 'draft'" type="primary" :disabled="!t.check.ok || edits[t.id] !== t.code" :loading="busy === `approve-${t.id}`" @click="approve(t)">采用</el-button>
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
        <el-checkbox v-model="build.publish">构建后立即发布</el-checkbox>
        <el-button type="primary" :disabled="!approved.length || running" :loading="busy === 'build' || running" @click="startBuild">构建</el-button>
      </div>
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
.check { display: flex; flex-direction: column; gap: 6px; margin-bottom: 10px; }
.pre { white-space: pre-wrap; font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 12px; }
.warn { color: var(--kbe-orange); }
.tool { padding: 6px 10px; border-radius: 10px; background: var(--kbe-fill-2); overflow-wrap: anywhere; }
.actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; align-items: center; }
.actions .el-button + .el-button { margin-left: 0; }
.build { margin-top: 10px; }
.log { max-height: 260px; overflow: auto; font-size: 12px; background: var(--kbe-fill-2); border-radius: 10px; padding: 8px 10px; margin: 6px 0 0; white-space: pre-wrap; word-break: break-all; }
</style>
