import { useEffect, useState } from "react";
import { Card, Descriptions, App } from "antd";
import { api } from "../api";

export default function SystemPage() {
  const [info, setInfo] = useState<any>(null);
  const { message } = App.useApp();
  useEffect(() => {
    api("/api/system").then(setInfo).catch((e) => message.error(e.message));
  }, []);
  if (!info) return <Card loading />;
  const p = info.llm.profile;
  return (
    <Card title="系统">
      <Descriptions bordered column={1} size="small">
        <Descriptions.Item label="版本">{info.version}</Descriptions.Item>
        <Descriptions.Item label="大模型">{info.llm.provider} / {info.llm.model}</Descriptions.Item>
        <Descriptions.Item label="模型档案">
          {p.name}：上下文 {p.context_tokens}，结构化输出 {p.structured_output}，原生工具调用 {p.native_tools ? "是" : "否"}，
          JSON 重试 {p.json_retries} 次，单步工具数 {p.max_tools_per_step}
        </Descriptions.Item>
        <Descriptions.Item label="向量模型">{info.embedding.provider} / {info.embedding.model}（{info.embedding.dim} 维）</Descriptions.Item>
        <Descriptions.Item label="重排模型">{info.rerank.provider}</Descriptions.Item>
        <Descriptions.Item label="数据库">{info.database}</Descriptions.Item>
        <Descriptions.Item label="工作流">
          最多自动修复 {info.workflow.max_repair_rounds} 轮；规格确认 {info.workflow.require_spec_approval ? "开启" : "关闭"}；
          代码评审 {info.workflow.require_review ? "开启" : "关闭"}；宏文件编码 {info.workflow.macro_encoding}
        </Descriptions.Item>
        <Descriptions.Item label="任务统计">{JSON.stringify(info.tasks)}</Descriptions.Item>
        <Descriptions.Item label="已发布工具">{info.releases}</Descriptions.Item>
        <Descriptions.Item label="在线执行节点">{info.nodes_online}</Descriptions.Item>
      </Descriptions>
    </Card>
  );
}
