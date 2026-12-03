<script setup lang="ts">
import PageHeader from "../components/PageHeader.vue";
import { onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { api, post } from "../api";

const info = ref<any>(null);
const ext = ref<any[] | null>(null);
const cfg = ref<any>(null);
const saving = ref(false);
const testing = ref(false);
const testResult = ref<any>(null);
const keyPlaceholder = ref("");

const form = reactive<any>({});

function fill(s: any) {
  cfg.value = s;
  Object.assign(form, {
    llm_base_url: s.llm.base_url,
    llm_model: s.llm.model,
    llm_profile: s.llm.profile,
    llm_timeout_s: s.llm.timeout_s,
    llm_max_output_tokens: s.llm.max_output_tokens,
    llm_api_key: "",
    max_repair_rounds: s.workflow.max_repair_rounds,
    require_spec_approval: s.workflow.require_spec_approval,
    require_review: s.workflow.require_review,
    macro_encoding: s.workflow.macro_encoding,
    rag_query_expansion: s.rag.query_expansion,
    rerank_provider: s.rag.rerank,
  });
  keyPlaceholder.value = s.llm.api_key_set ? "已设置（留空保持不变）" : "尚未设置，请粘贴 API Key";
}

async function load() {
  info.value = await api("/api/system");
  if (info.value.external_mcp.length) ext.value = await api("/api/system/external-mcp");
  fill(await api("/api/system/settings"));
}

onMounted(() => load().catch((e) => ElMessage.error(e.message)));

async function save() {
  saving.value = true;
  try {
    const body: any = { ...form };
    if (!body.llm_api_key) delete body.llm_api_key;
    if (cfg.value.models_file) for (const k of Object.keys(body)) if (k.startsWith("llm_")) delete body[k];
    fill(await api("/api/system/settings", { method: "PUT", body: JSON.stringify(body) }));
    ElMessage.success("设置已保存，立即生效");
    info.value = await api("/api/system");
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    saving.value = false;
  }
}

async function reset() {
  try {
    fill(await api("/api/system/settings", { method: "DELETE" }));
    ElMessage.success("已恢复配置文件（kbe-local.toml / 环境变量）中的设置");
    info.value = await api("/api/system");
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}

const ROLE_NAMES: Record<string, string> = {
  reasoning: "推理模型",
  general: "普通模型",
  vision: "视觉模型",
  premium: "高端模型",
};
const PURPOSE_NAMES: Record<string, string> = {
  expand: "检索词扩展",
  enrich: "知识库离线增强",
  rerank: "检索结果重排",
  vision: "截图理解",
};

async function reloadModels() {
  try {
    fill(await post("/api/system/models/reload"));
    ElMessage.success("已重新读取模型配置");
    info.value = await api("/api/system");
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}

async function testLlm() {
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
</script>

<template>
  <div class="page">
  <PageHeader title="系统" subtitle="大模型连接、工作流和检索参数；保存后立即生效" />
  <el-card v-if="cfg" style="margin-bottom: 16px">
    <template #header>
      <b>运行设置</b>
      <span class="muted" style="margin-left: 8px">保存后立即生效，并覆盖配置文件中的对应项（存于平台数据库）</span>
    </template>
    <el-form label-width="150px" style="max-width: 760px">
      <el-divider content-position="left">大模型</el-divider>
      <template v-if="cfg.models_file">
        <el-form-item label="模型配置文件">
          <code style="word-break: break-all">{{ cfg.models_file.path }}</code>
          <div class="muted">大模型按角色在该文件中配置（含 API Key）；修改后点“重新加载模型配置”，无需重启</div>
        </el-form-item>
        <el-form-item label="角色">
          <el-table :data="Object.entries(cfg.models_file.roles)" size="small" style="width: 100%">
            <el-table-column label="角色" width="110">
              <template #default="{ row }">{{ ROLE_NAMES[row[0]] ?? row[0] }}</template>
            </el-table-column>
            <el-table-column label="模型" min-width="140">
              <template #default="{ row }">{{ row[1].model }}</template>
            </el-table-column>
            <el-table-column label="接口" min-width="160">
              <template #default="{ row }"><span class="muted">{{ row[1].base_url }}</span></template>
            </el-table-column>
            <el-table-column label="Key" width="80">
              <template #default="{ row }">
                <el-tag :type="row[1].api_key_set ? 'success' : 'warning'" size="small">{{ row[1].api_key_set ? "已设置" : "未设置" }}</el-tag>
              </template>
            </el-table-column>
          </el-table>
        </el-form-item>
        <el-form-item label="分工">
          <div class="muted">
            需求理解、计划、代码生成与修复、测试设计、设计助手：{{ ROLE_NAMES.reasoning }}；
            <span v-for="(role, p) in cfg.models_file.routes" :key="p">{{ PURPOSE_NAMES[p] ?? p }}：{{ ROLE_NAMES[role] ?? role }}；</span>
            <span v-if="cfg.models_file.repair_escalation">{{ cfg.models_file.repair_escalation }}；</span>
            向量模型：{{ cfg.models_file.embedding ?? "未配置" }}；重排模型：{{ cfg.models_file.rerank ?? "未配置" }}
          </div>
        </el-form-item>
      </template>
      <template v-else>
      <el-form-item label="接口地址">
        <el-input v-model="form.llm_base_url" placeholder="https://api.example.com/v1" />
      </el-form-item>
      <el-form-item label="模型名称">
        <el-input v-model="form.llm_model" placeholder="模型名称，例如 your-model-name" />
      </el-form-item>
      <el-form-item label="模型档案">
        <el-select v-model="form.llm_profile" filterable allow-create default-first-option style="width: 100%">
          <el-option v-for="p in cfg.profiles" :key="p" :label="p" :value="p" />
        </el-select>
        <div class="muted">maas：不依赖 function calling / guided decoding（推荐）；也可填自定义 JSON 档案的路径</div>
      </el-form-item>
      <el-form-item label="API Key">
        <el-input v-model="form.llm_api_key" type="password" show-password :placeholder="keyPlaceholder" />
      </el-form-item>
      <el-form-item label="超时（秒）">
        <el-input-number v-model="form.llm_timeout_s" :min="1" :max="3600" :step="30" />
      </el-form-item>
      <el-form-item label="最大输出 Token">
        <el-input-number v-model="form.llm_max_output_tokens" :min="256" :max="131072" :step="1024" />
        <span class="muted" style="margin-left: 8px">
          推理模型的思考也计入该上限；当前生效值 {{ cfg.llm.effective_max_output_tokens }}，留空使用档案默认
        </span>
      </el-form-item>
      <div class="muted" style="margin: -6px 0 12px 150px">
        需要按用途使用多个模型（推理 / 普通 / 视觉 / Embedding）时，复制仓库根目录的 models.example.toml 为 models.toml 并填写。
      </div>
      </template>

      <el-divider content-position="left">工作流</el-divider>
      <el-form-item label="最多自动修复轮数">
        <el-input-number v-model="form.max_repair_rounds" :min="0" :max="20" />
      </el-form-item>
      <el-form-item label="规格需人工确认">
        <el-switch v-model="form.require_spec_approval" />
      </el-form-item>
      <el-form-item label="发布前人工评审">
        <el-switch v-model="form.require_review" />
      </el-form-item>
      <el-form-item label="宏文件编码">
        <el-select v-model="form.macro_encoding" style="width: 200px">
          <el-option value="ansi" label="ansi（中文 Windows 为 GBK）" />
          <el-option value="utf-8" label="utf-8" />
          <el-option value="utf-8-sig" label="utf-8-sig" />
          <el-option value="utf-16" label="utf-16" />
        </el-select>
      </el-form-item>

      <el-divider content-position="left">检索</el-divider>
      <el-form-item label="查询扩展">
        <el-select v-model="form.rag_query_expansion" style="width: 200px">
          <el-option value="auto" label="auto（无向量模型时开启）" />
          <el-option value="on" label="on" />
          <el-option value="off" label="off" />
        </el-select>
      </el-form-item>
      <el-form-item label="检索结果重排">
        <el-select v-model="form.rerank_provider" style="width: 200px">
          <el-option value="none" label="none（不重排）" />
          <el-option value="llm" label="llm（大模型重排）" />
          <el-option value="openai" label="openai（重排服务）" />
        </el-select>
      </el-form-item>

      <el-form-item>
        <el-button type="primary" :loading="saving" @click="save">保存设置</el-button>
        <el-button :loading="testing" @click="testLlm">测试大模型连接</el-button>
        <el-button v-if="cfg.models_file" @click="reloadModels">重新加载模型配置</el-button>
        <el-button @click="reset">恢复配置文件默认值</el-button>
      </el-form-item>
      <el-form-item v-if="testResult">
        <div style="width: 100%">
          <el-alert
            v-for="r in testResult.roles?.length ? testResult.roles : [testResult]"
            :key="r.role ?? 'llm'"
            :type="r.ok ? 'success' : 'error'"
            :closable="false"
            style="margin-bottom: 6px"
            :title="(r.role ? `${ROLE_NAMES[r.role] ?? r.role}：` : '') + (r.ok ? `连接成功：${r.model} 回复「${r.reply}」（${r.duration_ms} ms）` : `连接失败：${r.model ? r.model + '：' : ''}${r.error}`)"
          />
        </div>
      </el-form-item>
      <div class="muted">
        端口、数据目录、数据库、Bridge（workdir / consent / start_catia）等启动参数与客户端配置仍在 kbe-local.toml 中设置。
      </div>
    </el-form>
  </el-card>

  <el-card v-if="info">
    <template #header><b>系统信息</b></template>
    <el-descriptions :column="1" border size="small">
      <el-descriptions-item label="版本">{{ info.version }}</el-descriptions-item>
      <el-descriptions-item label="大模型">
        {{ info.llm.provider }} / {{ info.llm.model }}
        <span v-if="info.models_file" class="muted">
          （models.toml：{{ Object.entries(info.models_file.roles).map(([r, m]: [string, any]) => `${ROLE_NAMES[r] ?? r} ${m.model}`).join("、") }}）
        </span>
      </el-descriptions-item>
      <el-descriptions-item label="模型档案">
        {{ info.llm.profile.name }}：结构化输出 {{ info.llm.profile.structured_output === "prompt" ? "Prompt 约束 + 校验重试" : info.llm.profile.structured_output }}；
        工具调用 {{ info.llm.profile.native_tools ? "原生 function calling" : "平台模拟（不依赖模型 function calling）" }}；JSON 重试 {{ info.llm.profile.json_retries }} 次
      </el-descriptions-item>
      <el-descriptions-item label="检索">
        向量模型：{{ info.embedding.provider === "none" ? "无（关键词检索）" : `${info.embedding.provider} / ${info.embedding.model}` }}；
        重排：{{ { none: "无", openai: "重排模型", llm: "大模型重排" }[info.rerank.provider as string] }}；
        查询扩展：{{ info.rag.query_expansion }}；企业 RAG（MCP）：{{ info.rag.mcp_server ?? "未配置" }}
      </el-descriptions-item>
      <el-descriptions-item label="外部 MCP 服务">
        <span v-if="!info.external_mcp.length">未配置</span>
        <div v-for="s in ext ?? []" :key="s.name">
          <el-tag :type="s.ok ? 'success' : 'danger'" size="small">{{ s.name }}</el-tag>
          <span class="muted" style="margin-left: 6px">{{ s.ok ? s.tools.join("、") : s.error }}</span>
        </div>
      </el-descriptions-item>
      <el-descriptions-item label="数据库">{{ info.database }}</el-descriptions-item>
      <el-descriptions-item label="工作流">
        最多自动修复 {{ info.workflow.max_repair_rounds }} 轮；规格确认 {{ info.workflow.require_spec_approval ? "开启" : "关闭" }}；
        代码评审 {{ info.workflow.require_review ? "开启" : "关闭" }}；宏文件编码 {{ info.workflow.macro_encoding }}
      </el-descriptions-item>
      <el-descriptions-item label="任务统计">{{ JSON.stringify(info.tasks) }}</el-descriptions-item>
      <el-descriptions-item label="已发布工具">{{ info.releases }}</el-descriptions-item>
      <el-descriptions-item label="在线执行节点">{{ info.nodes_online }}</el-descriptions-item>
    </el-descriptions>
  </el-card>
  </div>
</template>
