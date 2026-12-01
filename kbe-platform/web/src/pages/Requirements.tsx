import { useEffect, useState } from "react";
import { Button, Card, Space, Table, Tag, Typography, App } from "antd";
import { Link, useNavigate } from "react-router-dom";
import { api, fmtTime, STATUS, STAGES } from "../api";

export default function RequirementsPage() {
  const [rows, setRows] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const nav = useNavigate();
  const { message } = App.useApp();

  const load = () =>
    api<any[]>("/api/requirements")
      .then(setRows)
      .catch((e) => message.error(e.message))
      .finally(() => setLoading(false));

  useEffect(() => {
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, []);

  return (
    <Card
      title="需求工作台"
      extra={<Button type="primary" onClick={() => nav("/new")}>提交需求</Button>}
    >
      <Table
        rowKey="id"
        loading={loading}
        dataSource={rows}
        pagination={{ pageSize: 20 }}
        scroll={{ x: 800 }}
        columns={[
          { title: "#", dataIndex: "id", width: 60 },
          { title: "需求", dataIndex: "title", render: (v: string, r: any) => <Typography.Text strong title={r.description}>{v}</Typography.Text> },
          { title: "语言", dataIndex: "language", width: 100 },
          {
            title: "最新任务", width: 360,
            render: (_: unknown, r: any) => {
              const t = r.tasks?.[r.tasks.length - 1];
              if (!t) return "-";
              const st = STATUS[t.status] ?? { color: "default", text: t.status };
              const stage = STAGES.find((s) => s.key === t.stage)?.title ?? t.stage;
              return (
                <Space wrap>
                  <Link to={`/tasks/${t.id}`}>任务 #{t.id}</Link>
                  <Tag>{stage}</Tag>
                  <Tag color={st.color}>{st.text}</Tag>
                </Space>
              );
            },
          },
          { title: "提交时间", dataIndex: "created_at", width: 180, render: fmtTime },
        ]}
      />
    </Card>
  );
}
