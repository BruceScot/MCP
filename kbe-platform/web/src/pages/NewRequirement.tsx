import { Button, Card, Form, Input, Select, App, Typography } from "antd";
import { useNavigate } from "react-router-dom";
import { post } from "../api";

const EXAMPLE = `在当前零件中，按输入的数量和间距沿 X 方向创建一排点，放在几何集 KBE_Points 中，点命名为 KBE_P1、KBE_P2…
输入：数量 Count（默认 5），间距 Spacing（默认 10mm）。
完成后更新零件。`;

export default function NewRequirementPage() {
  const nav = useNavigate();
  const { message } = App.useApp();
  const [form] = Form.useForm();

  const submit = async (v: any) => {
    try {
      const r = await post("/api/requirements", v);
      message.success("已提交，平台开始整理需求规格");
      nav(`/tasks/${r.task.id}`);
    } catch (e: any) {
      message.error(e.message);
    }
  };

  return (
    <Card title="提交 KBE 工具需求" style={{ maxWidth: 900 }}>
      <Typography.Paragraph type="secondary">
        尽量写清楚：工具的输入、前提条件（需要打开什么模型、存在哪些元素）、要做什么、输出什么、命名和设计规则，以及怎样算完成。平台会先整理成需求规格请您确认。
      </Typography.Paragraph>
      <Form form={form} layout="vertical" onFinish={submit} initialValues={{ language: "catscript" }}>
        <Form.Item name="title" label="需求标题" rules={[{ required: true }]}>
          <Input maxLength={300} placeholder="例如：批量创建安装点" />
        </Form.Item>
        <Form.Item name="description" label="需求描述" rules={[{ required: true }]}>
          <Input.TextArea rows={10} placeholder={EXAMPLE} />
        </Form.Item>
        <Form.Item name="language" label="交付形式">
          <Select
            style={{ width: 280 }}
            options={[
              { value: "catscript", label: "CATScript 宏（同时提供 .bas）" },
              { value: "vba", label: "VBA 模块（.bas，同时提供 CATScript）" },
            ]}
          />
        </Form.Item>
        <Button type="primary" htmlType="submit">提交</Button>
        <Button style={{ marginLeft: 8 }} onClick={() => form.setFieldsValue({ title: "批量创建坐标点", description: EXAMPLE })}>
          填入示例
        </Button>
      </Form>
    </Card>
  );
}
