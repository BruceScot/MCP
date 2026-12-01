import { useState } from "react";
import { App, Button, Card, Collapse, Input, List, Space, Tag, Typography } from "antd";
import { post } from "../api";

type Msg = { role: "user" | "assistant"; content: string; steps?: any[] };

export default function AssistantPage() {
  const { message } = App.useApp();
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);

  const send = async () => {
    const text = input.trim();
    if (!text || busy) return;
    const history: Msg[] = [...msgs, { role: "user", content: text }];
    setMsgs(history);
    setInput("");
    setBusy(true);
    try {
      const r = await post("/api/assistant/chat", { messages: history.map(({ role, content }) => ({ role, content })) });
      setMsgs([...history, { role: "assistant", content: r.answer, steps: r.steps }]);
    } catch (e: any) {
      message.error(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card title="设计助手（直接操作本机 CATIA、查询知识库）" extra={<Button onClick={() => setMsgs([])}>清空</Button>}>
      <List
        dataSource={msgs}
        locale={{ emptyText: "例如：当前零件有哪些参数？ / 把参数 Length 改成 30mm / HybridShapeFactory 怎么创建偏移平面？" }}
        renderItem={(m) => (
          <List.Item style={{ display: "block" }}>
            <Space align="start">
              <Tag color={m.role === "user" ? "blue" : "green"}>{m.role === "user" ? "我" : "助手"}</Tag>
              <Typography.Paragraph style={{ whiteSpace: "pre-wrap", marginBottom: 0 }}>{m.content}</Typography.Paragraph>
            </Space>
            {m.steps && m.steps.length > 0 && (
              <Collapse size="small" style={{ marginTop: 8 }} items={[{
                key: "s", label: `工具调用 ${m.steps.length} 次`,
                children: m.steps.map((s, i) => (
                  <div key={i} style={{ marginBottom: 8 }}>
                    <Tag color={s.ok ? "default" : "error"}>{s.tool}</Tag><code>{JSON.stringify(s.args)}</code>
                    <pre style={{ whiteSpace: "pre-wrap", fontSize: 12, maxHeight: 160, overflow: "auto" }}>{s.result}</pre>
                  </div>
                )),
              }]} />
            )}
          </List.Item>
        )}
      />
      <Space.Compact style={{ width: "100%", marginTop: 12 }}>
        <Input.TextArea autoSize={{ minRows: 2, maxRows: 6 }} value={input} onChange={(e) => setInput(e.target.value)}
          onPressEnter={(e) => { if (!e.shiftKey) { e.preventDefault(); send(); } }} placeholder="输入问题，Enter 发送，Shift+Enter 换行" />
        <Button type="primary" loading={busy} onClick={send} style={{ height: "auto" }}>发送</Button>
      </Space.Compact>
    </Card>
  );
}
