/** 输入栏左侧的三个「会话级配置」chip：agent / 记忆 / 知识。
 *
 * 三者都落到 `PATCH /sessions/{id}` —— 它们是**会话属性**，不是每条消息的参数：
 * 记忆检索每轮都要付开销，逐条切换会让人莫名其妙；agent 换了要重新装配工具面。
 */

import { useCallback, useEffect, useRef, useState } from "react";

import { api } from "../api/client";
import type { AgentSummary, SessionDetail } from "../api/types";
import { Icon } from "./Icon";

interface Props {
  detail: SessionDetail | null;
  onChanged: () => void;
  /** 草稿态改配置时通知父组件（建会话后要 `PATCH` 上去） */
  onDraftChange?: (config: DraftConfig) => void;
}

/** 草稿态（还没有 session id）先攒着的会话级配置。 */
export interface DraftConfig {
  agent_id?: string;
  memory_enabled?: boolean;
  knowledge_corpora?: string[];
  /** `patchSession` 接受 `Record<string, unknown>`，这里给个索引签名兼容 */
  [key: string]: unknown;
}

export function SessionChips({
  detail,
  onChanged,
  onDraftChange,
}: Props) {
  const [draft, setDraft] = useState<DraftConfig>({});
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [open, setOpen] = useState<"agent" | "knowledge" | null>(null);
  const rootRef = useRef<HTMLDivElement>(null);

  // **点外部 / Esc 收起**：之前只能再点一次同一个 chip 才关，
  // 点旁边任何地方菜单都杵着（实测反馈，和 `UserSwitcher` 是同一个问题）。
  useEffect(() => {
    if (open === null) return;
    const onPointerDown = (event: MouseEvent | TouchEvent) => {
      const root = rootRef.current;
      if (root && !root.contains(event.target as Node)) setOpen(null);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(null);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("touchstart", onPointerDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("touchstart", onPointerDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  useEffect(() => {
    void api.listAgents().then((r) => setAgents(r.items));
  }, []);

  const patch = useCallback(
    async (body: Record<string, unknown>) => {
      if (!detail) {
        // **草稿态（`/chat/new`）**：还没有 session id，改动先攒着，
        // 第一次提交时 `chat.tsx` 建完会话立刻 `PATCH` 上去。
        // 之前这里 `return`，导致新会话里「记忆」开关点了没反应（实测反馈）。
        setDraft((prev) => ({ ...prev, ...body }));
        setOpen(null);
        onDraftChange?.({ ...draft, ...body });
        return;
      }
      await api.patchSession(detail.id, body);
      setOpen(null);
      onChanged();
    },
    [detail, draft, onDraftChange, onChanged],
  );

  // 没显式选过 agent 时 `agent_id` 是空 → 显示「默认」而不是服务端的 default_id
  const agentLabel = detail?.agent_id
    ? detail.agent_name || detail.agent_id
    : (draft.agent_id ?? "") || "默认";
  const memoryOn = detail?.memory_enabled ?? draft.memory_enabled ?? true;
  const corpora = detail?.knowledge_corpora ?? draft.knowledge_corpora ?? [];

  return (
    // `display: contents` —— DOM 里有个容器可以判断「点击是否在内部」，
    // 但视觉上不参与布局（composer-toolbar 的 flex 不受影响）。
    <div className="chips-root" ref={rootRef}>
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
            ? "长期记忆已开启（每轮结束沉淀一次，点击关闭）—— 只影响事实/情节记忆，知识库和技能不受影响"
            : "长期记忆已关闭（点击开启：每轮结束沉淀一次）"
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
          <Icon name="knowledge" size={15} />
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
    </div>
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
