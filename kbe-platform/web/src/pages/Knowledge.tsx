import { useEffect, useState } from "react";
import { App, Button, Card, Checkbox, Col, Form, Input, List, Modal, Row, Select, Space, Statistic, Switch, Table, Tag, Typography, Upload } from "antd";
import { UploadOutlined } from "@ant-design/icons";
import { api, currentUser, fmtTime, post } from "../api";

const KINDS = [
  { value: "api", label: "CATIA API" },
  { value: "funclib", label: "函数库" },
  { value: "rule", label: "规范" },
  { value: "doc", label: "文档" },
  { value: "code", label: "代码" },
  { value: "case", label: "案例" },
  { value: "errorfix", label: "修复经验" },
];
const kindLabel = (k: string) => KINDS.find((x) => x.value === k)?.label ?? k;

export default function KnowledgePage() {
  const { message } = App.useApp();
  const [stats, setStats] = useState<any>(null);
  const [docs, setDocs] = useState<any[]>([]);
  const [kindFilter, setKindFilter] = useState<string | undefined>();
  const [q, setQ] = useState("");
  const [kinds, setKinds] = useState<string[]>([]);
  const [hits, setHits] = useState<any[] | null>(null);
  const [apiName, setApiName] = useState("");
  const [apiResult, setApiResult] = useState<any>(null);
  const [adding, setAdding] = useState(false);
  const [form] = Form.useForm();

  const load = () => {
    api("/api/kb/stats").then(setStats).catch((e) => message.error(e.message));
    api<any[]>(`/api/kb/docs${kindFilter ? `?kind=${kindFilter}` : ""}`).then(setDocs);
  };
  useEffect(load, [kindFilter]);

  const search = async () => {
    if (!q.trim()) return;
    setHits(await api(`/api/kb/search?q=${encodeURIComponent(q)}&k=10${kinds.length ? `&kinds=${kinds.join(",")}` : ""}`));
  };
  const lookup = async () => apiName.trim() && setApiResult(await api(`/api/kb/api/${encodeURIComponent(apiName.trim())}`));
  const toggle = async (d: any) => { await api(`/api/kb/docs/${d.id}`, { method: "PATCH", body: JSON.stringify({ enabled: !d.enabled }), headers: { "Content-Type": "application/json" } }); load(); };
  const del = (d: any) => Modal.confirm({ title: `删除「${d.title}」？`, onOk: async () => { await api(`/api/kb/docs/${d.id}`, { method: "DELETE" }); load(); } });
  const addDoc = async (v: any) => { try { await post("/api/kb/docs", v); setAdding(false); form.resetFields(); load(); } catch (e: any) { message.error(e.message); } };

  return (
    <Space direction="vertical" style={{ width: "100%" }} size="middle">
      <Card>
        <Row gutter={16}>
          <Col xs={12} md={6}><Statistic title="文档" value={stats ? Object.values(stats.docs as Record<string, number>).reduce((a, b) => a + b, 0) : 0} /></Col>
          <Col xs={12} md={6}><Statistic title="检索片段" value={stats?.chunks ?? 0} /></Col>
          <Col xs={12} md={6}><Statistic title="API 接口 / 成员" value={stats?.api ? `${stats.api.interfaces} / ${stats.api.members}` : "-"} /></Col>
          <Col xs={12} md={6}>
            <Statistic title="API 来源" value={stats?.api?.complete ? "R34 类型库（完整）" : "样例（不完整）"} valueStyle={{ fontSize: 16 }} />
          </Col>
        </Row>
        {stats?.api && !stats.api.complete && (
          <Typography.Paragraph type="warning" style={{ marginTop: 8, marginBottom: 0 }}>
            当前使用内置的 API 样例。请在装有 CATIA 的电脑上运行 <code>kbe-admin export-typelib</code>，再在下方导入，以启用严格的 API 校验。
          </Typography.Paragraph>
        )}
      </Card>

      <Row gutter={16}>
        <Col xs={24} lg={14}>
          <Card title="检索测试">
            <Space.Compact style={{ width: "100%" }}>
              <Input value={q} onChange={(e) => setQ(e.target.value)} onPressEnter={search} placeholder="例如：在几何集中创建点 / AddNewPointCoord" />
              <Button type="primary" onClick={search}>检索</Button>
            </Space.Compact>
            <Checkbox.Group style={{ marginTop: 8 }} options={KINDS} value={kinds} onChange={(v) => setKinds(v as string[])} />
            {hits && (
              <List size="small" style={{ marginTop: 8 }} dataSource={hits} locale={{ emptyText: "没有结果" }}
                renderItem={(h: any) => (
                  <List.Item>
                    <List.Item.Meta title={<Space><Tag>{kindLabel(h.kind)}</Tag>{h.title}<Typography.Text type="secondary">{h.score.toFixed(4)}</Typography.Text></Space>}
                      description={<pre style={{ whiteSpace: "pre-wrap", margin: 0, fontSize: 12 }}>{h.text.slice(0, 600)}</pre>} />
                  </List.Item>
                )} />
            )}
          </Card>
        </Col>
        <Col xs={24} lg={10}>
          <Card title="API 查询">
            <Space.Compact style={{ width: "100%" }}>
              <Input value={apiName} onChange={(e) => setApiName(e.target.value)} onPressEnter={lookup} placeholder="HybridShapeFactory 或 Part.Update" />
              <Button onClick={lookup}>查询</Button>
            </Space.Compact>
            {apiResult && (
              <div style={{ marginTop: 8, maxHeight: 380, overflow: "auto" }}>
                {apiResult.interface && <Typography.Paragraph>接口 <b>{apiResult.interface}</b>{apiResult.bases?.length ? `，继承自 ${apiResult.bases.join(" → ")}` : ""}{apiResult.derived?.length ? `，派生：${apiResult.derived.join("、")}` : ""}</Typography.Paragraph>}
                {(apiResult.members ?? []).map((m: any) => <div key={m.signature}><code>{m.signature}</code></div>)}
              </div>
            )}
          </Card>
        </Col>
      </Row>

      <Card
        title="文档"
        extra={
          <Space wrap>
            <Select allowClear placeholder="类型" style={{ width: 120 }} options={KINDS} value={kindFilter} onChange={setKindFilter} />
            <Button onClick={() => setAdding(true)}>新增文本</Button>
            <Upload name="file" action="/api/kb/upload" headers={{ "X-KBE-User": currentUser() }} showUploadList={false} multiple
              onChange={(i) => { if (i.file.status === "done") { message.success(`${i.file.name} 已入库`); load(); } else if (i.file.status === "error") message.error(`${i.file.name} 失败`); }}>
              <Button icon={<UploadOutlined />}>上传文件（.md .txt .html .bas .CATScript）</Button>
            </Upload>
            <Upload name="file" action="/api/kb/import-api" headers={{ "X-KBE-User": currentUser() }} showUploadList={false} accept=".json"
              onChange={(i) => { if (i.file.status === "done") { message.success("API 已导入"); load(); } else if (i.file.status === "error") message.error("导入失败"); }}>
              <Button>导入 API（类型库 JSON）</Button>
            </Upload>
          </Space>
        }
      >
        <Table rowKey="id" size="small" dataSource={docs} scroll={{ x: 800 }} pagination={{ pageSize: 20 }}
          columns={[
            { title: "类型", dataIndex: "kind", width: 100, render: (k: string) => <Tag>{kindLabel(k)}</Tag> },
            { title: "标题", dataIndex: "title" },
            { title: "来源", dataIndex: "origin", width: 90, render: (o: string) => ({ auto: "自动沉淀", import: "导入", manual: "手工" }[o] ?? o) },
            { title: "片段", dataIndex: "chunks", width: 70 },
            { title: "启用", width: 70, render: (_: unknown, d: any) => <Switch size="small" checked={d.enabled} onChange={() => toggle(d)} /> },
            { title: "时间", dataIndex: "created_at", width: 170, render: fmtTime },
            { title: "", width: 70, render: (_: unknown, d: any) => d.kind !== "api" && <Button size="small" danger onClick={() => del(d)}>删除</Button> },
          ]} />
      </Card>

      <Modal open={adding} title="新增知识" onCancel={() => setAdding(false)} onOk={() => form.submit()} width={760}>
        <Form form={form} layout="vertical" onFinish={addDoc} initialValues={{ kind: "rule" }}>
          <Form.Item name="kind" label="类型"><Select options={KINDS.filter((k) => k.value !== "api")} /></Form.Item>
          <Form.Item name="title" label="标题" rules={[{ required: true }]}><Input /></Form.Item>
          <Form.Item name="content" label="内容（Markdown；代码请选择“代码”类型）" rules={[{ required: true }]}><Input.TextArea rows={10} /></Form.Item>
        </Form>
      </Modal>
    </Space>
  );
}
