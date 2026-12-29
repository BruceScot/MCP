<script setup lang="ts">
// Missing catia-mcp capabilities (filed by stopped tasks and the assistant) and in-platform notifications.
import { computed, onMounted, reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import PageHeader from "@shared/components/PageHeader.vue";
import ToolGen from "../components/ToolGen.vue";
import { api, fmtTime, post, type TagType } from "@shared/api";
import { refreshReviewCount } from "../review";

const STATUS: Record<string, { type: TagType; text: string }> = {
  open: { type: "warning", text: "待处理" },
  accepted: { type: "primary", text: "开发中" },
  published: { type: "success", text: "已发布" },
  rejected: { type: "info", text: "未采纳" },
};

const route = useRoute();
const router = useRouter();
const focus = Number(route.query.id) || 0;
const tab = ref(route.query.tab === "toolgen" ? "toolgen" : focus ? "requests" : "notes");
const notes = ref<any[]>([]);
const unread = ref(0);
const requests = ref<any[]>([]);
const admin = ref(false);
const filter = ref("active");
const form = reactive<Record<number, { tools: string; note: string }>>({});
const converting = ref<number | null>(null);

// the capability becomes a "Python（catia-mcp 工具）" requirement that goes through the normal pipeline
async function develop(r: any) {
  converting.value = r.id;
  try {
    const res = await post(`/api/capabilities/${r.id}/develop`, {});
    ElMessage.success(`已创建需求 #${res.requirement_id}，进入需求流水线`);
    router.push(`/tasks/${res.task_id}`);
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    converting.value = null;
  }
}

const shown = computed(() =>
  requests.value.filter((r) => filter.value === "all" || (filter.value === "active") === ["open", "accepted"].includes(r.status)),
);

async function load() {
  try {
    const n = await api("/api/notifications");
    notes.value = n.items;
    unread.value = n.unread;
    const r = await api("/api/capabilities");
    admin.value = r.admin;
    requests.value = r.requests;
    for (const x of r.requests) form[x.id] ??= { tools: x.tool_names.join(", "), note: x.admin_note };
    if (focus && !shown.value.some((x) => x.id === focus)) filter.value = "all";
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
onMounted(load);

async function readAll() {
  await post("/api/notifications/read", {});
  await load();
  refreshReviewCount();
}

async function open(n: any) {
  if (!n.read) {
    await post("/api/notifications/read", { ids: [n.id] });
    refreshReviewCount();
  }
}

async function decide(r: any, action: string) {
  const f = form[r.id];
  const tools = f.tools.split(/[,，\s]+/).filter(Boolean);
  if (action === "accept" && !tools.length) return ElMessage.warning("请填写将提供这项能力的 catia-mcp 工具名");
  try {
    const res = await post(`/api/capabilities/${r.id}`, { action, tool_names: tools, note: f.note });
    const done: Record<string, string> = {
      accept: res.status === "published" ? "工具已在执行节点上，已发布并通知需求人" : "已采纳：工具出现在执行节点上时自动发布并通知需求人",
      publish: "已发布并通知需求人",
      reject: "已通知需求人",
      reopen: "已重新打开",
    };
    ElMessage.success(done[action]);
    await load();
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
</script>

<template>
  <div class="page">
    <PageHeader title="能力需求与通知" subtitle="任务或设计助手发现 catia-mcp 缺少功能时自动停下并提交需求；管理员发布新功能后通知需求人" />
    <el-tabs v-model="tab">
      <el-tab-pane :label="unread ? `通知（${unread}）` : '通知'" name="notes" />
      <el-tab-pane :label="admin ? '能力需求（全部）' : '我的能力需求'" name="requests" />
      <el-tab-pane v-if="admin" label="AI 生成工具" name="toolgen" />
    </el-tabs>

    <template v-if="tab === 'notes'">
      <div class="toolbar">
        <span class="muted">{{ admin ? "包含发给所有管理员的通知" : "" }}</span>
        <el-button :disabled="!unread" @click="readAll">全部标为已读</el-button>
      </div>
      <el-empty v-if="!notes.length" description="没有通知" />
      <div class="notes">
        <router-link v-for="n in notes" :key="n.id" :to="n.link || '/capabilities'" class="note" :class="{ unread: !n.read }" @click="open(n)">
          <span class="dot" />
          <div class="note-main">
            <div class="note-title">{{ n.title }}</div>
            <div class="note-body">{{ n.body }}</div>
            <div class="muted small">{{ fmtTime(n.created_at) }}<template v-if="n.for_admins"> · 管理员</template></div>
          </div>
        </router-link>
      </div>
    </template>

    <ToolGen v-else-if="tab === 'toolgen'" @changed="load" />

    <template v-else>
      <el-segmented v-model="filter" style="align-self: flex-start" :options="[{ label: '处理中', value: 'active' }, { label: '全部', value: 'all' }]" />
      <el-empty v-if="!shown.length" description="没有能力需求" />
      <el-card v-for="r in shown" :key="r.id" :class="{ focus: r.id === focus }">
        <template #header>
          <div class="toolbar">
            <span class="head">
              <el-tag size="small" :type="STATUS[r.status]?.type">{{ STATUS[r.status]?.text ?? r.status }}</el-tag>
              <b>#{{ r.id }} {{ r.title }}</b>
            </span>
            <span class="muted small">
              {{ r.requested_by }} · {{ fmtTime(r.created_at) }} ·
              <router-link v-if="r.task_id" :to="`/tasks/${r.task_id}`">任务 #{{ r.task_id }}</router-link>
              <template v-else>设计助手</template>
            </span>
          </div>
        </template>
        <p class="desc">{{ r.description }}</p>
        <dl class="kv">
          <template v-if="r.details?.reason"><dt>停下的原因</dt><dd>{{ r.details.reason }}</dd></template>
          <template v-if="r.details?.requirement"><dt>需求</dt><dd>{{ r.details.requirement }}（{{ r.details.stage }} 阶段）</dd></template>
          <template v-if="r.requirement_id"><dt>MCP 开发</dt><dd>需求 #{{ r.requirement_id }}（<router-link :to="`/tasks/${r.develop_task_id}`">任务 #{{ r.develop_task_id }}</router-link>，Python（catia-mcp 工具））</dd></template>
          <template v-if="r.requesters.length">
            <dt>也需要</dt>
            <dd>
              <span v-for="(x, i) in r.requesters" :key="i">
                {{ x.user }}（<router-link v-if="x.task_id" :to="`/tasks/${x.task_id}`">任务 #{{ x.task_id }}</router-link><template v-else>设计助手</template>，{{ fmtTime(x.at) }}）
              </span>
            </dd>
          </template>
          <template v-if="r.tool_names.length">
            <dt>对应工具</dt>
            <dd>
              <el-tag v-for="t in r.tool_names" :key="t" size="small" :type="r.tools_online.includes(t) ? 'success' : 'info'" class="tool">{{ t }}</el-tag>
              <span class="muted small">（绿色：已在在线执行节点上）</span>
            </dd>
          </template>
          <template v-if="r.admin_note && !admin"><dt>管理员说明</dt><dd>{{ r.admin_note }}</dd></template>
          <template v-if="r.resolved_at"><dt>处理</dt><dd>{{ r.resolved_by ?? "系统（工具上线后自动）" }} · {{ fmtTime(r.resolved_at) }}</dd></template>
        </dl>
        <div v-if="admin" class="admin">
          <el-input v-model="form[r.id].tools" placeholder="提供这项能力的 catia-mcp 工具名，多个用逗号分隔" />
          <el-input v-model="form[r.id].note" placeholder="说明（发给需求人）" />
          <div class="actions">
            <template v-if="r.status === 'open' || r.status === 'accepted'">
              <el-button type="primary" @click="decide(r, 'accept')">{{ r.status === "accepted" ? "更新工具名" : "采纳" }}</el-button>
              <el-button v-if="r.status === 'open' && !r.requirement_id" :loading="converting === r.id" @click="develop(r)">转为 MCP 开发需求</el-button>
              <el-button @click="decide(r, 'publish')">标记已发布</el-button>
              <el-button type="danger" plain @click="decide(r, 'reject')">不采纳</el-button>
            </template>
            <el-button v-else @click="decide(r, 'reopen')">重新打开</el-button>
          </div>
        </div>
      </el-card>
    </template>
  </div>
</template>

<style scoped>
.small { font-size: 12px; }
.notes { display: flex; flex-direction: column; gap: 8px; }
.note {
  display: flex; gap: 12px; padding: 14px 16px; border-radius: 14px; background: var(--kbe-surface); border: 1px solid var(--kbe-sep);
  color: var(--kbe-text); text-decoration: none !important;
}
.note:hover { background: var(--kbe-fill-2); }
.dot { width: 8px; height: 8px; border-radius: 50%; margin-top: 7px; flex: none; }
.note.unread .dot { background: var(--kbe-accent); }
.note.unread .note-title { font-weight: 600; }
.note-main { min-width: 0; display: flex; flex-direction: column; gap: 4px; }
.note-body { white-space: pre-wrap; color: var(--kbe-text-2); font-size: 13px; overflow-wrap: anywhere; }
.head { display: flex; align-items: center; gap: 8px; min-width: 0; overflow-wrap: anywhere; }
.desc { margin: 0 0 8px; white-space: pre-wrap; overflow-wrap: anywhere; }
.kv { display: grid; grid-template-columns: 88px 1fr; gap: 6px 12px; margin: 0; font-size: 13px; }
.kv dt { color: var(--kbe-text-2); }
.kv dd { margin: 0; overflow-wrap: anywhere; }
.tool { margin-right: 6px; }
.admin { display: flex; flex-direction: column; gap: 8px; margin-top: 14px; padding-top: 14px; border-top: 1px solid var(--kbe-sep); }
.actions { display: flex; flex-wrap: wrap; gap: 8px; }
.actions .el-button + .el-button { margin-left: 0; }
.focus { outline: 2px solid var(--kbe-accent); }
@media (max-width: 768px) { .kv { grid-template-columns: 1fr; } .kv dt { margin-top: 4px; } }
</style>
