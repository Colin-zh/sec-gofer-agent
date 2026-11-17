/** 智能体组件：智能体 / 工具 / MCP 三个分类。 */

import { useCallback, useEffect, useState } from "react";

import { api } from "../api/client";
import type { AgentSummary, McpServer, ToolOut } from "../api/types";
import { Panel } from "../components/Panel";
import { IconButton } from "../components/IconButton";

type Tab = "agents" | "prompts" | "tools" | "mcp" | "skills";

const TABS: Tab[] = ["agents", "prompts", "tools", "mcp", "skills"];
const TAB_LABEL: Record<Tab, string> = {
  agents: "智能体",
  prompts: "提示词库",
  tools: "工具",
  mcp: "MCP",
  skills: "技能",
};

/** tab 上的计数：提示词 = 有非空 instructions 的 agent 数；技能 = 去重后的技能数。 */
function countOf(
  key: Tab,
  agents: AgentSummary[],
  tools: ToolOut[],
  mcp: McpServer[],
): number {
  if (key === "agents") return agents.length;
  if (key === "tools") return tools.length;
  if (key === "mcp") return mcp.length;
  if (key === "prompts") {
    return agents.filter((agent) => agent.instructions.trim()).length;
  }
  return new Set(agents.flatMap((agent) => agent.skills.map((s) => s.alias))).size;
}

/** 提示词库：每个 agent 的系统提示词（harness 的 `instructions`）。 */
function PromptLibrary({ agents }: { agents: AgentSummary[] }) {
  const [openId, setOpenId] = useState<string | null>(null);
  const items = agents.filter((agent) => agent.instructions.trim());
  if (items.length === 0) {
    return <p className="panel-hint">还没有任何 agent 配置系统提示词。</p>;
  }
  return (
    <div className="prompt-list">
      {items.map((agent) => (
        <article key={agent.id} className="card prompt-card">
          <header>
            <h3>{agent.name}</h3>
            <span className="tag">{agent.instructions.length} 字</span>
            <span className="spacer" />
            <button
              type="button"
              className="btn btn-ghost"
              onClick={() => setOpenId(openId === agent.id ? null : agent.id)}
            >
              {openId === agent.id ? "收起" : "查看全文"}
            </button>
          </header>
          <p className="card-meta">{agent.description}</p>
          <pre className={`prompt-preview ${openId === agent.id ? "expanded" : ""}`}>
            {agent.instructions}
          </pre>
        </article>
      ))}
    </div>
  );
}

/** 技能库：各 agent 绑定的技能（同一个技能可能被多个 agent 用）。 */
function SkillLibrary({ agents }: { agents: AgentSummary[] }) {
  const rows = agents.flatMap((agent) =>
    agent.skills.map((skill) => ({ agent: agent.name, ...skill })),
  );
  if (rows.length === 0) {
    return (
      <p className="panel-hint">
        还没有绑定技能。在 agent 的 <code>agent.yaml</code> 里写 <code>skills:</code>。
      </p>
    );
  }
  return (
    <table className="table">
      <thead>
        <tr>
          <th>技能</th>
          <th>别名</th>
          <th>来源</th>
          <th>所属智能体</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row, index) => (
          <tr key={`${row.agent}-${row.alias}-${index}`}>
            <td>
              <code>{row.alias}</code>
            </td>
            <td className="muted">{row.kind}</td>
            <td className="muted">{row.target || "—"}</td>
            <td>{row.agent}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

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
      title="智能体组件"
      icon="components"
      subtitle="智能体 / 提示词 / 技能都来自 harness 目录；工具 = 内置 + 已连接的 MCP"
      actions={
        <IconButton
          icon="reload"
          title="重新加载"
          onClick={() => void reload()}
        />
      }
    >
      <div className="tabs">
        {TABS.map((key) => (
          <button
            key={key}
            type="button"
            className={tab === key ? "active" : ""}
            onClick={() => setTab(key)}
          >
            {TAB_LABEL[key]} {countOf(key, agents, tools, mcp)}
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
              还没有自己的 agent。在 <code>SEC_WORKSPACE/{"{user_id}"}/</code>{" "}
              下放一个目录（含
              <code>harness.yaml</code> + <code>instructions.md</code>
              ）就会出现在这里；SDK 内置的会始终列出。
            </p>
          )}
          <div className="card-grid">
            {agents.map((agent) => {
              // 「委派」= `tools` 里的 `ref: agent:`（调完回来，父汇总）；
              // 「交接」= `handoffs`（控制权转给子，不回来）。两者都是引用别的 agent，
              // 但控制权归属不同——UI 上必须分开，否则用户以为可以收尾子结果。
              const links = [
                ...agent.tools
                  .filter((t) => t.kind === "agent")
                  .map((t) => ({ ...t, mode: "委派" })),
                ...agent.handoffs.map((t) => ({ ...t, mode: "交接" })),
              ];
              const delegatedBy = agents
                .filter((other) =>
                  other.tools.some(
                    (t) => t.kind === "agent" && t.target === `agent:${agent.name}`,
                  ),
                )
                .map((other) => other.name);
              const handedOffBy = agents
                .filter((other) =>
                  other.handoffs.some((h) => h.target === `agent:${agent.name}`),
                )
                .map((other) => other.name);
              const toolCount = agent.tools.filter((t) => t.kind !== "agent").length;
              return (
                <article key={agent.id} className="card">
                  <h3>
                    {agent.name}
                    <span
                      className={`badge ${agent.scope === "user" ? "agent-mine" : ""}`}
                      title={agent.scope === "user" ? "你自己的 agent（可改）" : "SDK 内置（只读）"}
                    >
                      {agent.scope === "user" ? "我的" : "内置"}
                    </span>
                    {agent.as_subagent && (
                      <span
                        className="badge agent-card-badge"
                        title={`可以被别的 agent 用 ref: agent:${agent.name} 引用${
                          agent.as_subagent.read_only ? "（声明只读，父可并行）" : ""
                        }`}
                      >
                        可被委派
                        {agent.as_subagent.read_only ? " · 只读" : ""}
                        {agent.as_subagent.max_turns
                          ? ` · ≤${agent.as_subagent.max_turns} 步`
                          : ""}
                      </span>
                    )}
                  </h3>
                  <p className="card-desc">
                    {agent.description || "（没有描述）"}
                  </p>
                  <dl className="card-meta">
                    <div>
                      <dt>工具</dt>
                      <dd>{toolCount}</dd>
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
                  {/* 委派 / 交接关系：这是「多 agent」在 UI 上唯一要看得见的东西 */}
                  {links.length > 0 && (
                    <ul className="agent-links">
                      {links.map((t) => (
                        <li key={`${t.mode}-${t.alias}`}>
                          <span
                            className={`agent-links-kind ${t.mode === "交接" ? "handoff" : "delegation"}`}
                          >
                            {t.mode}
                          </span>
                          <code>{t.alias}</code>
                          <span className="agent-links-arrow">→</span>
                          <code>{t.target.replace(/^agent:/, "")}</code>
                          {t.read_only && (
                            <span className="badge badge-quiet">并行</span>
                          )}
                          {t.description && (
                            <span className="agent-links-desc">{t.description}</span>
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                  {delegatedBy.length > 0 && (
                    <ul className="agent-links">
                      <li>
                        <span className="agent-links-kind delegation">被委派</span>
                        {delegatedBy.map((n) => (
                          <code key={n}>{n}</code>
                        ))}
                      </li>
                    </ul>
                  )}
                  {handedOffBy.length > 0 && (
                    <ul className="agent-links">
                      <li>
                        <span className="agent-links-kind handoff">被交接</span>
                        {handedOffBy.map((n) => (
                          <code key={n}>{n}</code>
                        ))}
                      </li>
                    </ul>
                  )}
                  <code className="card-path">{agent.root}</code>
                </article>
              );
            })}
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

      {tab === "prompts" && <PromptLibrary agents={agents} />}

      {tab === "skills" && <SkillLibrary agents={agents} />}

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
