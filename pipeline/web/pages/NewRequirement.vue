<script setup lang="ts">
import PageHeader from "@shared/components/PageHeader.vue";
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api, LANGUAGES, langLabel, languageStack, post, STACKS } from "@shared/api";

const EXAMPLES: Record<string, { title: string; text: string; hint: string }> = {
  catia: {
    title: "批量创建坐标点",
    text: `在当前零件中，按输入的数量和间距沿 X 方向创建一排点，放在几何集 KBE_Points 中，点命名为 KBE_P1、KBE_P2…
输入：数量 Count（默认 5），间距 Spacing（默认 10mm）。
完成后更新零件。`,
    hint: "尽量写清楚：工具的输入、前提条件（需要打开什么模型、存在哪些元素）、要做什么、输出什么、命名和设计规则，以及怎样算完成。",
  },
  mcppy: {
    title: "统计几何集中的元素",
    text: `新增 catia-mcp 只读工具：输入几何集名称 geoset，返回其中元素的数量 count 和名称列表 names。
几何集不存在时报错。`,
    hint: "开发一个 catia-mcp 新工具（Python）：写清楚工具做什么、参数（名称、类型、单位）、返回哪些字段、是否修改模型，以及出错时的行为。代码由管理员评审，随下一个 catia-mcp 版本发布到所有执行节点。",
  },
  teamcenter: {
    title: "复制零件",
    text: `按输入的 Item ID 找到零件，新建一个 Item，名称为原名称加后缀，放在测试文件夹中，输出新 Item ID。
输入：源 Item ID source（默认 000002），后缀 suffix（默认 " KBE_TEST copy"）。`,
    hint: "尽量写清楚：要查找或处理哪些对象（类型、查询条件）、读写哪些属性、新建什么对象、输出什么，以及怎样算完成。程序在 Teamcenter 测试环境中用测试账号运行，新建的测试对象会在验证后删除。",
  },
};
// a draft from the design assistant ("生成 KBE 工具") arrives in history.state
// …or from a recipe's 生成参考程序 (recipe set): the published program becomes the recipe's reference program
const draft = (history.state?.draft ?? null) as {
  title: string; description: string; language: string; notes?: string; recipe?: { doc_id: number; title: string };
} | null;
const recipe = draft?.recipe ?? null;
const REF_LANGS = ["csharp", "vbnet", "pyauto"];  // the languages a reference program is kept in
const form = reactive({
  title: draft?.title ?? "",
  description: draft?.description ?? "",
  language: draft?.language ?? "catscript",
  manual_ops: false,
  ref_tools: [] as number[],
});
// published tools to reuse (their current version); the pipeline gives their programs to its stages (12-23)
const tools = ref<any[]>([]);
onMounted(() =>
  api<any[]>("/api/releases")
    .then((r) => (tools.value = r.filter((x) => x.current)))
    .catch(() => {}),
);
const stackTools = computed(() => tools.value.filter((t) => (t.stack || "catia") === stack.value));
const stack = ref(languageStack(form.language));
const languages = computed(() => LANGUAGES.filter((l) => l.stack === stack.value && (!recipe || REF_LANGS.includes(l.value))));
const example = computed(() => EXAMPLES[form.language === "mcppy" ? "mcppy" : stack.value]);
watch(stack, (v) => {
  if (languageStack(form.language) !== v) form.language = languages.value[0].value;
});
const router = useRouter();

async function submit() {
  if (!form.title.trim() || !form.description.trim()) return ElMessage.warning("请填写标题和描述");
  try {
    const r = await post(recipe ? `/api/kb/docs/${recipe.doc_id}/reference-programs` : "/api/requirements", form);
    ElMessage.success("已提交，平台开始整理需求规格");
    router.push(`/tasks/${r.task.id}`);
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
</script>

<template>
  <div class="page" style="max-width: 900px">
  <PageHeader title="提交需求" subtitle="描述你想要的 KBE 工具，平台会整理成需求规格请你确认，再生成代码并在目标系统中自动验证" />
  <el-card>
    <el-alert v-if="recipe" type="info" :closable="false" show-icon :title="`按配方《${recipe.title}》生成参考程序`" description="测试通过并发布后，程序保存为这个配方的参考程序（已有的同语言参考程序会被替换）。可以先选择要参考的已发布工具，核对后提交。" style="margin-bottom: 12px" />
    <el-alert v-else-if="draft" type="info" :closable="false" show-icon title="根据设计助手中的对话生成，请核对后提交" :description="draft.notes || undefined" style="margin-bottom: 12px" />
    <el-form label-position="top">
      <el-form-item label="技术栈">
        <div class="stacks">
          <button v-for="s in STACKS" :key="s.value" type="button" class="stack" :class="{ on: stack === s.value }" @click="stack = s.value">
            <b>{{ s.label }}</b><span>{{ s.hint }}</span>
          </button>
        </div>
      </el-form-item>
      <p class="muted" style="font-size: 13px; line-height: 1.6; margin: 0 0 12px">{{ example.hint }}平台会先整理成需求规格请您确认。</p>
      <el-form-item label="需求标题" required><el-input v-model="form.title" maxlength="300" :placeholder="`例如：${example.title}`" /></el-form-item>
      <el-form-item label="需求描述" required><el-input v-model="form.description" type="textarea" :rows="10" :placeholder="example.text" /></el-form-item>
      <el-form-item label="交付形式">
        <el-select v-model="form.language" style="width: 100%; max-width: 360px">
          <el-option v-for="l in languages" :key="l.value" :value="l.value" :label="l.label" />
        </el-select>
      </el-form-item>
      <el-form-item v-if="stackTools.length" label="参考已发布工具（可选）">
        <el-select v-model="form.ref_tools" multiple filterable :multiple-limit="5" clearable placeholder="选择要复用做法的工具" style="width: 100%">
          <el-option v-for="t in stackTools" :key="t.requirement_id" :value="t.requirement_id" :label="`${t.name} v${t.version}`">
            {{ t.name }} v{{ t.version }} <span class="muted" style="font-size: 12px">· {{ langLabel(t.language) }}</span>
          </el-option>
        </el-select>
        <div class="muted" style="font-size: 12px; line-height: 1.5">
          流水线各阶段会参考所选工具当前版本的程序，复用其中相同功能的做法。也可以在需求描述中直接写出工具名称。
        </div>
      </el-form-item>
      <el-form-item>
        <div>
          <el-checkbox v-model="form.manual_ops">选型前生成手动操作参考</el-checkbox>
          <div class="muted" style="font-size: 12px; line-height: 1.5">
            可选，默认不生成。开启后，选型前先让模型写出在 CATIA 界面中手动怎样操作（未验证，可在流水线中修改），作为后续各阶段的参考。
          </div>
        </div>
      </el-form-item>
      <el-button type="primary" @click="submit">提交</el-button>
      <el-button @click="Object.assign(form, { title: example.title, description: example.text })">填入示例</el-button>
    </el-form>
  </el-card>
  </div>
</template>

<style scoped>
.stacks { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 10px; width: 100%; }
.stack {
  display: flex; flex-direction: column; gap: 4px; text-align: left; padding: 12px 14px; cursor: pointer;
  border: 1px solid var(--el-border-color); border-radius: 12px; background: var(--el-bg-color); color: var(--el-text-color-primary);
  font: inherit; transition: border-color .15s, box-shadow .15s;
}
.stack span { font-size: 12px; color: var(--el-text-color-secondary); line-height: 1.4; }
.stack.on { border-color: var(--el-color-primary); box-shadow: 0 0 0 3px var(--el-color-primary-light-8); }
</style>
