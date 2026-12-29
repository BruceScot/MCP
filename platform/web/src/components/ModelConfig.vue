<script setup lang="ts">
// Model configuration (models.toml): interfaces with their API keys, models by role, knowledge-base models, which
// role does which job, repair escalation. Saving writes the file and switches the chat models at once.
import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, post } from "@shared/api";

const emit = defineEmits<{ (e: "saved"): void }>();
const view = ref<any>(null);
const cfg = ref<any>(null);
const saving = ref(false);
const testing = ref(false);
const testResult = ref<any>(null);
const ROLE_ORDER = ["reasoning", "general", "vision", "premium"];

function fill(v: any) {
  view.value = v;
  const c = JSON.parse(JSON.stringify(v.config));
  c.providerList = Object.entries(c.providers).map(([name, p]: [string, any]) => ({ name, ...p, model: p.model ?? "" }));
  c.enabled = Object.fromEntries(ROLE_ORDER.map((r) => [r, !!c.models[r]]));
  for (const r of ROLE_ORDER) c.models[r] ??= { provider: c.providerList[0]?.name ?? "", model: "", profile: "maas", max_output_tokens: null, native_tools: null };
  c.embedOn = !!c.embedding;
  c.embedding ??= { provider: c.providerList[0]?.name ?? "", model: "", dim: 1024 };
  c.rerankOn = !!c.rerank;
  c.rerank ??= { provider: c.providerList[0]?.name ?? "", model: "" };
  c.escalation ??= { repair_after_rounds: 2 };
  cfg.value = c;
}

async function load() {
  try {
    fill(await api("/api/system/models"));
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
onMounted(load);

const providerNames = computed(() => (cfg.value?.providerList ?? []).map((p: any) => p.name).filter(Boolean));
// the model name is set on the interface; roles and knowledge-base models only show it
const modelOf = (provider: string) => cfg.value?.providerList.find((p: any) => p.name === provider)?.model ?? "";

function addProvider() {
  cfg.value.providerList.push({ name: `p${cfg.value.providerList.length + 1}`, base_url: "", api_key: "", api_key_set: false, model: "", timeout_s: 180 });
}
function removeProvider(i: number) {
  cfg.value.providerList.splice(i, 1);
}

function body() {
  const c = cfg.value;
  const providers: any = {};
  for (const p of c.providerList) providers[p.name] = { base_url: p.base_url, api_key: p.api_key, model: p.model, timeout_s: p.timeout_s };
  const models: any = {};
  for (const r of ROLE_ORDER) if (c.enabled[r]) {
    const m = c.models[r];
    models[r] = { provider: m.provider, model: modelOf(m.provider), profile: m.profile || "maas", ...(m.max_output_tokens ? { max_output_tokens: m.max_output_tokens } : {}), ...(m.native_tools ? { native_tools: true } : {}) };
  }
  // a purpose routed to a role that is switched off falls back to the reasoning model
  const routes = Object.fromEntries(Object.entries(c.routes).map(([p, r]) => [p, c.enabled[r as string] ? r : "reasoning"]));
  return {
    providers,
    models,
    embedding: c.embedOn ? { ...c.embedding, model: modelOf(c.embedding.provider) } : null,
    rerank: c.rerankOn ? { ...c.rerank, model: modelOf(c.rerank.provider) } : null,
    routes,
    escalation: c.escalation,
  };
}

async function save() {
  saving.value = true;
  try {
    const r = await api("/api/system/models", { method: "PUT", body: JSON.stringify(body()) });
    fill(r);
    emit("saved");
    if (r.restart_needed) ElMessageBox.alert("对话模型已立即生效。向量 / 重排模型的修改需要重启平台后生效（更换向量模型后会在后台重新向量化）。", "已保存", { type: "info" });
    else ElMessage.success(r.fake ? "已保存（当前使用替身模型，配置不会生效）" : "已保存并立即生效");
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    saving.value = false;
  }
}

async function reload() {
  try {
    await post("/api/system/models/reload");
    await load();
    emit("saved");
    ElMessage.success("已重新读取配置文件");
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}

async function test() {
  testing.value = true;
  testResult.value = null;
  try {
    testResult.value = await post("/api/system/llm-test");
  } catch (e: any) {
    testResult.value = { ok: false, error: e.message };
  } finally {
    testing.value = false;
  }
}
const roleLabel = (r: string) => view.value?.roles[r]?.label ?? r;
</script>

<template>
  <div v-if="cfg" class="model-config">
    <el-alert v-if="view.error" type="error" :closable="false" show-icon :title="`配置文件有误，平台仍在使用之前的模型：${view.error}`" style="margin-bottom: 12px" />
    <el-alert v-if="view.fake" type="warning" :closable="false" show-icon title="当前使用替身模型（KBE_LLM_PROVIDER=fake），这里的配置会保存，但不会生效" style="margin-bottom: 12px" />
    <div class="muted file">
      配置文件：<code>{{ view.path }}</code>{{ view.exists ? "" : "（尚未创建，保存时创建）" }}。保存后对话模型立即生效；也可以直接编辑该文件，然后点“重新读取”。
    </div>

    <h4>1. 接口 <span class="muted hint">OpenAI 兼容地址、API Key 和模型名称，每个模型一行；同一地址的多个模型，Key 只需填一次</span></h4>
    <div v-for="(p, i) in cfg.providerList" :key="i" class="row provider">
      <el-input v-model="p.name" placeholder="名称（英文）" class="w-name" />
      <el-input v-model="p.base_url" placeholder="https://.../v1" class="w-url" />
      <el-input v-model="p.model" placeholder="模型名称" class="w-model" />
      <el-input v-model="p.api_key" type="password" show-password :placeholder="p.api_key_set ? 'API Key 已设置（留空不变）' : '粘贴 API Key（同一地址已设置的可留空）'" class="w-key" />
      <el-input-number v-model="p.timeout_s" :min="10" :max="3600" :step="30" controls-position="right" class="w-num" />
      <el-button link type="danger" :disabled="cfg.providerList.length < 2" @click="removeProvider(i)">删除</el-button>
    </div>
    <el-button link type="primary" @click="addProvider">+ 添加接口</el-button>
    <div class="muted hint">超时单位为秒。</div>

    <h4>2. 模型（按角色） <span class="muted hint">选择接口，模型名称来自接口</span></h4>
    <div v-for="r in ROLE_ORDER" :key="r" class="role">
      <div class="role-head">
        <el-switch v-model="cfg.enabled[r]" :disabled="r === 'reasoning'" />
        <b>{{ roleLabel(r) }}</b>
        <span class="muted hint">{{ view.roles[r].description }}</span>
      </div>
      <div v-if="cfg.enabled[r]" class="row">
        <el-select v-model="cfg.models[r].provider" placeholder="接口" class="w-name">
          <el-option v-for="n in providerNames" :key="n" :label="n" :value="n" />
        </el-select>
        <span class="model-name" :class="{ missing: !modelOf(cfg.models[r].provider) }">{{ modelOf(cfg.models[r].provider) || "接口未填写模型名称" }}</span>
        <el-select v-model="cfg.models[r].profile" filterable allow-create class="w-name" title="模型档案">
          <el-option v-for="p in view.profiles" :key="p" :label="`档案 ${p}`" :value="p" />
        </el-select>
        <el-input-number v-model="cfg.models[r].max_output_tokens" :min="256" :step="1024" placeholder="不限" controls-position="right" class="w-tok" />
        <el-checkbox v-model="cfg.models[r].native_tools" title="接口已确认支持 OpenAI tools（function calling）时勾选：设计助手、过程讨论改用原生工具调用；不勾选由平台在提示词中模拟">原生工具调用</el-checkbox>
      </div>
    </div>
    <div class="muted hint">档案 maas：只用 /chat/completions，不依赖 function calling / guided decoding（推荐）。最大输出 Token 留空使用档案默认；推理型模型的思考也计入，太小会被截断成空回复。“原生工具调用”只影响设计助手、过程讨论等需要调用工具的对话（流水线各阶段的结构化输出不变），先用文档中的方法确认接口返回 tool_calls 再勾选。</div>

    <h4>3. 知识库模型 <span class="muted hint">选择接口，模型名称来自接口；修改后需要重启平台</span></h4>
    <div class="role">
      <div class="role-head"><el-switch v-model="cfg.embedOn" /><b>向量模型（Embedding）</b><span class="muted hint">知识库语义检索，弥补中文需求与英文资料的差异；不启用时用关键词检索 + 大模型扩展检索词。更换模型后平台会在后台重新向量化。</span></div>
      <div v-if="cfg.embedOn" class="row">
        <el-select v-model="cfg.embedding.provider" class="w-name"><el-option v-for="n in providerNames" :key="n" :label="n" :value="n" /></el-select>
        <span class="model-name" :class="{ missing: !modelOf(cfg.embedding.provider) }">{{ modelOf(cfg.embedding.provider) || "接口未填写模型名称" }}</span>
        <el-input-number v-model="cfg.embedding.dim" :min="64" :max="8192" controls-position="right" class="w-tok" />
        <span class="muted hint">维度，须与模型一致</span>
      </div>
    </div>
    <div class="role">
      <div class="role-head"><el-switch v-model="cfg.rerankOn" /><b>重排模型（Rerank）</b><span class="muted hint">对检索结果重新排序（POST /rerank）；不启用时可在下方“检索结果重排”选择大模型重排或不重排。</span></div>
      <div v-if="cfg.rerankOn" class="row">
        <el-select v-model="cfg.rerank.provider" class="w-name"><el-option v-for="n in providerNames" :key="n" :label="n" :value="n" /></el-select>
        <span class="model-name" :class="{ missing: !modelOf(cfg.rerank.provider) }">{{ modelOf(cfg.rerank.provider) || "接口未填写模型名称" }}</span>
      </div>
    </div>

    <h4>4. 分工 <span class="muted hint">设计助手和 KBE 程序中的 AI 固定用推理模型；流水线各阶段默认用推理模型，可改用高端模型；辅助用途也可以改用其他角色，选了未启用的角色时由推理模型承担</span></h4>
    <div class="routes">
      <div v-for="p in Object.keys(view.purposes)" :key="p" class="route">
        <span class="route-label">{{ view.purposes[p].label }}</span>
        <el-select v-model="cfg.routes[p]" size="small" class="route-select">
          <el-option v-for="r in ROLE_ORDER" :key="r" :label="roleLabel(r) + (cfg.enabled[r] ? '' : '（未启用）')" :value="r" />
        </el-select>
      </div>
    </div>

    <h4>5. 修复升级</h4>
    <div class="row">
      <span>推理模型自动修复</span>
      <el-input-number v-model="cfg.escalation.repair_after_rounds" :min="1" :max="20" controls-position="right" class="w-num" />
      <span>轮仍未通过时，之后的修复改用高端模型</span>
      <span v-if="!cfg.enabled.premium" class="muted hint">（未启用高端模型，不升级）</span>
    </div>

    <div class="actions">
      <el-button type="primary" :loading="saving" @click="save">保存并生效</el-button>
      <el-button :loading="testing" @click="test">测试连接</el-button>
      <el-button @click="reload">重新读取文件</el-button>
    </div>
    <div v-if="testResult" class="tests">
      <el-alert
        v-for="r in testResult.roles?.length ? testResult.roles : [testResult]"
        :key="r.role ?? 'llm'"
        :type="r.ok ? 'success' : 'error'"
        :closable="false"
        :title="(r.role ? `${roleLabel(r.role)}：` : '') + (r.ok ? `连接成功：${r.model} 回复「${r.reply}」（${r.duration_ms} ms）` : `连接失败：${r.model ? r.model + '：' : ''}${r.error}`)"
      />
    </div>
  </div>
  <el-skeleton v-else :rows="6" />
</template>

<style scoped>
.model-config h4 { margin: 18px 0 8px; }
.hint { font-size: 12px; font-weight: 400; }
.file { font-size: 12.5px; word-break: break-all; }
.row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 8px; }
.w-name { width: 150px; }
.w-url { flex: 1 1 200px; min-width: 170px; }
.w-key { flex: 1 1 150px; min-width: 140px; }
.w-model { width: 170px; }
.model-name { flex: 1 1 200px; min-width: 160px; font-family: var(--el-font-family); font-weight: 600; }
.model-name.missing { color: var(--el-color-danger); font-weight: 400; }
.w-num { width: 120px; }
.w-tok { width: 170px; }
.role { padding: 8px 0; border-bottom: 1px solid var(--kbe-sep); }
.role-head { display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: center; margin-bottom: 6px; }
.routes { display: grid; grid-template-columns: repeat(auto-fill, minmax(340px, 1fr)); gap: 0 24px; }
.route { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 6px 0; border-bottom: 1px solid var(--kbe-sep); font-size: 13px; }
.route-select { width: 150px; flex: none; }
.actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 16px; }
.tests { display: flex; flex-direction: column; gap: 6px; margin-top: 10px; }
</style>
