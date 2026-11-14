/** Waterfall 时间轴：每条 span 一根横条。
 *
 * 只做**展示**：偏移和宽度全部由后端算好的绝对时间推出
 * （`started_at` / `ended_at`），不在这里猜层级或重排。
 */

import type { SpanOut } from "../../api/types";

export interface FlatSpan {
  span: SpanOut;
  depth: number;
  /** 相对 trace 起点的偏移（毫秒） */
  offsetMs: number;
  durationMs: number;
  /** 每一层祖先「是不是它父节点的最后一个」—— 决定竖线画不画 */
  ancestorsLast: boolean[];
  /** 自己是不是父节点的最后一个（画 `└` 还是 `├`） */
  isLast: boolean;
}

/** `kind` → 颜色类名。SDK 加新 kind 时这里加一行即可。 */
const KIND_CLASS: Record<string, string> = {
  run: "wf-run",
  turn: "wf-turn",
  llm: "wf-llm",
  tool: "wf-tool",
  retrieve: "wf-retrieve",
  guardrail: "wf-guardrail",
  custom: "wf-custom",
};

/** 把扁平列表拍成带层级的顺序（父子相邻，子排在父后面）。 */
/**
 * 把「子 run 的根」挂回委托它的 `agent:*` span 下。
 *
 * `as_tool` 的子 run 是在父的 bus 上跑的，但 `tracing` 在每个 `agent_start`
 * 都会**新建一根**（换 `trace_id`），所以子 run 的 `run` span `parent_id` 是 `null`。
 * 前端按 `parent_id` 建树时，它就和 `agent:analyst` 平级了 —— 于是
 * 「`agent:analyst` 一条 14s 的条，下面空的」：**子 run 的全部工作
 * 画在了时间线最下面，和它的父不在一个层级**（实测的「空白」就是这个）。
 *
 * 判据用**时间区间**，不用 `sub_session`：子 run 的 trace 没单独落库
 * （同一个 recorder、同一个 `trace_id` 之外没有独立记录），所以
 * `attrs.sub_session` 只指向一个**不存在的** trace，拉不到东西。
 *
 * 只重挂**根**（`parent_id === null`）—— 子 run 内部的 `run/turn-1` 这些
 * 本来就是好的相对路径。父 run 自己的根也 `null`，但它是全区间包含关系里
 * **最早开始的那个**，选 host 时用「最内层（最晚开始）」就能避开它。
 */
export function reparentSubruns(spans: SpanOut[]): SpanOut[] {
  const hosts = spans.filter(
    (span) => span.name.startsWith("agent:") && span.parent_id !== null,
  );
  if (hosts.length === 0) return spans;
  const covered = (host: SpanOut, span: SpanOut) =>
    host.started_at <= span.started_at &&
    (host.ended_at ?? host.started_at) >= (span.ended_at ?? span.started_at);
  return spans.map((span) => {
    if (span.parent_id !== null) return span;
    const candidates = hosts.filter((host) => covered(host, span));
    if (candidates.length === 0) return span;
    // 最内层：最晚开始的那个
    const host = candidates.reduce((a, b) => (b.started_at > a.started_at ? b : a));
    return { ...span, parent_id: host.id };
  });
}

export function flattenSpans(spans: SpanOut[], traceStart: number): FlatSpan[] {
  const byParent = new Map<string | null, SpanOut[]>();
  const ids = new Set(spans.map((span) => span.id));
  for (const span of spans) {
    // 父不在列表里的（理论上不该有）当作顶层，别丢
    const parent = span.parent_id && ids.has(span.parent_id) ? span.parent_id : null;
    byParent.set(parent, [...(byParent.get(parent) ?? []), span]);
  }
  const out: FlatSpan[] = [];
  const walk = (parent: string | null, depth: number, ancestorsLast: boolean[]) => {
    const children = byParent.get(parent) ?? [];
    children.forEach((span, index) => {
      const isLast = index === children.length - 1;
      const start = span.started_at || traceStart;
      const end = span.ended_at ?? start;
      out.push({
        span,
        depth,
        offsetMs: Math.max(0, (start - traceStart) * 1000),
        durationMs: Math.max(0, (end - start) * 1000),
        ancestorsLast,
        isLast,
      });
      walk(span.id, depth + 1, [...ancestorsLast, isLast]);
    });
  };
  walk(null, 0, []);
  return out;
}

export function SpanWaterfall({
  flat,
  totalMs,
  selectedId,
  onSelect,
}: {
  flat: FlatSpan[];
  totalMs: number;
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  const span = totalMs > 0 ? totalMs : 1;
  return (
    <div className="waterfall">
      {flat.map(({ span: item, depth, offsetMs, durationMs }) => {
        // 瞬时 span（护栏、某些 turn）也要能看见 → 最小宽度 2px
        const left = Math.min(100, (offsetMs / span) * 100);
        const width = Math.max(0.25, (durationMs / span) * 100);
        return (
          <button
            key={item.id}
            type="button"
            className={`wf-row ${selectedId === item.id ? "selected" : ""}`}
            onClick={() => onSelect(item.id)}
            title={`${item.name} · ${formatMs(durationMs)}`}
          >
            <span
              className="wf-label"
              style={{ paddingLeft: `${8 + depth * 14}px` }}
            >
              {item.name}
            </span>
            <span className="wf-track">
              <span
                className={`wf-bar ${KIND_CLASS[item.kind] ?? "wf-custom"} ${
                  item.error ? "wf-error" : ""
                }`}
                style={{
                  left: `${left}%`,
                  width: `${Math.min(100 - left, width)}%`,
                }}
              />
            </span>
            <span className="wf-time">{formatMs(durationMs)}</span>
          </button>
        );
      })}
    </div>
  );
}

export function formatMs(ms: number): string {
  if (ms >= 60_000) return `${(ms / 60_000).toFixed(1)}m`;
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)}s`;
  return `${Math.round(ms)}ms`;
}
