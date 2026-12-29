<script setup lang="ts">
// Weekly semantic review (docs/SEMANTICS.md): where Chinese wording and what the platform offers did not meet.
// Most findings are fixed by a glossary term (Chinese word -> English words used in tool / API descriptions).
import { onMounted, reactive, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import PageHeader from "@shared/components/PageHeader.vue";
import { api, fmtTime } from "@shared/api";

const days = ref(7);
const data = ref<any>(null);
const loading = ref(false);
const term = reactive({ open: false, zh: "", en: "" });
const STATUS: Record<string, string> = { open: "待处理", accepted: "已接受", published: "已发布", rejected: "未采纳" };

async function load() {
  loading.value = true;
  try {
    data.value = await api(`/api/semantics/review?days=${days.value}`);
  } catch (e: any) {
    ElMessage.error(e.status === 403 ? "只有管理员可以查看语义复盘" : e.message);
  } finally {
    loading.value = false;
  }
}
onMounted(load);
watch(days, load);

function addTerm(zh = "", en = "") {
  Object.assign(term, { open: true, zh, en });
}
async function saveTerm() {
  const en = term.en.split(/[,，\s]+/).map((x) => x.trim()).filter(Boolean);
  if (!term.zh.trim() || !en.length) return ElMessage.error("请填写中文术语和至少一个英文词");
  try {
    await api("/api/kb/glossary/terms", { method: "PUT", body: JSON.stringify({ zh: term.zh.trim(), en }) });
    ElMessage.success(`已加入术语：${term.zh} → ${en.join(", ")}`);
    term.open = false;
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
const total = (d: any) => d.rechecked.length + d.searched.length + d.uncovered.length + d.escalated.length;
</script>

<template>
  <div class="page">
    <PageHeader title="语义复盘" subtitle="设计师的中文说法和平台能力没有对上的地方；建议每周看一次，补术语或改工具说明">
      <el-select v-model="days" style="width: 120px">
        <el-option :value="7" label="最近 7 天" />
        <el-option :value="30" label="最近 30 天" />
        <el-option :value="90" label="最近 90 天" />
      </el-select>
    </PageHeader>

    <el-card v-loading="loading">
      <div class="muted intro">
        怎么处理：<b>被误判为缺少的能力</b>和<b>助手查找过的工具</b>多半是中文说法与英文工具说明对不上——把中文词和工具说明里的英文词加入术语表（点“加术语”）；
        <b>未覆盖的验收标准</b>说明规格写法不可验证，或缺少读取能力——改规格写法，或在“能力需求”中补 catia-mcp 功能；
        <b>修复升级</b>多的需求类型，考虑补充知识库案例或修复经验。
      </div>
      <el-empty v-if="data && !total(data) && !data.requests.length" description="这段时间没有需要复盘的记录" />
    </el-card>

    <template v-if="data">
      <el-card v-if="data.rechecked.length">
        <template #header><b>被误判为缺少的能力</b><span class="muted sub">模型说没有工具，复核发现现有工具可以做到</span></template>
        <el-table :data="data.rechecked" size="small">
          <el-table-column label="时间" width="150"><template #default="{ row }">{{ fmtTime(row.at) }}</template></el-table-column>
          <el-table-column label="场景" width="110">
            <template #default="{ row }">
              <router-link v-if="row.task_id" :to="`/tasks/${row.task_id}`">任务 #{{ row.task_id }}</router-link>
              <span v-else>{{ row.where }}</span>
            </template>
          </el-table-column>
          <el-table-column label="模型以为缺少" min-width="160"><template #default="{ row }">{{ row.need }}</template></el-table-column>
          <el-table-column label="实际可用" min-width="200">
            <template #default="{ row }"><code>{{ row.tools.join("、") }}</code><div class="muted">{{ row.how }}</div></template>
          </el-table-column>
          <el-table-column width="90"><template #default="{ row }"><el-button link type="primary" @click="addTerm('', row.tools.join(' ').replace(/catia_/g, '').replace(/_/g, ' '))">加术语</el-button></template></el-table-column>
        </el-table>
      </el-card>

      <el-card v-if="data.searched.length">
        <template #header><b>设计助手查找过的工具</b><span class="muted sub">问题中的说法没能直接匹配到工具，模型另行查找</span></template>
        <el-table :data="data.searched" size="small">
          <el-table-column label="时间" width="150"><template #default="{ row }">{{ fmtTime(row.at) }}</template></el-table-column>
          <el-table-column prop="query" label="查找的说法" min-width="160" />
          <el-table-column label="找到" min-width="200"><template #default="{ row }"><code>{{ row.found.join("、") || "（无）" }}</code></template></el-table-column>
          <el-table-column width="90"><template #default="{ row }"><el-button link type="primary" @click="addTerm(row.query)">加术语</el-button></template></el-table-column>
        </el-table>
      </el-card>

      <el-card v-if="data.uncovered.length">
        <template #header><b>没有自动验证的验收标准</b><span class="muted sub">测试设计没能写出断言、留给评审人人工核对的标准；常见原因是规格写法不可验证或缺少只读工具</span></template>
        <el-table :data="data.uncovered" size="small">
          <el-table-column label="任务" width="200"><template #default="{ row }"><router-link :to="`/tasks/${row.task_id}`">#{{ row.task_id }} {{ row.title }}</router-link></template></el-table-column>
          <el-table-column label="验收标准"><template #default="{ row }"><div v-for="c in row.criteria" :key="c">· {{ c }}</div></template></el-table-column>
        </el-table>
      </el-card>

      <el-card v-if="data.escalated.length">
        <template #header><b>修复升级</b><span class="muted sub">推理模型多轮修复未通过，改由高端模型修复</span></template>
        <el-table :data="data.escalated" size="small">
          <el-table-column label="时间" width="150"><template #default="{ row }">{{ fmtTime(row.at) }}</template></el-table-column>
          <el-table-column label="任务"><template #default="{ row }"><router-link :to="`/tasks/${row.task_id}`">任务 #{{ row.task_id }}</router-link></template></el-table-column>
          <el-table-column prop="round" label="修复轮次" width="90" />
        </el-table>
      </el-card>

      <el-card v-if="data.requests.length">
        <template #header><b>提交的能力需求</b><span class="muted sub">确认它们确实是新能力，而不是说法没对上</span></template>
        <el-table :data="data.requests" size="small">
          <el-table-column label="时间" width="150"><template #default="{ row }">{{ fmtTime(row.at) }}</template></el-table-column>
          <el-table-column label="需求"><template #default="{ row }"><router-link :to="`/capabilities?id=${row.id}`">#{{ row.id }} {{ row.title }}</router-link></template></el-table-column>
          <el-table-column label="状态" width="90"><template #default="{ row }">{{ STATUS[row.status] ?? row.status }}</template></el-table-column>
        </el-table>
      </el-card>
    </template>

    <el-dialog v-model="term.open" title="加入术语" width="min(520px, 92vw)">
      <el-form label-width="90px">
        <el-form-item label="中文术语"><el-input v-model="term.zh" placeholder="设计师的说法，如 坐标、挪动" /></el-form-item>
        <el-form-item label="英文词"><el-input v-model="term.en" placeholder="工具 / API 说明里的英文词，逗号分隔，如 point, coordinates" /></el-form-item>
      </el-form>
      <div class="muted" style="font-size: 12px">保存后立即用于工具查找和新入库资料的检索；已有资料需在知识库页“重新分词”。</div>
      <template #footer><el-button @click="term.open = false">取消</el-button><el-button type="primary" @click="saveTerm">保存</el-button></template>
    </el-dialog>
  </div>
</template>

<style scoped>
.intro { font-size: 13px; line-height: 1.7; }
.sub { margin-left: 8px; font-size: 12px; }
.el-card { margin-bottom: 16px; }
</style>
