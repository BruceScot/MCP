<script setup lang="ts">
import { onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { api } from "../api";

const info = ref<any>(null);
const ext = ref<any[] | null>(null);
onMounted(async () => {
  try {
    info.value = await api("/api/system");
    if (info.value.external_mcp.length) ext.value = await api("/api/system/external-mcp");
  } catch (e: any) {
    ElMessage.error(e.message);
  }
});
</script>

<template>
  <el-card v-if="info">
    <template #header><b>系统</b></template>
    <el-descriptions :column="1" border size="small">
      <el-descriptions-item label="版本">{{ info.version }}</el-descriptions-item>
      <el-descriptions-item label="大模型">{{ info.llm.provider }} / {{ info.llm.model }}</el-descriptions-item>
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
  <el-card v-else v-loading="true" style="min-height: 200px" />
</template>
