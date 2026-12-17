<script setup lang="ts">
// Pipeline prompt templates (admin): view, edit a draft, publish a version (used by every new model call at once),
// look at / restore earlier versions, or go back to the built-in file. A template can also get a copy that only
// one language uses (e.g. csharp/generate.md).
import PageHeader from "../components/PageHeader.vue";
import CodeEditor from "../components/CodeEditor.vue";
import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, fmtTime, langLabel, LANGUAGES, post } from "../api";

// what each template is for (the same names as server prompts/*.md)
const PURPOSE: Record<string, string> = {
  system: "系统提示：所有阶段共用的角色和规则",
  expand: "检索词扩展：把需求变成中英文检索词",
  spec: "需求规格：把需求写成结构化规格",
  spec_chat: "规格讨论：在规格阶段和设计师对话",
  spec_revise: "按讨论修订规格",
  manual_ops: "手动操作参考：设计师在 CATIA 中怎样手动完成",
  approach: "选型：给出实现方案的候选并推荐",
  approach_manual: "选型（设计师补充说明后重新选型）",
  plan: "技术方案：实现步骤",
  generate: "生成代码",
  code_review: "代码复查：编译通过后按选型复查",
  repair: "自动修复：按检查或运行错误修改代码",
  testspec: "测试设计：自动测试",
  testspec_semi: "测试设计：半自动测试",
  testspec_manual: "测试设计：手动测试",
  testspec_fix: "测试设计修正：测试本身有误时",
  investigate: "失败分析：运行失败时查找原因",
  capability_check: "能力检查：catia-mcp 是否缺少工具",
  task_chat: "过程与讨论：任务中的对话",
  task_conclude: "过程与讨论：生成结论",
  learn_fix: "总结修复经验（知识沉淀）",
  recipe: "整理操作配方（知识库）",
  enrich: "知识增强：摘要、问题、关键词",
  assistant: "设计助手",
  requirement_draft: "设计助手：根据对话生成需求",
  vision_describe: "图片描述（视觉模型）",
  model_knowledge: "设计数模 → 知识草稿",
  runtime_ask: "KBE 程序运行中提问（Kbe.Ask）",
  runtime_look: "KBE 程序运行中看图（Kbe.Look）",
  runtime_agent: "KBE 程序运行中让 AI 操作 CATIA（Kbe.Agent）",
};
const SOURCE: Record<string, { text: string; type: "success" | "info" | "warning" }> = {
  published: { text: "已发布", type: "success" },
  builtin: { text: "内置", type: "info" },
  override: { text: "覆盖目录", type: "warning" },
};
const base = (name: string) => name.split("/").pop()!.replace(/\.md$/, "");
const folder = (name: string) => (name.includes("/") ? name.split("/")[0] : "");
const folderLabel = (f: string) => (f === "teamcenter" ? "Teamcenter" : langLabel(f));
const purpose = (name: string) => PURPOSE[base(name)] ?? "";

const list = ref<any[]>([]);
const q = ref("");
const sel = ref<string>("");
const item = ref<any>(null);
const text = ref("");
const diffWith = ref<string | null>(null); // compare the editor with this text
const busy = ref(false);
const loadList = () => api<any[]>("/api/prompts").then((r) => (list.value = r)).catch((e) => ElMessage.error(e.message));
onMounted(async () => {
  await loadList();
  if (list.value.length) open(list.value.find((p) => p.name === "generate.md")?.name ?? list.value[0].name);
});
const shown = computed(() => {
  const k = q.value.trim().toLowerCase();
  return list.value.filter((p) => !k || p.name.includes(k) || purpose(p.name).includes(k));
});
const dirty = computed(() => !!item.value && text.value !== (item.value.draft?.content ?? item.value.current));
const missing = computed(() => {
  // placeholders of the built-in template the edited text no longer has: those values would not reach the model
  if (!item.value) return [];
  return item.value.placeholders.filter((p: string) => !text.value.includes(`{${p}}`));
});

async function open(name: string) {
  if (dirty.value) {
    try {
      await ElMessageBox.confirm("当前修改还没有保存，切换后会丢失。", "切换模板", { type: "warning", confirmButtonText: "切换" });
    } catch {
      return;
    }
  }
  sel.value = name;
  diffWith.value = null;
  item.value = await api(`/api/prompts/item?name=${encodeURIComponent(name)}`);
  text.value = item.value.draft?.content ?? item.value.current;
}

async function saveDraft() {
  busy.value = true;
  try {
    await api("/api/prompts/draft", { method: "PUT", body: JSON.stringify({ name: sel.value, content: text.value }) });
    ElMessage.success("草稿已保存（还没有生效，发布后才用于流水线）");
    await Promise.all([open(sel.value), loadList()]);
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    busy.value = false;
  }
}

async function publish() {
  let note = "";
  try {
    const warn = missing.value.length ? `注意：内置模板中的 ${missing.value.map((p: string) => `{${p}}`).join("、")} 在新内容里没有了，这些信息不会再交给模型。\n` : "";
    note = (await ElMessageBox.prompt(`${warn}发布后，所有新的模型调用立即使用这一版（进行中的任务从下一个阶段开始使用）。请写一句修改说明：`, `发布 ${sel.value}`, {
      inputPlaceholder: "如：生成代码时要求先检查选择集",
      confirmButtonText: "发布",
    })).value;
  } catch {
    return;
  }
  busy.value = true;
  try {
    const r = await post("/api/prompts/publish", { name: sel.value, content: text.value, note, base_version: item.value.version });
    ElMessage.success(`已发布第 ${r.version} 版`);
    await Promise.all([open(sel.value), loadList()]);
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    busy.value = false;
  }
}

async function dropDraft() {
  await api(`/api/prompts/draft?name=${encodeURIComponent(sel.value)}`, { method: "DELETE" });
  await Promise.all([open(sel.value), loadList()]);
}

async function restore(version: number) {
  const what = version ? `第 ${version} 版` : "内置版本";
  try {
    await ElMessageBox.confirm(`把${what}重新发布为最新版本？之前的各版本都会保留。`, "恢复", { type: "warning" });
  } catch {
    return;
  }
  try {
    await post("/api/prompts/restore", { name: sel.value, version });
    ElMessage.success(`已恢复${what}`);
    await Promise.all([open(sel.value), loadList()]);
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}

// a copy of the selected template that only one language uses
const langPick = ref("");
async function makeLanguageCopy() {
  if (!langPick.value) return;
  const name = `${langPick.value}/${base(sel.value)}.md`;
  if (!list.value.some((p) => p.name === name)) {
    await api("/api/prompts/draft", { method: "PUT", body: JSON.stringify({ name, content: item.value.current }) });
    await loadList();
  }
  langPick.value = "";
  await open(name);
}
</script>

<template>
  <div class="page">
    <PageHeader title="提示词" subtitle="流水线各阶段交给大模型的提示词模板：修改后保存草稿，发布后立即用于所有新的模型调用；每次发布都保留版本，可以随时恢复" />
    <div class="layout">
      <el-card class="list">
        <el-input v-model="q" placeholder="搜索模板或用途" clearable size="small" />
        <div class="items">
          <div v-for="p in shown" :key="p.name" class="it" :class="{ on: p.name === sel }" @click="open(p.name)">
            <div class="row1">
              <code>{{ p.name }}</code>
              <el-tag v-if="folder(p.name)" size="small" effect="plain">{{ folderLabel(folder(p.name)) }} 专用</el-tag>
            </div>
            <div class="desc">{{ purpose(p.name) || "—" }}</div>
            <div class="row2">
              <el-tag size="small" :type="SOURCE[p.source]?.type ?? 'info'">{{ SOURCE[p.source]?.text ?? p.source }}{{ p.source === "published" ? ` v${p.version}` : "" }}</el-tag>
              <el-tag v-if="p.draft" size="small" type="warning" effect="plain">有草稿</el-tag>
              <span v-if="p.updated_at" class="muted tiny">{{ fmtTime(p.updated_at) }}{{ p.updated_by ? ` · ${p.updated_by}` : "" }}</span>
            </div>
          </div>
        </div>
      </el-card>

      <el-card v-if="item" class="editor">
        <template #header>
          <div class="head">
            <div>
              <b><code>{{ item.name }}</code></b>
              <span class="muted small">　{{ purpose(item.name) }}</span>
              <div class="muted small">
                当前生效：{{ item.source === "published" ? `第 ${item.version} 版（网页发布）` : item.source === "override" ? "KBE_PROMPT_DIR 中的文件" : "内置文件" }}
                <template v-if="item.draft"> · 正在编辑草稿（{{ fmtTime(item.draft.updated_at) }}{{ item.draft.by ? ` · ${item.draft.by}` : "" }}，未生效）</template>
              </div>
            </div>
            <div class="actions">
              <el-button size="small" :disabled="!dirty" :loading="busy" @click="saveDraft">保存草稿</el-button>
              <el-button v-if="item.draft" size="small" @click="dropDraft">放弃草稿</el-button>
              <el-button size="small" type="primary" :loading="busy" :disabled="!dirty && !item.draft" @click="publish">发布</el-button>
            </div>
          </div>
        </template>
        <div class="tools">
          <span class="muted small">
            变量（运行时由平台填入，要保留）：
            <code v-for="p in item.placeholders" :key="p" class="ph" :class="{ gone: missing.includes(p) }">{{ "{" + p + "}" }}</code>
            <template v-if="!item.placeholders.length">无</template>
            。正文中的花括号要写成 <code v-pre>{{</code> 和 <code v-pre>}}</code>。
          </span>
          <span class="right">
            <el-radio-group :model-value="diffWith === null ? 'edit' : diffWith === item.current ? 'current' : 'file'" size="small"
              @change="(v: string) => (diffWith = v === 'edit' ? null : v === 'current' ? item.current : item.file)">
              <el-radio-button value="edit">编辑</el-radio-button>
              <el-radio-button value="current">对比当前生效</el-radio-button>
              <el-radio-button value="file">对比内置</el-radio-button>
            </el-radio-group>
          </span>
        </div>
        <CodeEditor v-model="text" language="markdown" :read-only="false" :original="diffWith" :height="520" />
        <div v-if="!folder(item.name)" class="lang">
          <span class="muted small">只想改某种语言的这一阶段：</span>
          <el-select v-model="langPick" size="small" placeholder="选择语言" style="width: 180px">
            <el-option v-for="l in LANGUAGES" :key="l.value" :value="l.value" :label="langLabel(l.value)" />
          </el-select>
          <el-button size="small" :disabled="!langPick" @click="makeLanguageCopy">建立语言专用版本</el-button>
        </div>
        <h4>版本历史</h4>
        <el-table :data="item.history" size="small" empty-text="还没有在网页上发布过，当前用的是文件">
          <el-table-column label="版本" width="70"><template #default="{ row }">v{{ row.version }}</template></el-table-column>
          <el-table-column label="说明" min-width="200"><template #default="{ row }">{{ row.note || (row.reset ? "恢复内置版本" : "-") }}</template></el-table-column>
          <el-table-column label="发布" width="170"><template #default="{ row }">{{ fmtTime(row.created_at) }}<div class="muted tiny">{{ row.by }}</div></template></el-table-column>
          <el-table-column width="150">
            <template #default="{ row }">
              <el-button v-if="!row.reset" size="small" link type="primary" @click="diffWith = row.content">对比</el-button>
              <el-button v-if="row.version !== item.version" size="small" link @click="restore(row.version)">恢复此版</el-button>
            </template>
          </el-table-column>
        </el-table>
        <div class="foot"><el-button v-if="item.source === 'published'" size="small" @click="restore(0)">恢复内置版本</el-button></div>
      </el-card>
    </div>
  </div>
</template>

<style scoped>
.layout { display: grid; grid-template-columns: 300px minmax(0, 1fr); gap: 16px; align-items: start; }
.items { margin-top: 10px; max-height: calc(100vh - 220px); overflow-y: auto; }
@media (max-width: 900px) { .layout { grid-template-columns: minmax(0, 1fr); } .items { max-height: 260px; } }
.it { padding: 8px 10px; border-radius: 9px; cursor: pointer; margin-bottom: 2px; }
.it:hover { background: var(--kbe-fill-2); }
.it.on { background: var(--kbe-accent-soft); }
.row1, .row2 { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.row1 code { font-size: 12.5px; word-break: break-all; }
.desc { font-size: 12px; color: var(--kbe-text-2); margin: 2px 0 4px; }
.tiny { font-size: 11px; }
.small { font-size: 12.5px; }
.head { display: flex; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.actions { display: flex; gap: 6px; flex-wrap: wrap; align-items: flex-start; }
.tools { display: flex; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin-bottom: 8px; align-items: center; }
.ph { margin: 0 2px; padding: 0 4px; border-radius: 4px; background: var(--kbe-fill-2); }
.ph.gone { background: rgba(255, 59, 48, 0.15); color: var(--kbe-red, #ff3b30); text-decoration: line-through; }
.lang { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin-top: 10px; }
h4 { margin: 18px 0 8px; }
.foot { margin-top: 10px; }
</style>
