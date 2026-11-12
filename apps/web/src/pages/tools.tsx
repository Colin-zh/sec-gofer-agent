/** 扩展能力：智能体 / 工具 / MCP 三个分类。 */

import { useCallback, useEffect, useState } from "react";

import { api } from "../api/client";
import type { AgentSummary, McpServer, ToolOut } from "../api/types";
import { Panel } from "../components/Panel";
import { IconButton } from "../components/IconButton";

type Tab = "agents" | "tools" | "mcp";

export function ToolsPage() {
  const [tab, setTab] = useState<Tab>("agents");
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [agentsError, setAgentsError] = useState<string | null>(null);
  const [tools, setTools] = useState<ToolOut[]>([]);
  const [incoming, setIncoming] = useState<ToolOut[]>([]);
  const [mcp, setMcp] = useState<McpServer[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    setBusy(true);
    try {
      const [a, t, m] = await Promise.all([
        api.listAgents(),
        api.listTools(),
        api.listMcp(),
      ]);
      setAgents(a.items);
      setAgentsError(a.error);
      setTools(t.items);
      setIncoming(t.incoming);
      setMcp(m.items);
      setError(null);
    } catch (exc) {
      setError(String(exc));
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  const connect = useCallback(async () => {
    const command = window.prompt(
      "MCP server 启动命令（如 npx -y @modelcontextprotocol/server-filesystem）",
    );
    if (!command) return;
    const [cmd, ...args] = command.split(/\s+/);
    const name = window.prompt("给它起个名字", "filesystem");
    if (!name) return;
    try {
      await api.connectMcp({ name, transport: "stdio", command: cmd, args });
      await reload();
    } catch (exc) {
      setError(String(exc));
    }
  }, [reload]);

  return (
    <Panel
      title="扩展能力"
      icon="components"
      subtitle="智能体来自 harness 目录；工具 = 内置 + 已连接的 MCP"
      actions={
        <IconButton
          icon="reload"
          title="重新加载"
          onClick={() => void reload()}
        />
      }
    >
      <div className="tabs">
        {(["agents", "tools", "mcp"] as Tab[]).map((key) => (
          <button
            key={key}
            type="button"
            className={tab === key ? "active" : ""}
            onClick={() => setTab(key)}
          >
            {key === "agents"
              ? `智能体 ${agents.length}`
              : key === "tools"
                ? `工具 ${tools.length}`
                : `MCP ${mcp.length}`}
          </button>
        ))}
      </div>

      {error && <p className="panel-error">{error}</p>}
      {busy && <p className="panel-hint">加载中…</p>}

      {tab === "agents" && (
        <>
          {agentsError && <p className="panel-error">{agentsError}</p>}
          {agents.length === 0 && !agentsError && (
            <p className="panel-hint">
              还没有 agent。在 <code>SEC_WORKSPACE/agents/</code>{" "}
              下放一个目录（含
              <code>harness.yaml</code> + <code>instructions.md</code>
              ）就会出现在这里。
            </p>
          )}
          <div className="card-grid">
            {agents.map((agent) => (
              <article key={agent.id} className="card">
                <h3>{agent.name}</h3>
                <p className="card-desc">
                  {agent.description || "（没有描述）"}
                </p>
                <dl className="card-meta">
                  <div>
                    <dt>工具</dt>
                    <dd>{agent.tools.length}</dd>
                  </div>
                  <div>
                    <dt>技能</dt>
                    <dd>{agent.skills.length}</dd>
                  </div>
                  <div>
                    <dt>max_steps</dt>
                    <dd>{agent.runtime.max_steps ?? "继承"}</dd>
                  </div>
                </dl>
                <code className="card-path">{agent.root}</code>
              </article>
            ))}
          </div>
        </>
      )}

      {tab === "tools" && (
        <table className="panel-table">
          <thead>
            <tr>
              <th>工具</th>
              <th>来源</th>
              <th>说明</th>
              <th>注解（决定并行 / 审批）</th>
            </tr>
          </thead>
          <tbody>
            {tools.map((tool) => (
              <tr key={tool.name}>
                <td>
                  <code>{tool.name}</code>
                </td>
                <td>
                  {tool.source === "mcp" ? `MCP · ${tool.server}` : "内置"}
                </td>
                <td className="wrap">{tool.description}</td>
                <td>
                  <span
                    className={
                      tool.annotations.read_only ? "tag ok" : "tag warn"
                    }
                  >
                    {tool.annotations.read_only ? "只读" : "可写"}
                  </span>
                  {tool.annotations.destructive && (
                    <span className="tag danger">破坏性</span>
                  )}
                  {tool.annotations.open_world && (
                    <span className="tag">外部</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {tab === "mcp" && (
        <>
          <p className="panel-hint">
            已连接 {mcp.length} 个。当前发给模型的工具清单是{" "}
            <strong>{incoming.length}</strong> 个。
          </p>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => void connect()}
          >
            连接 MCP server
          </button>
          <div className="card-grid">
            {mcp.map((server) => (
              <article key={server.name} className="card">
                <h3>{server.name}</h3>
                <p className="card-desc">
                  <code>{server.target}</code>
                </p>
                <dl className="card-meta">
                  <div>
                    <dt>工具</dt>
                    <dd>{server.tool_count}</dd>
                  </div>
                  <div>
                    <dt>传输</dt>
                    <dd>{server.transport}</dd>
                  </div>
                  <div>
                    <dt>代次</dt>
                    <dd>{server.generation}</dd>
                  </div>
                </dl>
                <button
                  type="button"
                  className="btn btn-danger"
                  onClick={async () => {
                    await api.disconnectMcp(server.name);
                    await reload();
                  }}
                >
                  断开
                </button>
              </article>
            ))}
          </div>
        </>
      )}
    </Panel>
  );
}
