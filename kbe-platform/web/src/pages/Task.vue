<script setup lang="ts">
import PageHeader from "../components/PageHeader.vue";
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import CodeEditor from "../components/CodeEditor.vue";
import TaskChat from "../components/TaskChat.vue";
import { api, editorLanguage, fmtTime, langLabel, languageStack, post, stackLabel, STAGES, STATUS } from "../api";

const TERMINAL = new Set(["done", "cancelled", "failed", "needs_human", "waiting_human"]);
const route = useRoute();
const id = route.params.id as string;
const task = ref<any>(null);
const trace = ref<any[]>([]);
const tab = ref("spec");
const version = ref<number | null>(null);
const diff = ref(false);
const editCode = ref<string | null>(null);
const specText = ref<string | null>(null);
const specBefore = ref<string | null>(null); // set while a revision from the discussion is shown as a diff
const rejecting = ref(false);
const comment = ref("");
const traceDetail = ref<any>(null);
const fullSource = ref<string | null>(null);
const narrow = window.innerWidth < 768;

async function load() {
  try {
    task.value = await api(`/api/tasks/${id}`);
    trace.value = await api(`/api/tasks/${id}/trace`);
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
let timer = 0;
onMounted(() => {
  load();
  timer = window.setInterval(() => { if (!task.value || !TERMINAL.has(task.value.status)) load(); }, 2000);
});
onBeforeUnmount(() => clearInterval(timer));

const ctx = computed(() => task.value?.context ?? {});
const lang = computed(() => task.value?.requirement?.language ?? "catscript");
const versions = computed<any[]>(() => task.value?.code_versions ?? []);
const cv = computed(() => versions.value.find((v) => v.version === version.value) ?? versions.value[versions.value.length - 1]);
const prev = computed(() => (cv.value ? versions.value.find((v) => v.version === cv.value.version - 1) : undefined));
const current = computed(() => Math.max(0, STAGES.findIndex((s) => s.key === task.value?.stage)));
const stepStatus = computed(() => (["failed", "needs_human"].includes(task.value?.status) ? "error" : task.value?.status === "done" ? "finish" : "process"));
// stopped, or waiting for spec confirmation / code review: the designer can discuss it with the model
const canDiscuss = computed(() => ["needs_human", "failed", "cancelled", "waiting_node"].includes(task.value?.status) || (task.value?.status === "waiting_human" && ["spec_review", "review"].includes(task.value?.stage)));
// at review after a verification problem, retry designs the test again
const redoTest = computed(() => task.value?.status === "waiting_human" && ctx.value.blocker?.category === "verification");
const acceptanceText = (n: number) => ctx.value.spec?.acceptance?.[n - 1] ?? `验收标准 ${n}`;
const canEditSpec = computed(() => task.value?.stage === "spec_review" && task.value?.status === "waiting_human");
const repairNote = computed(() => {
  if (!cv.value?.notes || cv.value.source !== "repair") return null;
  try { return JSON.parse(cv.value.notes); } catch { return null; }
});
const sourceName = (s: string) => ({ generate: "生成", repair: "修复", human: "人工" } as Record<string, string>)[s] ?? s;
const json = (v: any) => JSON.stringify(v ?? {}, null, 2);

async function act(path: string, body: any = {}) {
  try {
    await post(`/api/tasks/${id}/${path}`, body);
    ElMessage.success("已提交");
    rejecting.value = false;
    comment.value = "";
    specText.value = null;
    specBefore.value = null;
    load();
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
async function stop() {
  const running = languageStack(lang.value) === "teamcenter" ? "Teamcenter 中已经开始运行的程序" : "CATIA 中已经开始运行的宏";
  const note = task.value.stage === "execute" ? `${running}不会被中断。` : "";
  try {
    await ElMessageBox.confirm(`停止正在运行的 ${task.value.stage} 阶段？${note}停止后可以点“重试”从这个阶段重新开始。`, "停止任务", { type: "warning" });
  } catch {
    return;
  }
  act("cancel");
}
function approve() {
  if (task.value.stage === "spec_review" && specText.value !== null) {
    try { return act("approve", { spec: JSON.parse(specText.value) }); } catch { return ElMessage.error("规格 JSON 格式错误"); }
  }
  return act("approve");
}
// The spec in the editor (with unsaved edits) for the discussion; throws on invalid JSON.
const editorSpec = () => (specText.value !== null ? JSON.parse(specText.value) : ctx.value.spec);
function onRevised(spec: any) {
  specBefore.value = specText.value ?? json(ctx.value.spec);
  specText.value = json(spec);
  tab.value = "spec";
}
// spec discussions of older tasks were kept apart (spec_chat)
const chatHistory = computed(() => [...(ctx.value.spec_chat ?? []).map((m: any) => ({ ...m, stage: "spec_review" })), ...(ctx.value.task_chat ?? [])]);
function discardRevision() {
  specText.value = specBefore.value === json(ctx.value.spec) ? null : specBefore.value;
  specBefore.value = null;
}
async function submitCode() {
  try {
    await post(`/api/tasks/${id}/code`, { code: editCode.value, note: "人工修改", language: lang.value });
    editCode.value = null;
    ElMessage.success("已提交新版本，重新检查");
    load();
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
const SKIPPABLE = ["waiting_human", "waiting_node", "needs_human", "failed", "cancelled"];
const canSkip = computed(() => SKIPPABLE.includes(task.value?.status) && task.value?.stage !== "done");
const SKIP_NOTE: Record<string, string> = {
  spec: "用需求原文作为规格（没有验收标准）。",
  plan: "不做实现方案，直接生成代码。",
  generate: "使用已有的最新代码。",
  check: "不管检查结果，直接设计测试。",
  repair: "不再修复，用当前代码继续。",
  testspec: "改用最简测试：在新建的测试模型上运行一次，只检查能正常运行。",
  execute: "不在目标系统中验证，直接进入评审。",
  review: "不评审，直接发布。",
  publish: "不发布，直接结束任务。",
};
const stageTitle = (k: string) => STAGES.find((s) => s.key === k)?.title ?? k;
async function skip() {
  const stage = task.value.stage;
  let reason = "";
  try {
    const r = await ElMessageBox.prompt(`跳过“${stageTitle(stage)}”：${SKIP_NOTE[stage] ?? ""}可以填写原因（记入审批记录）。`, "跳过此阶段", {
      type: "warning", inputPlaceholder: "原因（可选）", confirmButtonText: "跳过", cancelButtonText: "取消",
    });
    reason = r.value ?? "";
  } catch {
    return;
  }
  act("skip", { reason });
}
async function restart() {
  try {
    await ElMessageBox.confirm("从“需求规格”开始重新运行整个流水线？当前的规格、方案、测试设计会清空；已有的代码版本和测试记录保留为历史。", "重新开始", { type: "warning", confirmButtonText: "重新开始" });
  } catch {
    return;
  }
  act("restart");
}
const DECISION: Record<string, string> = { approve: "通过", reject: "驳回", skip: "跳过", restart: "重新开始" };
async function showFull() { fullSource.value = (await api(`/api/tasks/${id}/code/${cv.value.version}/full`)).source; }
async function showTrace(row: any) { traceDetail.value = await api(`/api/tasks/${id}/trace/${row.id}`); }
</script>

<template>
  <div v-if="task" class="page">
    <PageHeader :title="task.requirement.title" :subtitle="`任务 #${task.id} · ${stackLabel(languageStack(lang))} · ${langLabel(lang)} · 更新于 ${fmtTime(task.updated_at)}`">
      <el-tag :type="STATUS[task.status]?.type" size="large">{{ STATUS[task.status]?.text ?? task.status }}</el-tag>
    </PageHeader>
    <el-card>
      <div class="toolbar" style="margin-bottom: 16px; justify-content: flex-end">
        <div>
          <template v-if="task.status === 'waiting_human' && ['spec_review', 'review'].includes(task.stage)">
            <el-button type="primary" @click="approve">{{ task.stage === "spec_review" ? "确认规格" : "评审通过并发布" }}</el-button>
            <el-button type="danger" plain @click="rejecting = true">驳回</el-button>
          </template>
          <el-button v-if="['failed', 'needs_human', 'cancelled', 'waiting_node'].includes(task.status) || redoTest" @click="act('retry')">{{ redoTest ? "重新设计测试" : "重试" }}</el-button>
          <el-button v-if="canSkip" @click="skip">跳过此阶段</el-button>
          <el-button v-if="!['running', 'queued'].includes(task.status)" @click="restart">重新开始</el-button>
          <el-button v-if="!['done', 'cancelled', 'running'].includes(task.status)" @click="act('cancel')">取消</el-button>
          <el-button v-if="task.status === 'running'" type="danger" plain @click="stop">停止</el-button>
        </div>
      </div>
      <div style="overflow-x: auto">
        <el-steps :active="current" :process-status="stepStatus" finish-status="success" align-center style="min-width: 900px">
          <el-step v-for="s in STAGES" :key="s.key" :title="s.title" />
        </el-steps>
      </div>
      <el-alert v-if="task.message" :title="task.message" :type="['failed', 'needs_human'].includes(task.status) ? 'error' : 'info'" show-icon :closable="false" style="margin-top: 12px">
        <template v-if="ctx.blocker?.requests?.length">
          查看能力需求：<router-link v-for="rid in ctx.blocker.requests" :key="rid" :to="`/capabilities?id=${rid}`" style="margin-right: 8px">#{{ rid }}</router-link>
        </template>
      </el-alert>
      <el-alert v-if="ctx.test_spec?.manual_checks?.length" type="warning" :closable="false" style="margin-top: 12px" title="以下验收标准没有自动验证，评审时请人工核对">
        <ul style="margin: 4px 0 0; padding-left: 18px">
          <li v-for="(m, i) in ctx.test_spec.manual_checks" :key="i">
            <span v-for="n in m.criteria" :key="n">{{ acceptanceText(n) }}；</span>{{ m.how }}<span v-if="m.reason" class="muted">（{{ m.reason }}）</span>
          </li>
        </ul>
      </el-alert>
      <TaskChat v-if="canDiscuss" :task-id="id" :history="chatHistory" :stage="task.stage" :guidance="ctx.user_guidance ?? []" :current-spec="editorSpec" :retest="redoTest" @revised="onRevised" @changed="load" />
      <el-descriptions :column="narrow ? 2 : 4" size="small" style="margin-top: 12px">
        <el-descriptions-item label="自动修复轮数">{{ task.repair_round }}</el-descriptions-item>
        <el-descriptions-item label="代码版本">{{ versions.length }}</el-descriptions-item>
        <el-descriptions-item label="测试运行">{{ task.test_runs.length }}</el-descriptions-item>
        <el-descriptions-item label="更新时间">{{ fmtTime(task.updated_at) }}</el-descriptions-item>
      </el-descriptions>
    </el-card>

    <el-card>
      <el-tabs v-model="tab">
        <el-tab-pane label="需求规格" name="spec">
          <el-row :gutter="16">
            <el-col :xs="24" :lg="10">
              <h4>原始需求</h4>
              <p style="white-space: pre-wrap">{{ task.requirement.description }}</p>
              <el-alert v-if="ctx.spec?.open_questions?.length" type="warning" title="待确认问题" :closable="false">
                <ul style="margin: 0; padding-left: 18px"><li v-for="q in ctx.spec.open_questions" :key="q">{{ q }}</li></ul>
              </el-alert>
              <template v-if="ctx.rag_terms?.keywords?.length">
                <h4>检索关键词（大模型生成）</h4>
                <el-tag v-for="k in ctx.rag_terms.keywords" :key="k" size="small" style="margin: 0 4px 4px 0">{{ k }}</el-tag>
              </template>
            </el-col>
            <el-col :xs="24" :lg="14">
              <h4>结构化规格 <el-tag v-if="canEditSpec" type="warning" size="small">可直接编辑后确认</el-tag></h4>
              <el-alert v-if="specBefore !== null" type="success" :closable="false" style="margin-bottom: 8px" title="根据对话生成的修订版（左：修订前，右：修订后）">
                <div style="display: flex; gap: 8px; flex-wrap: wrap; margin-top: 6px">
                  <el-button size="small" type="primary" @click="specBefore = null">采用并继续编辑</el-button>
                  <el-button size="small" @click="discardRevision">放弃修订</el-button>
                  <span class="muted" style="font-size: 12px; align-self: center">点“确认规格”即按修订版继续</span>
                </div>
              </el-alert>
              <CodeEditor v-if="ctx.spec && specBefore !== null" :model-value="specText ?? ''" :original="specBefore" language="json" :height="460" />
              <CodeEditor v-else-if="ctx.spec" :model-value="specText ?? json(ctx.spec)" language="json" :read-only="!canEditSpec" :height="460" @update:model-value="specText = $event" />
              <el-empty v-else description="规格生成中" />
            </el-col>
          </el-row>
        </el-tab-pane>

        <el-tab-pane label="实现方案" name="plan">
          <CodeEditor v-if="ctx.plan" :model-value="json(ctx.plan)" language="json" :height="420" />
          <el-empty v-else />
        </el-tab-pane>

        <el-tab-pane :label="`代码（${versions.length}）`" name="code">
          <template v-if="cv">
            <div class="toolbar" style="justify-content: flex-start; margin-bottom: 8px">
              <el-select :model-value="cv.version" style="width: 240px" @change="(v: number) => { version = v; editCode = null; }">
                <el-option v-for="v in versions" :key="v.version" :value="v.version" :label="`v${v.version}（${sourceName(v.source)}）${v.check ? (v.check.ok ? ' ✓' : ' ✗') : ''}`" />
              </el-select>
              <el-button v-if="prev" @click="diff = !diff">{{ diff ? "查看代码" : `与 v${prev.version} 对比` }}</el-button>
              <el-button v-if="editCode === null" :disabled="task.status === 'running'" @click="diff = false; editCode = cv.code">人工修改</el-button>
              <template v-else>
                <el-button type="primary" @click="submitCode">提交为新版本</el-button>
                <el-button @click="editCode = null">放弃</el-button>
              </template>
              <el-button link type="primary" @click="showFull">查看完整代码（含运行时）</el-button>
            </div>
            <CodeEditor v-if="diff && prev" :model-value="cv.code" :original="prev.code" :language="editorLanguage(lang)" :height="520" />
            <CodeEditor v-else :model-value="editCode ?? cv.code" :language="editorLanguage(lang)" :read-only="editCode === null" :height="520" @update:model-value="editCode !== null && (editCode = $event)" />
            <template v-if="cv.check">
              <div style="margin: 12px 0 4px">
                <b>{{ cv.check.compiled ? "编译检查" : "静态检查" }}</b>
                <el-tag :type="cv.check.ok ? 'success' : 'danger'" size="small" style="margin-left: 8px">{{ cv.check.ok ? "通过" : "未通过" }}</el-tag>
                <el-tag v-if="cv.check.stats?.compiler" size="small" type="info" style="margin-left: 4px">编译器：{{ cv.check.stats.compiler }}</el-tag>
                <el-tag v-if="!cv.check.api_strict" size="small" type="info" style="margin-left: 4px">API 库为样例，API 问题仅作警告</el-tag>
              </div>
              <el-table :data="cv.check.issues" size="small" empty-text="没有问题">
                <el-table-column label="级别" width="80"><template #default="{ row }"><el-tag :type="row.severity === 'error' ? 'danger' : 'warning'" size="small">{{ row.severity }}</el-tag></template></el-table-column>
                <el-table-column prop="line" label="行" width="60" />
                <el-table-column prop="code" label="规则" width="150" />
                <el-table-column label="说明"><template #default="{ row }">{{ row.message }}<span v-if="row.hint" class="muted">（{{ row.hint }}）</span></template></el-table-column>
              </el-table>
            </template>
            <el-alert v-if="repairNote" type="info" :closable="false" style="margin-top: 12px" :title="`修复原因：${repairNote.failure?.summary ?? ''}`" :description="repairNote.explanation" />
          </template>
          <el-empty v-else description="尚未生成代码" />
        </el-tab-pane>

        <el-tab-pane :label="`测试（${task.test_runs.length}）`" name="test">
          <el-row :gutter="16">
            <el-col :xs="24" :lg="9">
              <h4>测试规格</h4>
              <CodeEditor v-if="ctx.test_spec" :model-value="json(ctx.test_spec)" language="json" :height="420" />
              <el-empty v-else />
            </el-col>
            <el-col :xs="24" :lg="15">
              <el-empty v-if="!task.test_runs.length" description="还没有运行测试" />
              <el-card v-for="r in [...task.test_runs].reverse()" :key="r.id" shadow="never" style="margin-bottom: 12px">
                <template #header>
                  运行 #{{ r.id }} <el-tag :type="r.ok ? 'success' : 'danger'" size="small">{{ r.ok ? "通过" : "未通过" }}</el-tag>
                  <span class="muted" style="margin-left: 8px">{{ fmtTime(r.created_at) }} · {{ r.duration_s.toFixed(1) }}s</span>
                </template>
                <div class="muted">目录：{{ r.run_dir }}</div>
                <el-table :data="r.assertions" size="small" table-layout="fixed">
                  <el-table-column label="断言"><template #default="{ row }"><el-tag v-if="row.scenario" size="small" type="info" style="margin-right: 6px">{{ row.scenario }}</el-tag><code>{{ JSON.stringify(row.assertion) }}</code></template></el-table-column>
                  <el-table-column label="结果" width="70"><template #default="{ row }"><el-tag :type="row.ok ? 'success' : 'danger'" size="small">{{ row.ok ? "通过" : "失败" }}</el-tag></template></el-table-column>
                  <el-table-column prop="detail" label="说明" />
                </el-table>
                <pre v-if="r.log" class="log">{{ r.log }}</pre>
                <el-alert v-if="r.macro?.error" type="error" :title="r.macro.error" :closable="false" />
              </el-card>
            </el-col>
          </el-row>
        </el-tab-pane>

        <el-tab-pane :label="`追踪（${trace.length}）`" name="trace">
          <el-table :data="trace" size="small" style="cursor: pointer" @row-click="showTrace">
            <el-table-column label="时间" width="170"><template #default="{ row }">{{ fmtTime(row.created_at) }}</template></el-table-column>
            <el-table-column prop="stage" label="阶段" width="100" />
            <el-table-column label="类型" width="80"><template #default="{ row }"><el-tag size="small">{{ row.kind }}</el-tag></template></el-table-column>
            <el-table-column prop="name" label="名称" />
            <el-table-column label="结果" width="60"><template #default="{ row }"><span v-if="row.ok">✓</span><el-tag v-else type="danger" size="small">✗</el-tag></template></el-table-column>
            <el-table-column prop="duration_ms" label="耗时 ms" width="90" />
            <el-table-column label="Token 入/出" width="110"><template #default="{ row }">{{ row.tokens_in || row.tokens_out ? `${row.tokens_in}/${row.tokens_out}` : "" }}</template></el-table-column>
          </el-table>
        </el-tab-pane>

        <el-tab-pane label="审批记录" name="history">
          <el-table :data="task.approvals" size="small">
            <el-table-column label="时间"><template #default="{ row }">{{ fmtTime(row.created_at) }}</template></el-table-column>
            <el-table-column label="环节"><template #default="{ row }">{{ stageTitle(row.stage) }}</template></el-table-column>
            <el-table-column label="决定"><template #default="{ row }">{{ DECISION[row.decision] ?? row.decision }}</template></el-table-column>
            <el-table-column prop="comment" label="意见" />
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </el-card>

    <el-dialog v-model="rejecting" title="驳回意见" width="min(560px, 92vw)">
      <el-input v-model="comment" type="textarea" :rows="5" :placeholder="task.stage === 'spec_review' ? '说明规格哪里不对，平台会重新整理' : '说明代码需要怎么改，平台会按意见修改并重新测试'" />
      <template #footer><el-button @click="rejecting = false">取消</el-button><el-button type="danger" @click="act('reject', { comment })">驳回</el-button></template>
    </el-dialog>
    <el-dialog :model-value="!!traceDetail" :title="traceDetail ? `${traceDetail.kind} · ${traceDetail.name}` : ''" width="min(1000px, 95vw)" @close="traceDetail = null">
      <el-tabs v-if="traceDetail">
        <el-tab-pane label="输入"><CodeEditor :model-value="json(traceDetail.input)" language="json" :height="460" /></el-tab-pane>
        <el-tab-pane label="输出"><CodeEditor :model-value="json(traceDetail.output)" language="json" :height="460" /></el-tab-pane>
      </el-tabs>
    </el-dialog>
    <el-dialog :model-value="fullSource !== null" title="完整代码（含运行时与函数库）" width="min(1000px, 95vw)" @close="fullSource = null">
      <CodeEditor v-if="fullSource !== null" :model-value="fullSource" :language="editorLanguage(lang)" :height="520" />
    </el-dialog>
  </div>
  <el-card v-else v-loading="true" style="min-height: 200px" />
</template>
