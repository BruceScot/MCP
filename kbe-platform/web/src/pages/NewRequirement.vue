<script setup lang="ts">
import PageHeader from "../components/PageHeader.vue";
import { reactive } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { LANGUAGES, post } from "../api";

const EXAMPLE = `在当前零件中，按输入的数量和间距沿 X 方向创建一排点，放在几何集 KBE_Points 中，点命名为 KBE_P1、KBE_P2…
输入：数量 Count（默认 5），间距 Spacing（默认 10mm）。
完成后更新零件。`;
// a draft from the design assistant ("生成 KBE 工具") arrives in history.state
const draft = (history.state?.draft ?? null) as { title: string; description: string; language: string; notes?: string } | null;
const form = reactive({ title: draft?.title ?? "", description: draft?.description ?? "", language: draft?.language ?? "catscript" });
const router = useRouter();

async function submit() {
  if (!form.title.trim() || !form.description.trim()) return ElMessage.warning("请填写标题和描述");
  try {
    const r = await post("/api/requirements", form);
    ElMessage.success("已提交，平台开始整理需求规格");
    router.push(`/tasks/${r.task.id}`);
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
</script>

<template>
  <div class="page" style="max-width: 900px">
  <PageHeader title="提交需求" subtitle="描述你想要的 KBE 工具，平台会整理成需求规格请你确认，再生成代码并在 CATIA 中验证" />
  <el-card>
    <el-alert v-if="draft" type="info" :closable="false" show-icon title="根据设计助手中的对话生成，请核对后提交" :description="draft.notes || undefined" style="margin-bottom: 12px" />
    <p class="muted">尽量写清楚：工具的输入、前提条件（需要打开什么模型、存在哪些元素）、要做什么、输出什么、命名和设计规则，以及怎样算完成。平台会先整理成需求规格请您确认。</p>
    <el-form label-position="top">
      <el-form-item label="需求标题" required><el-input v-model="form.title" maxlength="300" placeholder="例如：批量创建安装点" /></el-form-item>
      <el-form-item label="需求描述" required><el-input v-model="form.description" type="textarea" :rows="10" :placeholder="EXAMPLE" /></el-form-item>
      <el-form-item label="交付形式">
        <el-select v-model="form.language" style="width: 320px">
          <el-option v-for="l in LANGUAGES" :key="l.value" :value="l.value" :label="l.label" />
        </el-select>
      </el-form-item>
      <el-button type="primary" @click="submit">提交</el-button>
      <el-button @click="Object.assign(form, { title: '批量创建坐标点', description: EXAMPLE })">填入示例</el-button>
    </el-form>
  </el-card>
  </div>
</template>
