/** 长期记忆：浏览 / 手动添加 / 删除。 */

import { useCallback, useEffect, useState } from "react";

import { api } from "../api/client";
import type { MemoryEntry } from "../api/types";
import { Panel } from "../components/Panel";
import { IconButton } from "../components/IconButton";

export function MemoryPage() {
  const [items, setItems] = useState<MemoryEntry[]>([]);
  const [total, setTotal] = useState(0);
  const [kind, setKind] = useState<"all" | "semantic" | "episodic">("all");
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    try {
      const r = await api.listMemories(kind === "all" ? undefined : kind);
      setItems(r.items);
      setTotal(r.total);
      setError(null);
    } catch (exc) {
      setError(String(exc));
    }
  }, [kind]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const add = useCallback(async () => {
    const text = draft.trim();
    if (!text) return;
    try {
      await api.remember(text);
      setDraft("");
      await reload();
    } catch (exc) {
      setError(String(exc));
    }
  }, [draft, reload]);

  return (
    <Panel
      title="长期记忆"
      icon="memory"
      subtitle={`共 ${total} 条 · 从对话里沉淀的事实与事件`}
      actions={
        <IconButton
          icon="reload"
          title="重新加载"
          onClick={() => void reload()}
        />
      }
    >
      <div className="tabs">
        {(["all", "semantic", "episodic"] as const).map((key) => (
          <button
            key={key}
            type="button"
            className={kind === key ? "active" : ""}
            onClick={() => setKind(key)}
          >
            {key === "all"
              ? "全部"
              : key === "semantic"
                ? "事实记忆"
                : "情节记忆"}
          </button>
        ))}
      </div>

      <div className="inline-form">
        <input
          value={draft}
          placeholder="手动记一条（走和对话同样的整理管线：去重 / 冲突检测）"
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") void add();
          }}
        />
        <button
          type="button"
          className="btn btn-primary"
          onClick={() => void add()}
        >
          记住
        </button>
      </div>

      {error && <p className="panel-error">{error}</p>}
      {items.length === 0 && !error && (
        <p className="panel-hint">
          还没有记忆。多聊几轮，助手会自己沉淀；也可以在上面手动写。
        </p>
      )}

      <ul className="memory-list">
        {items.map((item) => (
          <li key={item.id}>
            <div className="memory-head">
              <span className="tag">
                {item.kind === "semantic" ? "事实" : "情节"}
              </span>
              {item.type && <span className="tag ok">{item.type}</span>}
              {item.source && <span className="tag">{item.source}</span>}
              <span className="spacer" />
              <time>{new Date(item.updated_at * 1000).toLocaleString()}</time>
              <IconButton
                icon="delete"
                title="删除这条记忆"
                size={14}
                onClick={async () => {
                  await api.deleteMemory(item.id);
                  await reload();
                }}
              />
            </div>
            <p>{item.content}</p>
          </li>
        ))}
      </ul>
    </Panel>
  );
}
