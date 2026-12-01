import { useEffect, useState } from "react";
import { App, Button, Card, Input, Modal, Space, Table, Tag, Typography } from "antd";
import { api, fmtTime, post } from "../api";

export default function NodesPage() {
  const [nodes, setNodes] = useState<any[]>([]);
  const [tokens, setTokens] = useState<any[]>([]);
  const [name, setName] = useState("我的电脑");
  const { message, modal } = App.useApp();

  const load = () => {
    api<any[]>("/api/nodes").then(setNodes).catch((e) => message.error(e.message));
    api<any[]>("/api/bridge-tokens").then(setTokens).catch(() => undefined);
  };
  useEffect(() => {
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, []);

  const create = async () => {
    const r = await post("/api/bridge-tokens", { name });
    const url = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/bridge`;
    modal.success({
      width: 720,
      title: "令牌已创建（只显示这一次）",
      content: (
        <>
          <Typography.Paragraph>在本机执行 <code>kbe-bridge init-config</code>，然后把下面两行写入 <code>%APPDATA%\KBE\bridge.toml</code>：</Typography.Paragraph>
          <Typography.Paragraph copyable={{ text: `server_url = "${url}"\ntoken = "${r.token}"` }}>
            <pre style={{ whiteSpace: "pre-wrap" }}>{`server_url = "${url}"\ntoken = "${r.token}"`}</pre>
          </Typography.Paragraph>
          <Typography.Paragraph>启动 CATIA 后运行 <code>kbe-bridge run</code>，本页面会显示节点在线。</Typography.Paragraph>
        </>
      ),
    });
    load();
  };

  const revoke = (id: number) =>
    Modal.confirm({
      title: "吊销这个令牌？使用它的 Bridge 将无法再连接。",
      onOk: async () => { await api(`/api/bridge-tokens/${id}`, { method: "DELETE" }); load(); },
    });

  return (
    <Space direction="vertical" style={{ width: "100%" }} size="middle">
      <Card title="执行节点（用户电脑上的 CATIA + KBE Bridge）">
        <Table
          rowKey="id" dataSource={nodes} pagination={false} scroll={{ x: 800 }}
          columns={[
            { title: "节点", dataIndex: "hostname" },
            { title: "用户", dataIndex: "user", width: 120 },
            { title: "状态", width: 110, render: (_: unknown, n: any) => n.online ? <Tag color="success">在线</Tag> : <Tag>离线</Tag> },
            { title: "catia-mcp", width: 220, render: (_: unknown, n: any) => n.live ? (n.live.mcp_ready ? <Tag color="blue">{n.live.mcp_server} · {n.live.tools} 个工具</Tag> : <Tag color="warning">启动中</Tag>) : "-" },
            { title: "正在执行", width: 110, render: (_: unknown, n: any) => n.live?.busy_task ? `任务 #${n.live.busy_task}` : "-" },
            { title: "工作目录", render: (_: unknown, n: any) => n.info?.workdir },
            { title: "最后在线", dataIndex: "last_seen_at", width: 170, render: fmtTime },
          ]}
        />
      </Card>
      <Card title="我的 Bridge 令牌" extra={<Space><Input value={name} onChange={(e) => setName(e.target.value)} style={{ width: 160 }} /><Button type="primary" onClick={create}>创建令牌</Button></Space>}>
        <Table
          rowKey="id" dataSource={tokens} pagination={false}
          columns={[
            { title: "名称", dataIndex: "name" },
            { title: "前缀", dataIndex: "prefix", render: (p: string) => <code>{p}…</code> },
            { title: "状态", render: (_: unknown, t: any) => t.revoked ? <Tag>已吊销</Tag> : <Tag color="success">有效</Tag> },
            { title: "最后使用", dataIndex: "last_used_at", render: fmtTime },
            { title: "", render: (_: unknown, t: any) => !t.revoked && <Button size="small" danger onClick={() => revoke(t.id)}>吊销</Button> },
          ]}
        />
      </Card>
    </Space>
  );
}
