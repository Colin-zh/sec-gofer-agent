/** 执行 Trace：run 列表 + span 树。 */

import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { api } from "../api/client";
import type { TraceDetail, TraceOut } from "../api/types";
import { Panel } from "../components/Panel";
import { IconButton } from "../components/IconButton";

export function TracePage() {
  const [params] = useSearchParams();
  const sessionId = params.get("session") ?? undefined;
  const [items, setItems] = useState<TraceOut[]>([]);
  const [detail, setDetail] = useState<TraceDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    try {
      setItems((await api.listTraces(sessionId)).items);
      setError(null);
    } catch (exc) {
      setError(String(exc));
    }
  }, [sessionId]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const open = useCallback(async (id: string) => {
    try {
      setDetail(await api.getTrace(id));
    } catch (exc) {
      setError(String(exc));
    }
  }, []);

  return (
    <Panel
      title="执行 Trace"
      icon="trace"
      subtitle={
        sessionId ? `会话 ${sessionId.slice(0, 8)} 的 run` : "最近所有 run"
      }
      actions={
        <IconButton
          icon="reload"
          title="重新加载"
          onClick={() => void reload()}
        />
      }
    >
      {error && <p className="panel-error">{error}</p>}
      {items.length === 0 && (
        <p className="panel-hint">还没有 trace。跑一轮对话就会产生。</p>
      )}

      <ul className="trace-list">
        {items.map((item) => {
          const span = item.ended_at ? item.ended_at - item.started_at : null;
          return (
            <li key={item.id}>
              <button type="button" onClick={() => void open(item.id)}>
                <code>{item.id.slice(0, 12)}</code>
                <span>
                  {item.stop_reason ? `stop=${item.stop_reason}` : "进行中"}
                </span>
                <span>{span === null ? "—" : `${span.toFixed(2)} 秒`}</span>
                <time>
                  {new Date(item.started_at * 1000).toLocaleTimeString()}
                </time>
              </button>
            </li>
          );
        })}
      </ul>

      {detail && (
        <section className="trace-detail">
          <h3>
            span 树 <code>{detail.id.slice(0, 12)}</code>
          </h3>
          <ul className="span-tree">
            {detail.spans.map((span) => {
              const depth = span.parent_id ? 1 : 0;
              const ms = span.ended_at
                ? (span.ended_at - span.started_at) * 1000
                : null;
              return (
                <li key={span.id} style={{ paddingLeft: `${depth * 20}px` }}>
                  <span className={`tag ${span.error ? "danger" : ""}`}>
                    {span.kind}
                  </span>
                  <span className="span-name">{span.name}</span>
                  <span className="span-ms">
                    {ms === null ? "未结束" : `${ms.toFixed(0)}ms`}
                  </span>
                </li>
              );
            })}
          </ul>
          <button
            type="button"
            className="btn btn-danger"
            onClick={async () => {
              await api.deleteTrace(detail.id);
              setDetail(null);
              await reload();
            }}
          >
            删除这条 trace
          </button>
        </section>
      )}
    </Panel>
  );
}
