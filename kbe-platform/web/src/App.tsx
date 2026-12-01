import { useState } from "react";
import { Layout, Menu, Input, Space, Typography } from "antd";
import {
  AppstoreOutlined, PlusCircleOutlined, CloudServerOutlined, BookOutlined, ToolOutlined, MessageOutlined, SettingOutlined,
} from "@ant-design/icons";
import { Link, Route, Routes, useLocation } from "react-router-dom";
import { currentUser, setCurrentUser } from "./api";
import RequirementsPage from "./pages/Requirements";
import NewRequirementPage from "./pages/NewRequirement";
import TaskPage from "./pages/Task";
import NodesPage from "./pages/Nodes";
import KnowledgePage from "./pages/Knowledge";
import ReleasesPage from "./pages/Releases";
import AssistantPage from "./pages/Assistant";
import SystemPage from "./pages/System";

const { Sider, Header, Content } = Layout;

const MENU = [
  { key: "/", icon: <AppstoreOutlined />, label: <Link to="/">需求工作台</Link> },
  { key: "/new", icon: <PlusCircleOutlined />, label: <Link to="/new">提交需求</Link> },
  { key: "/assistant", icon: <MessageOutlined />, label: <Link to="/assistant">设计助手</Link> },
  { key: "/releases", icon: <ToolOutlined />, label: <Link to="/releases">工具库</Link> },
  { key: "/kb", icon: <BookOutlined />, label: <Link to="/kb">知识库</Link> },
  { key: "/nodes", icon: <CloudServerOutlined />, label: <Link to="/nodes">执行节点</Link> },
  { key: "/system", icon: <SettingOutlined />, label: <Link to="/system">系统</Link> },
];

export default function App() {
  const loc = useLocation();
  const [user, setUser] = useState(currentUser());
  const selected = MENU.map((m) => m.key).filter((k) => k === "/" ? loc.pathname === "/" || loc.pathname.startsWith("/tasks") : loc.pathname.startsWith(k));
  return (
    <Layout style={{ minHeight: "100vh" }}>
      <Sider breakpoint="lg" collapsedWidth={0} width={200}>
        <div style={{ color: "#fff", padding: "18px 16px", fontWeight: 600, fontSize: 16 }}>KBE 智能开发平台</div>
        <Menu theme="dark" mode="inline" selectedKeys={selected} items={MENU} />
      </Sider>
      <Layout>
        <Header style={{ display: "flex", justifyContent: "flex-end", alignItems: "center", padding: "0 16px" }}>
          <Space>
            <Typography.Text style={{ color: "#ccc" }}>当前用户</Typography.Text>
            <Input
              size="small"
              style={{ width: 140 }}
              value={user}
              onChange={(e) => setUser(e.target.value)}
              onBlur={() => { setCurrentUser(user || "dev"); }}
            />
          </Space>
        </Header>
        <Content style={{ padding: 16, maxWidth: 1400, width: "100%", margin: "0 auto" }}>
          <Routes>
            <Route path="/" element={<RequirementsPage />} />
            <Route path="/new" element={<NewRequirementPage />} />
            <Route path="/tasks/:id" element={<TaskPage />} />
            <Route path="/nodes" element={<NodesPage />} />
            <Route path="/kb" element={<KnowledgePage />} />
            <Route path="/releases" element={<ReleasesPage />} />
            <Route path="/assistant" element={<AssistantPage />} />
            <Route path="/system" element={<SystemPage />} />
          </Routes>
        </Content>
      </Layout>
    </Layout>
  );
}
