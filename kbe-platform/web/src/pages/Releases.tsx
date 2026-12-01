import { useEffect, useState } from "react";
import { Card, Space, Table, App } from "antd";
import { Link } from "react-router-dom";
import { api, fmtTime } from "../api";

export default function ReleasesPage() {
  const [rows, setRows] = useState<any[]>([]);
  const { message } = App.useApp();
  useEffect(() => {
    api<any[]>("/api/releases").then(setRows).catch((e) => message.error(e.message));
  }, []);
  return (
    <Card title="工具库（已发布的 KBE 工具）">
      <Table
        rowKey="id"
        dataSource={rows}
        scroll={{ x: 700 }}
        columns={[
          { title: "工具", dataIndex: "name" },
          { title: "版本", dataIndex: "version", width: 80, render: (v: number) => `v${v}` },
          { title: "来源", width: 120, render: (_: unknown, r: any) => <Link to={`/tasks/${r.task_id}`}>任务 #{r.task_id}</Link> },
          {
            title: "下载", render: (_: unknown, r: any) => (
              <Space wrap>
                {r.files.map((f: string) => (
                  <a key={f} href={`/api/releases/${r.id}/files/${encodeURIComponent(f)}`}>{f}</a>
                ))}
              </Space>
            ),
          },
          { title: "发布时间", dataIndex: "created_at", width: 180, render: fmtTime },
        ]}
      />
    </Card>
  );
}
