/** 输入栏左侧的三个「会话级配置」chip：agent / 记忆 / 知识。
 *
 * 三者都落到 `PATCH /sessions/{id}` —— 它们是**会话属性**，不是每条消息的参数：
 * 记忆检索每轮都要付开销，逐条切换会让人莫名其妙；agent 换了要重新装配工具面。
 */

import { useCallback, useEffect, useState } from "react";

import { api } from "../api/client";
import type { AgentSummary, SessionDetail } from "../api/types";
import { Icon } from "./Icon";

interface Props {
  detail: SessionDetail | null;
  onChanged: () => void;
}

export function SessionChips({ detail, onChanged }: Props) {
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [open, setOpen] = useState<"agent" | "knowledge" | null>(null);

  useEffect(() => {
    void api.listAgents().then((r) => setAgents(r.items));
  }, []);

  const patch = useCallback(
    async (body: Record<string, unknown>) => {
      if (!detail) return;
      await api.patchSession(detail.id, body);
      setOpen(null);
      onChanged();
    },
    [detail, onChanged],
  );

  // 没显式选过 agent 时 `agent_id` 是空 → 显示「默认」而不是服务端的 default_id
  const agentLabel = detail?.agent_id ? detail.agent_name || detail.agent_id : "默认";
  const memoryOn = detail?.memory_enabled ?? true;
  const corpora = detail?.knowledge_corpora ?? [];

  return (
    <>
      <div className="chip-wrap">
        <button
          type="button"
          className="composer-chip"
          title="选择这个会话用哪个 agent（下一轮生效）"
          aria-expanded={open === "agent"}
          onClick={() => setOpen(open === "agent" ? null : "agent")}
        >
          <Icon name="agent" size={15} />
          {agentLabel}
        </button>
        {open === "agent" && (
          <div className="chip-menu" role="menu">
            <button
              type="button"
              className={!detail?.agent_id ? "active" : ""}
              onClick={() => void patch({ agent_id: "" })}
            >
              默认（服务端内置）
            </button>
            {agents.map((agent) => (
              <button
                key={agent.id}
                type="button"
                className={detail?.agent_id === agent.id ? "active" : ""}
                onClick={() => void patch({ agent_id: agent.id })}
              >
                {agent.name}
                <span className="menu-hint">{agent.tools.length} 工具</span>
              </button>
            ))}
            {agents.length === 0 && <p className="menu-empty">还没有 agent</p>}
          </div>
        )}
      </div>

      <button
        type="button"
        className={`composer-chip ${memoryOn ? "" : "off"}`}
        title={
          memoryOn
            ? "长期记忆已开启（点击关闭）—— 关闭只影响事实/情节记忆，知识库和技能不受影响"
            : "长期记忆已关闭（点击开启）"
        }
        aria-pressed={memoryOn}
        onClick={() => void patch({ memory_enabled: !memoryOn })}
      >
        <Icon name="memory" size={15} />
        记忆 {memoryOn ? "开" : "关"}
      </button>

      <div className="chip-wrap">
        <button
          type="button"
          className="composer-chip"
          title="追加知识库语料库（agent 已配置的不可取消）"
          aria-expanded={open === "knowledge"}
          onClick={() => setOpen(open === "knowledge" ? null : "knowledge")}
        >
          <Icon name="instructions" size={15} />
          知识 {corpora.length > 0 ? `+${corpora.length}` : "—"}
        </button>
        {open === "knowledge" && (
          <KnowledgeMenu
            selected={corpora}
            onToggle={(corpus) => {
              const next = corpora.includes(corpus)
                ? corpora.filter((c) => c !== corpus)
                : [...corpora, corpus];
              void patch({ knowledge_corpora: next });
            }}
          />
        )}
      </div>
    </>
  );
}

function KnowledgeMenu({
  selected,
  onToggle,
}: {
  selected: string[];
  onToggle: (corpus: string) => void;
}) {
  const [items, setItems] = useState<{ corpus: string; chunks: number }[]>([]);

  useEffect(() => {
    void api.listCorpora().then((r) => setItems(r.items));
  }, []);

  return (
    <div className="chip-menu" role="menu">
      {items.length === 0 && (
        <p className="menu-empty">
          知识库还是空的。去「知识管理」录入文档后才会出现在这里。
        </p>
      )}
      {items.map((item) => (
        <button
          key={item.corpus}
          type="button"
          className={selected.includes(item.corpus) ? "active" : ""}
          onClick={() => onToggle(item.corpus)}
        >
          {item.corpus}
          <span className="menu-hint">{item.chunks} 块</span>
        </button>
      ))}
      <p className="menu-note">
        agent 自己在 <code>KnowledgeBinding</code> 里配的语料库不可取消 ——
        那是它的能力边界。这里只能追加。
      </p>
    </div>
  );
}
