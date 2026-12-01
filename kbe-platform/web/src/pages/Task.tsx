import { useEffect, useMemo, useState } from "react";
import { useParams } from "react-router-dom";
import {
  Alert, App, Button, Card, Col, Descriptions, Empty, Input, List, Modal, Row, Select, Space, Steps, Table, Tabs, Tag, Typography,
} from "antd";
import Editor, { DiffEditor } from "@monaco-editor/react";
import { api, fmtTime, post, STAGES, STATUS } from "../api";

const TERMINAL = new Set(["done", "cancelled", "failed", "needs_human", "waiting_human"]);
const dark = () => window.matchMedia?.("(prefers-color-scheme: dark)").matches;

function stageIndex(stage: string) {
  const i = STAGES.findIndex((s) => s.key === stage);
  return i < 0 ? 0 : i;
}

function Json({ value, height = 360, onChange, readOnly = true }: { value: any; height?: number; onChange?: (v: string) => void; readOnly?: boolean }) {
  return (
    <Editor
      height={height}
      language="json"
      theme={dark() ? "vs-dark" : "light"}
      value={typeof value === "string" ? value : JSON.stringify(value ?? {}, null, 2)}
      onChange={(v) => onChange?.(v ?? "")}
      options={{ readOnly, minimap: { enabled: false }, wordWrap: "on", fontSize: 13 }}
    />
  );
}

export default function TaskPage() {
  const { id } = useParams();
  const { message } = App.useApp();
  const [task, setTask] = useState<any>(null);
  const [trace, setTrace] = useState<any[]>([]);
  const [version, setVersion] = useState<number | null>(null);
  const [diff, setDiff] = useState(false);
  const [editCode, setEditCode] = useState<string | null>(null);
  const [specText, setSpecText] = useState<string | null>(null);
  const [rejecting, setRejecting] = useState(false);
  const [comment, setComment] = useState("");
  const [traceDetail, setTraceDetail] = useState<any>(null);

  const load = async () => {
    try {
      const t = await api(`/api/tasks/${id}`);
      setTask(t);
      setTrace(await api(`/api/tasks/${id}/trace`));
    } catch (e: any) {
      message.error(e.message);
    }
  };

  useEffect(() => {
    load();
    const timer = setInterval(() => {
      if (!task || !TERMINAL.has(task.status)) load();
    }, 2000);
    return () => clearInterval(timer);
  }, [id, task?.status]);

  const versions: any[] = task?.code_versions ?? [];
  const cv = useMemo(() => versions.find((v) => v.version === version) ?? versions[versions.length - 1], [versions, version]);
  const prev = cv ? versions.find((v) => v.version === cv.version - 1) : undefined;

  if (!task) return <Card loading />;
  const st = STATUS[task.status] ?? { color: "default", text: task.status };
  const ctx = task.context ?? {};

  const act = async (path: string, body?: any) => {
    try {
      await post(`/api/tasks/${id}/${path}`, body ?? {});
      message.success("已提交");
      setRejecting(false);
      setComment("");
      setSpecText(null);
      load();
    } catch (e: any) {
      message.error(e.message);
    }
  };

  const approve = () => {
    if (task.stage === "spec_review" && specText !== null) {
      try {
        return act("approve", { spec: JSON.parse(specText) });
      } catch {
        return message.error("规格 JSON 格式错误");
      }
    }
    return act("approve");
  };

  const submitCode = async () => {
    try {
      await post(`/api/tasks/${id}/code`, { code: editCode, note: "人工修改" });
      setEditCode(null);
      message.success("已提交新版本，重新检查");
      load();
    } catch (e: any) {
      message.error(e.message);
    }
  };

  const showTrace = async (eid: number) => setTraceDetail(await api(`/api/tasks/${id}/trace/${eid}`));

  const current = stageIndex(task.stage);
  const stepStatus = task.status === "failed" || task.status === "needs_human" ? "error" : task.status === "done" ? "finish" : "process";

  return (
    <Space direction="vertical" style={{ width: "100%" }} size="middle">
      <Card
      >
        <Space wrap style={{ width: "100%", justifyContent: "space-between", marginBottom: 16 }}>
          <Space wrap>
            <Typography.Title level={5} style={{ margin: 0 }}>任务 #{task.id} {task.requirement.title}</Typography.Title>
            <Tag color={st.color}>{st.text}</Tag>
          </Space>
          <Space wrap>
            {task.status === "waiting_human" && <Button type="primary" onClick={approve}>{task.stage === "spec_review" ? "确认规格" : "评审通过并发布"}</Button>}
            {task.status === "waiting_human" && <Button danger onClick={() => setRejecting(true)}>驳回</Button>}
            {["failed", "needs_human", "cancelled", "waiting_node"].includes(task.status) && <Button onClick={() => act("retry")}>重试</Button>}
            {!["done", "cancelled", "running"].includes(task.status) && <Button onClick={() => act("cancel")}>取消</Button>}
          </Space>
        </Space>
        <Steps size="small" current={current} status={stepStatus as any} items={STAGES.map((s) => ({ title: s.title }))} style={{ overflowX: "auto" }} />
        {task.message && <Alert style={{ marginTop: 12 }} type={task.status === "failed" || task.status === "needs_human" ? "error" : "info"} message={task.message} showIcon />}
        <Descriptions size="small" style={{ marginTop: 12 }} column={{ xs: 1, sm: 2, md: 4 }}>
          <Descriptions.Item label="自动修复轮数">{task.repair_round}</Descriptions.Item>
          <Descriptions.Item label="代码版本">{versions.length}</Descriptions.Item>
          <Descriptions.Item label="测试运行">{task.test_runs.length}</Descriptions.Item>
          <Descriptions.Item label="更新时间">{fmtTime(task.updated_at)}</Descriptions.Item>
        </Descriptions>
      </Card>

      <Card>
        <Tabs
          items={[
            {
              key: "spec", label: "需求规格",
              children: (
                <Row gutter={16}>
                  <Col xs={24} lg={10}>
                    <Typography.Title level={5}>原始需求</Typography.Title>
                    <Typography.Paragraph style={{ whiteSpace: "pre-wrap" }}>{task.requirement.description}</Typography.Paragraph>
                    {ctx.spec?.open_questions?.length > 0 && (
                      <Alert type="warning" message="待确认问题" description={<ul>{ctx.spec.open_questions.map((q: string) => <li key={q}>{q}</li>)}</ul>} />
                    )}
                  </Col>
                  <Col xs={24} lg={14}>
                    <Typography.Title level={5}>结构化规格 {task.stage === "spec_review" && task.status === "waiting_human" && <Tag color="warning">可直接编辑后确认</Tag>}</Typography.Title>
                    {ctx.spec ? (
                      <Json value={specText ?? ctx.spec} height={460} readOnly={!(task.stage === "spec_review" && task.status === "waiting_human")} onChange={setSpecText} />
                    ) : <Empty description="规格生成中" />}
                  </Col>
                </Row>
              ),
            },
            { key: "plan", label: "实现方案", children: ctx.plan ? <Json value={ctx.plan} height={420} /> : <Empty /> },
            {
              key: "code", label: `代码（${versions.length}）`,
              children: cv ? (
                <Space direction="vertical" style={{ width: "100%" }}>
                  <Space wrap>
                    <Select
                      style={{ width: 260 }}
                      value={cv.version}
                      onChange={(v) => { setVersion(v); setEditCode(null); }}
                      options={versions.map((v) => ({ value: v.version, label: `v${v.version}（${{ generate: "生成", repair: "修复", human: "人工" }[v.source as string] ?? v.source}）${v.check ? (v.check.ok ? " ✓" : " ✗") : ""}` }))}
                    />
                    {prev && <Button onClick={() => setDiff(!diff)}>{diff ? "查看代码" : `与 v${prev.version} 对比`}</Button>}
                    {editCode === null
                      ? <Button onClick={() => { setDiff(false); setEditCode(cv.code); }} disabled={task.status === "running"}>人工修改</Button>
                      : <><Button type="primary" onClick={submitCode}>提交为新版本</Button><Button onClick={() => setEditCode(null)}>放弃</Button></>}
                    <a href="#" onClick={async (e) => { e.preventDefault(); const r = await api(`/api/tasks/${id}/code/${cv.version}/full`); Modal.info({ width: 1000, title: "完整宏（含运行时与函数库）", content: <Editor height={500} language="vb" value={r.source} options={{ readOnly: true, minimap: { enabled: false } }} /> }); }}>查看完整宏</a>
                  </Space>
                  {diff && prev ? (
                    <DiffEditor height={520} language="vb" theme={dark() ? "vs-dark" : "light"} original={prev.code} modified={cv.code} options={{ readOnly: true, renderSideBySide: true }} />
                  ) : (
                    <Editor height={520} language="vb" theme={dark() ? "vs-dark" : "light"} value={editCode ?? cv.code} onChange={(v) => editCode !== null && setEditCode(v ?? "")} options={{ readOnly: editCode === null, minimap: { enabled: false }, fontSize: 13 }} />
                  )}
                  {cv.check && (
                    <Table
                      size="small"
                      rowKey={(_, i) => String(i)}
                      pagination={false}
                      title={() => <Space>静态检查 {cv.check.ok ? <Tag color="success">通过</Tag> : <Tag color="error">未通过</Tag>}{!cv.check.api_strict && <Tag>API 库为样例，API 问题仅作警告</Tag>}</Space>}
                      dataSource={cv.check.issues}
                      columns={[
                        { title: "级别", dataIndex: "severity", width: 80, render: (s: string) => <Tag color={s === "error" ? "error" : "warning"}>{s}</Tag> },
                        { title: "行", dataIndex: "line", width: 60 },
                        { title: "规则", dataIndex: "code", width: 160 },
                        { title: "说明", render: (_: unknown, i: any) => <>{i.message}{i.hint && <Typography.Text type="secondary">（{i.hint}）</Typography.Text>}</> },
                      ]}
                    />
                  )}
                  {cv.notes && cv.source === "repair" && (() => {
                    try {
                      const n = JSON.parse(cv.notes);
                      return <Alert type="info" message={`修复原因：${n.failure?.summary ?? ""}`} description={n.explanation} />;
                    } catch { return null; }
                  })()}
                </Space>
              ) : <Empty description="尚未生成代码" />,
            },
            {
              key: "test", label: `测试（${task.test_runs.length}）`,
              children: (
                <Row gutter={16}>
                  <Col xs={24} lg={9}>
                    <Typography.Title level={5}>测试规格</Typography.Title>
                    {ctx.test_spec ? <Json value={ctx.test_spec} height={420} /> : <Empty />}
                  </Col>
                  <Col xs={24} lg={15}>
                    <List
                      dataSource={[...task.test_runs].reverse()}
                      locale={{ emptyText: "还没有运行测试" }}
                      renderItem={(r: any) => (
                        <List.Item>
                          <Card size="small" style={{ width: "100%" }} title={<Space>运行 #{r.id}{r.ok ? <Tag color="success">通过</Tag> : <Tag color="error">未通过</Tag>}<Typography.Text type="secondary">{fmtTime(r.created_at)} · {r.duration_s.toFixed(1)}s</Typography.Text></Space>}>
                            <Typography.Text type="secondary">目录：{r.run_dir}</Typography.Text>
                            <Table
                              size="small" pagination={false} rowKey={(_, i) => String(i)} dataSource={r.assertions}
                              tableLayout="fixed"
                              columns={[
                                { title: "断言", render: (_: unknown, a: any) => <code style={{ wordBreak: "break-all" }}>{JSON.stringify(a.assertion)}</code> },
                                { title: "结果", width: 70, render: (_: unknown, a: any) => a.ok ? <Tag color="success">通过</Tag> : <Tag color="error">失败</Tag> },
                                { title: "说明", dataIndex: "detail" },
                              ]}
                            />
                            {r.log && <pre style={{ maxHeight: 200, overflow: "auto", fontSize: 12, marginTop: 8 }}>{r.log}</pre>}
                            {r.macro?.error && <Alert type="error" message={r.macro.error} />}
                          </Card>
                        </List.Item>
                      )}
                    />
                  </Col>
                </Row>
              ),
            },
            {
              key: "trace", label: `追踪（${trace.length}）`,
              children: (
                <Table
                  size="small" rowKey="id" dataSource={trace} pagination={{ pageSize: 50 }} scroll={{ x: 800 }}
                  onRow={(r) => ({ onClick: () => showTrace(r.id), style: { cursor: "pointer" } })}
                  columns={[
                    { title: "时间", dataIndex: "created_at", width: 170, render: fmtTime },
                    { title: "阶段", dataIndex: "stage", width: 100 },
                    { title: "类型", dataIndex: "kind", width: 70, render: (k: string) => <Tag>{k}</Tag> },
                    { title: "名称", dataIndex: "name" },
                    { title: "结果", dataIndex: "ok", width: 60, render: (ok: boolean) => ok ? "✓" : <Tag color="error">✗</Tag> },
                    { title: "耗时 ms", dataIndex: "duration_ms", width: 90 },
                    { title: "Token 入/出", width: 110, render: (_: unknown, r: any) => r.tokens_in || r.tokens_out ? `${r.tokens_in}/${r.tokens_out}` : "" },
                  ]}
                />
              ),
            },
            {
              key: "history", label: "审批记录",
              children: (
                <Table size="small" rowKey={(_, i) => String(i)} pagination={false} dataSource={task.approvals}
                  columns={[{ title: "时间", dataIndex: "created_at", render: fmtTime }, { title: "环节", dataIndex: "stage" }, { title: "决定", dataIndex: "decision" }, { title: "意见", dataIndex: "comment" }]} />
              ),
            },
          ]}
        />
      </Card>

      <Modal open={rejecting} title="驳回意见" onCancel={() => setRejecting(false)} onOk={() => act("reject", { comment })} okText="驳回" okButtonProps={{ danger: true }}>
        <Input.TextArea rows={5} value={comment} onChange={(e) => setComment(e.target.value)} placeholder={task.stage === "spec_review" ? "说明规格哪里不对，平台会重新整理" : "说明代码需要怎么改，平台会按意见修改并重新测试"} />
      </Modal>
      <Modal open={!!traceDetail} width={1000} title={traceDetail && `${traceDetail.kind} · ${traceDetail.name}`} onCancel={() => setTraceDetail(null)} footer={null}>
        {traceDetail && (
          <Tabs items={[
            { key: "in", label: "输入", children: <Json value={traceDetail.input} height={480} /> },
            { key: "out", label: "输出", children: <Json value={traceDetail.output} height={480} /> },
          ]} />
        )}
      </Modal>
    </Space>
  );
}
